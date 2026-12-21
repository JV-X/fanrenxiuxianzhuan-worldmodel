using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace S3
{
    public sealed class S3WorldProcess : IDisposable
    {
        readonly object gate = new();
        readonly Queue<string> diagnostics = new();
        readonly AutoResetEvent wake = new(false);
        readonly ProcessStartInfo options;
        Process process;
        Job pending;
        long requestId;
        bool disposed;
        bool failed;

        sealed class Job
        {
            public readonly JObject Command;
            public readonly TaskCompletionSource<JObject> Reply = new(TaskCreationOptions.RunContinuationsAsynchronously);
            public volatile bool TimedOut;

            public Job(JObject command) => Command = command;
        }

        S3WorldProcess(string root, string python, string arguments)
        {
            options = new ProcessStartInfo
            {
                FileName = python,
                WorkingDirectory = root,
                Arguments = arguments,
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardInputEncoding = new UTF8Encoding(false),
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = new UTF8Encoding(false),
                CreateNoWindow = true,
            };
            var solids = Path.Combine(UnityEngine.Application.streamingAssetsPath, "landmarks.bytes");
            if (File.Exists(solids)) options.EnvironmentVariables["S6_LANDMARKS"] = solids;
            options.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            options.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            options.EnvironmentVariables["PYTHONUTF8"] = "1";
            options.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            if (Path.DirectorySeparatorChar == '\\')
                options.EnvironmentVariables["OPENBLAS_NUM_THREADS"] = "1";
            options.EnvironmentVariables.Remove("__PYVENV_LAUNCHER__");

            options.EnvironmentVariables.Remove("PYTHONPATH");
            options.EnvironmentVariables.Remove("PYTHONHOME");
            var worker = new Thread(Work) { IsBackground = true, Name = "S3 World I/O" };
            worker.Start();
        }

        public static S3WorldProcess Open(string root, bool reference = false)
        {
            var bundled = Directory.Exists(Path.Combine(root, "python"));
            var weights = Path.Combine(root, bundled ? "weights" : "assets/training/s2");
            return new S3WorldProcess(root, Python(root, bundled), "-u -m worldmodel.runtime.s3_playtest --layout " +
                (reference ? "--reference" : "--weights " + Quote(weights)));
        }

        public static S3WorldProcess OpenM2(string root, bool reference, string weights = null, bool m1Layout = false)
        {
            var bundled = Directory.Exists(Path.Combine(root, "python"));
            if (bundled) weights = Path.Combine(root, "weights");
            else weights ??= Path.Combine(root, "assets/training/m2/s5/final");
            var acceptance = bundled && !reference ? " --acceptance " + Quote(Path.Combine(weights, "S5-4验收.json")) : "";
            return new S3WorldProcess(root, Python(root, bundled), "-u -m worldmodel.runtime.s5_playtest " +
                (reference ? "--reference" : "--weights " + Quote(Path.GetFullPath(weights))) + acceptance +
                (m1Layout ? " --m1-layout" : ""));
        }

        static string Python(string root, bool bundled)
        {
            var windows = Path.DirectorySeparatorChar == '\\';
            return Path.Combine(root, bundled
                ? (windows ? "python\\python.exe" : "python/bin/python3.12")
                : (windows ? ".venv\\Scripts\\python.exe" : ".venv/bin/python"));
        }

        static string Quote(string path)
        {
            if (Path.DirectorySeparatorChar != '\\')
                return "\"" + path.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
            var builder = new StringBuilder(path.Length + 2);
            builder.Append('"');
            var slashes = 0;
            foreach (var ch in path)
            {
                if (ch == '\\')
                {
                    slashes++;
                    continue;
                }
                if (ch == '"')
                {
                    builder.Append('\\', slashes * 2 + 1);
                    builder.Append('"');
                    slashes = 0;
                    continue;
                }
                if (slashes > 0)
                {
                    builder.Append('\\', slashes);
                    slashes = 0;
                }
                builder.Append(ch);
            }
            if (slashes > 0) builder.Append('\\', slashes * 2);
            builder.Append('"');
            return builder.ToString();
        }

        public Task<JObject> Send(JObject request)
        {
            lock (gate)
            {
                if (disposed) throw new ObjectDisposedException(nameof(S3WorldProcess));
                if (pending != null) throw new InvalidOperationException("上一条世界请求仍在处理");
                var command = (JObject)request.DeepClone();
                command["id"] = ++requestId;
                pending = new Job(command);
                wake.Set();
                return pending.Reply.Task;
            }
        }

        void Work()
        {
            try
            {
                while (true)
                {
                    wake.WaitOne();
                    Job job;
                    lock (gate)
                    {
                        job = pending;
                        if (disposed)
                        {
                            job?.Reply.TrySetCanceled();
                            return;
                        }
                    }
                    if (job == null) continue;

                    JObject reply = null;
                    Exception error = null;
                    try { reply = Exchange(job); }
                    catch (Exception trouble) { error = trouble; }

                    lock (gate)
                    {
                        pending = null;
                        if (disposed) job.Reply.TrySetCanceled();
                        else if (error != null) job.Reply.TrySetException(error);
                        else job.Reply.TrySetResult(reply);
                        if (disposed) return;
                    }
                }
            }
            finally
            {
                StopProcess(graceful: true);
                wake.Dispose();
            }
        }

        JObject Exchange(Job job)
        {
            if (failed) throw new IOException("世界服务已经中断，请重新启动试玩");
            try
            {
                if (process == null) StartProcess();
                lock (gate)
                    if (disposed) return null;
                var command = job.Command;
                // 跨入旧区块的步进可能需要补算离线因果，普通查询仍使用短期限。
                int timeoutSeconds = command.Value<string>("op") is "step" or "load" or "start" ? 60 : 20;
                using var deadline = new Timer(_ => Abort(job, timeout: true), null, timeoutSeconds * 1000, Timeout.Infinite);
                process.StandardInput.WriteLine(command.ToString(Formatting.None));
                process.StandardInput.Flush();
                var line = process.StandardOutput.ReadLine();
                if (line == null)
                {
                    if (job.TimedOut) throw new TimeoutException($"世界服务 {timeoutSeconds} 秒内未回复");
                    process.WaitForExit(200);
                    throw new EndOfStreamException("世界服务提前退出");
                }
                var reply = JObject.Parse(line);
                if (reply.Value<long?>("id") != command.Value<long>("id") ||
                    reply.Value<string>("op") != command.Value<string>("op"))
                    throw new InvalidDataException("世界服务回复与请求不匹配");
                return reply;
            }
            catch (Exception error)
            {
                failed = true;
                StopProcess(graceful: false);
                string details;
                lock (diagnostics) details = string.Join("\n", diagnostics);
                throw new IOException(error.Message + (details.Length == 0 ? "" : "\n" + details), error);
            }
        }

        void Abort(Job job, bool timeout)
        {
            lock (gate)
            {
                if (pending != job || process == null) return;
                job.TimedOut = timeout;
                try { if (!process.HasExited) process.Kill(); }
                catch (InvalidOperationException) { }
                catch (System.ComponentModel.Win32Exception) { }
            }
        }

        void StartProcess()
        {
            var child = new Process { StartInfo = options };
            child.ErrorDataReceived += (_, args) =>
            {
                if (args.Data == null) return;
                lock (diagnostics)
                {
                    if (diagnostics.Count == 8) diagnostics.Dequeue();
                    diagnostics.Enqueue(args.Data);
                }
            };
            try
            {
                if (!child.Start()) throw new IOException("无法启动世界服务");
                lock (gate) process = child;
                child.BeginErrorReadLine();
            }
            catch
            {
                if (process == null) child.Dispose();
                throw;
            }
        }

        void StopProcess(bool graceful)
        {
            Process child;
            lock (gate)
            {
                child = process;
                process = null;
            }
            if (child == null) return;
            try
            {
                if (graceful)
                {
                    try { child.StandardInput.Close(); }
                    catch (IOException) { }
                    if (child.WaitForExit(600)) return;
                }
                if (!child.HasExited) child.Kill();
                child.WaitForExit(1500);
            }
            catch (InvalidOperationException) when (child.HasExited) { }
            catch (System.ComponentModel.Win32Exception) { }
            finally { child.Dispose(); }
        }

        public void Dispose()
        {
            Job active;
            lock (gate)
            {
                if (disposed) return;
                disposed = true;
                active = pending;
                wake.Set();
            }
            if (active != null) ThreadPool.QueueUserWorkItem(_ => Abort(active, timeout: false));
        }
    }
}

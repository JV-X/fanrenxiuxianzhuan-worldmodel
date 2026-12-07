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
        readonly CancellationTokenSource lifetime = new();
        readonly ProcessStartInfo options;
        Process process;
        Task<JObject> pending;
        long requestId;
        bool disposed;
        bool failed;

        S3WorldProcess(string root, string python, string weights, bool reference)
        {
            options = new ProcessStartInfo
            {
                FileName = python,
                WorkingDirectory = root,
                Arguments = "-u -m worldmodel.runtime.s3_playtest --layout " + (reference
                    ? "--reference"
                    : "--weights " + Quote(weights)),
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false),
                StandardErrorEncoding = new UTF8Encoding(false),
                CreateNoWindow = true,
            };
            options.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            options.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            options.EnvironmentVariables.Remove("__PYVENV_LAUNCHER__");

            options.EnvironmentVariables.Remove("PYTHONPATH");
            options.EnvironmentVariables.Remove("PYTHONHOME");
        }

        public static S3WorldProcess Open(string root, bool reference = false)
        {
            var bundled = Directory.Exists(Path.Combine(root, "python"));
            var python = Path.Combine(root, bundled ? "python/bin/python3.12" : ".venv/bin/python");
            return new S3WorldProcess(root, python, Path.Combine(root, bundled ? "weights" : "assets/training/s2"), reference);
        }

        static string Quote(string path) => "\"" + path.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";

        public Task<JObject> Send(JObject request)
        {
            lock (gate)
            {
                if (disposed) throw new ObjectDisposedException(nameof(S3WorldProcess));
                if (pending != null && !pending.IsCompleted)
                    throw new InvalidOperationException("上一条世界请求仍在处理");
                var command = (JObject)request.DeepClone();
                var id = ++requestId;
                command["id"] = id;
                pending = Task.Run(() => Exchange(command, id));
                return pending;
            }
        }

        async Task<JObject> Exchange(JObject command, long id)
        {
            if (failed) throw new IOException("世界服务已经中断，请重新启动试玩");
            try
            {
                lifetime.Token.ThrowIfCancellationRequested();
                if (process == null) StartProcess();
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
                var response = ReadReply(command);
                var timeout = Task.Delay(TimeSpan.FromSeconds(20), deadline.Token);
                if (await Task.WhenAny(response, timeout).ConfigureAwait(false) != response)
                {
                    _ = response.ContinueWith(task => _ = task.Exception, TaskContinuationOptions.OnlyOnFaulted);
                    lifetime.Token.ThrowIfCancellationRequested();
                    throw new TimeoutException("世界服务 20 秒内未回复");
                }
                deadline.Cancel();
                var line = await response.ConfigureAwait(false);
                if (line == null)
                {
                    process.WaitForExit(200);
                    throw new EndOfStreamException("世界服务提前退出");
                }
                var reply = JObject.Parse(line);
                if (reply.Value<long?>("id") != id || reply.Value<string>("op") != command.Value<string>("op"))
                    throw new InvalidDataException("世界服务回复与请求不匹配");
                return reply;
            }
            catch (OperationCanceledException) when (lifetime.IsCancellationRequested)
            {
                throw;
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
                process = child;
                child.BeginErrorReadLine();
            }
            catch
            {
                if (process == null) child.Dispose();
                throw;
            }
        }

        async Task<string> ReadReply(JObject command)
        {
            var input = process.StandardInput;
            await input.WriteLineAsync(command.ToString(Formatting.None)).ConfigureAwait(false);
            await input.FlushAsync().ConfigureAwait(false);
            return await process.StandardOutput.ReadLineAsync().ConfigureAwait(false);
        }

        void StopProcess(bool graceful)
        {
            var child = process;
            process = null;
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
            finally { child.Dispose(); }
        }

        public void Dispose()
        {
            Task<JObject> last;
            lock (gate)
            {
                if (disposed) return;
                disposed = true;
                lifetime.Cancel();
                last = pending;
            }
            _ = Task.Run(async () =>
            {
                try { if (last != null) await last.ConfigureAwait(false); }
                catch (Exception) when (last.IsFaulted || last.IsCanceled) { }
                finally
                {
                    StopProcess(graceful: true);
                    lifetime.Dispose();
                }
            });
        }
    }
}

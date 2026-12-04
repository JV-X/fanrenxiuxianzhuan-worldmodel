using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace WorldModel
{
    internal sealed class WorldClient : IDisposable
    {
        private readonly Process process;
        private readonly object gate = new();
        private readonly StringBuilder diagnostics = new();
        private long sequence;

        public static string SourceRoot => Path.GetFullPath(Path.Combine(Application.dataPath, "../.."));

        public WorldClient()
        {
            string bundle = Path.Combine(Application.streamingAssetsPath, "WorldRuntime");
            bool windows = Application.platform is RuntimePlatform.WindowsPlayer or RuntimePlatform.WindowsEditor;
            string executable = Path.Combine(bundle, "python", windows ? "python.exe" : "bin/python3.12");
            string root = Path.Combine(bundle, "project");
            string arguments = "-B -u -m runtime.unity_service";
            if (!File.Exists(executable) && Application.isEditor)
            {
                root = SourceRoot;
                executable = Environment.GetEnvironmentVariable("WORLDMODEL_UV") ?? "uv";
                if (executable == "uv" && File.Exists("/opt/homebrew/bin/uv"))
                    executable = "/opt/homebrew/bin/uv";
                arguments = "run --no-project --python 3.12 --with numpy==2.2.6 --with safetensors==0.6.2 python " + arguments;
            }
            else if (!File.Exists(executable))
            {
                throw new FileNotFoundException("发行包缺少本地世界推演运行时", executable);
            }

            var start = new ProcessStartInfo(executable, arguments)
            {
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            // 集成构建和 Unity Editor 均使用自己的依赖环境。
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            start.EnvironmentVariables["OPENBLAS_NUM_THREADS"] = "1";
            start.EnvironmentVariables["VECLIB_MAXIMUM_THREADS"] = "1";
            process = Process.Start(start) ?? throw new InvalidOperationException("本地世界推演进程启动失败");
            process.ErrorDataReceived += (_, eventArgs) =>
            {
                if (eventArgs.Data == null)
                    return;
                lock (diagnostics)
                {
                    if (diagnostics.Length > 1800)
                        diagnostics.Clear();
                    diagnostics.AppendLine(eventArgs.Data);
                }
            };
            process.BeginErrorReadLine();
        }

        public Task<JObject> Call(JObject message) => Task.Run(() =>
        {
            lock (gate)
            {
                if (process.HasExited)
                    throw new IOException("世界推演进程已退出。 " + ErrorSummary());
                long id = ++sequence;
                message["id"] = id;
                // 避免 Windows 控制台代码页把中文请求转成问号。
                var settings = new JsonSerializerSettings { StringEscapeHandling = StringEscapeHandling.EscapeNonAscii };
                process.StandardInput.WriteLine(JsonConvert.SerializeObject(message, Formatting.None, settings));
                process.StandardInput.Flush();
                Task<string> read = process.StandardOutput.ReadLineAsync();
                if (!read.Wait(TimeSpan.FromSeconds(25)))
                {
                    if (!process.HasExited)
                        process.Kill();
                    throw new TimeoutException("世界推演进程响应超时");
                }
                string line = read.Result;
                if (line == null)
                    throw new IOException("没有收到世界推演结果。 " + ErrorSummary());
                var response = JObject.Parse(line);
                if ((long?)response["id"] != id)
                    throw new InvalidDataException("世界推演结果与请求不匹配");
                return response;
            }
        });

        private string ErrorSummary()
        {
            lock (diagnostics)
                return diagnostics.ToString().Trim();
        }

        public void Dispose()
        {
            // 先终止进程，正在等待数据的后台读操作也会随之结束。
            try
            {
                if (!process.HasExited)
                    process.Kill();
            }
            catch (InvalidOperationException) { }
        }
    }
}

using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using Unity.Collections;
using UnityEngine;
using UnityEngine.Rendering;

namespace S3
{
    public sealed class S3VideoCapture : IDisposable
    {
        const int Width = 960, Height = 540, Fps = 10;
        readonly BlockingCollection<byte[]> frames = new(5);
        readonly RenderTexture full, small;
        readonly Process encoder;
        readonly Task writer;
        readonly MonoBehaviour owner;
        readonly Coroutine routine;
        readonly string statusPath;
        bool waiting, disposed;
        int captured, dropped;

        public S3VideoCapture(MonoBehaviour owner, string output, string ffmpeg)
        {
            this.owner = owner;
            statusPath = Path.Combine(output, "video-status.txt");
            full = new RenderTexture(Screen.width, Screen.height, 0, RenderTextureFormat.ARGB32);
            small = new RenderTexture(Width, Height, 0, RenderTextureFormat.ARGB32);
            full.Create();
            small.Create();
            var movie = Path.Combine(output, "playthrough.mp4");
            encoder = Process.Start(new ProcessStartInfo
            {
                FileName = ffmpeg,
                Arguments = $"-y -loglevel error -f rawvideo -pixel_format rgba -video_size {Width}x{Height} " +
                            $"-framerate {Fps} -i pipe:0 -vf vflip -c:v libx264 -preset ultrafast -crf 20 " +
                            $"-pix_fmt yuv420p \"{movie}\"",
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
            });
            encoder.BeginErrorReadLine();
            writer = Task.Run(Encode);
            routine = owner.StartCoroutine(Capture());
        }

        IEnumerator Capture()
        {
            var end = new WaitForEndOfFrame();
            var due = Time.realtimeSinceStartupAsDouble;
            while (!disposed)
            {
                yield return end;
                var now = Time.realtimeSinceStartupAsDouble;
                if (now < due) continue;
                due = now + 1.0 / Fps;
                if (waiting || frames.Count >= frames.BoundedCapacity)
                {
                    dropped++;
                    continue;
                }
                waiting = true;
                if (full.width != Screen.width || full.height != Screen.height)
                {
                    dropped++;
                    waiting = false;
                    continue;
                }
                ScreenCapture.CaptureScreenshotIntoRenderTexture(full);
                Graphics.Blit(full, small);
                AsyncGPUReadback.Request(small, 0, TextureFormat.RGBA32, request =>
                {
                    waiting = false;
                    if (disposed) return;
                    if (request.hasError) { dropped++; return; }
                    var frame = request.GetData<byte>().ToArray();
                    if (frames.TryAdd(frame)) captured++;
                    else dropped++;
                });
            }
        }

        void Encode()
        {
            try
            {
                using var stream = encoder.StandardInput.BaseStream;
                foreach (var frame in frames.GetConsumingEnumerable())
                    stream.Write(frame, 0, frame.Length);
            }
            catch (IOException) { }
        }

        public void Dispose()
        {
            if (disposed) return;
            disposed = true;
            owner.StopCoroutine(routine);
            frames.CompleteAdding();
            if (!writer.Wait(6000) && !encoder.HasExited) encoder.Kill();
            if (!encoder.WaitForExit(6000)) encoder.Kill();
            encoder.WaitForExit();
            File.WriteAllText(statusPath, $"captured={captured}\ndropped={dropped}\nencoder_exit={encoder.ExitCode}\n");
            encoder.Dispose();
            frames.Dispose();
            full.Release(); small.Release();
            S3ChunkStream.Release(full); S3ChunkStream.Release(small);
        }
    }
}

using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    // 所有 Unity 对象都在主线程操作。进程请求只有一条在途。
    public sealed class S3WorldLoop : IDisposable
    {
        const double TickSeconds = 1.0 / 24;
        readonly S3WorldProcess process;
        readonly S3ChunkStream chunks;
        readonly Queue<JObject> controls = new();
        Task<JObject> pending;
        double nextTick;
        long nextSurfaceTick;
        int stepsSinceChunk;

        public readonly S3SnapshotClock Clock = new();
        public event Action<JObject> SnapshotReceived;
        public event Action<JObject> StepSent;
        public event Action<string, bool> ControlReceived;
        public string Error { get; private set; }
        public string Notice { get; private set; }
        public bool Ready => Clock.Latest != null && chunks.HasCenter && Error == null;
        public int LoadedChunks => chunks.Count;

        public static string RuntimeRoot =>
            Application.isEditor ? Path.GetFullPath(Path.Combine(Application.dataPath, "../.."))
                : Path.Combine(Application.streamingAssetsPath, "S3Runtime");

        public S3WorldLoop(S3ChunkStream chunks, long seed, bool reference)
        {
            this.chunks = chunks;
            process = S3WorldProcess.Open(RuntimeRoot, reference);
            Enqueue(new JObject { ["op"] = "start", ["seed"] = seed });
        }

        public void Enqueue(JObject request) => controls.Enqueue(request);

        public void Pump(double now, Func<JArray> actions)
        {
            if (Error != null) return;
            try { chunks.Pump(); }
            catch (Exception error) { Error = error.Message; return; }
            if (pending != null)
            {
                if (!pending.IsCompleted) return;
                try
                {
                    Accept(pending.GetAwaiter().GetResult(), now);
                }
                catch (Exception error)
                {
                    Error = error.Message;
                    return;
                }
                finally { pending = null; }
            }
            if (controls.Count > 0)
            {
                pending = process.Send(controls.Dequeue());
                return;
            }
            var next = chunks.Next();
            if (next.HasValue && !chunks.IsBuilding && (!Ready || chunks.Count < 9 || stepsSinceChunk >= 3))
            {
                pending = Query("chunk_data", next.Value);
                stepsSinceChunk = 0;
                return;
            }
            if (Ready && now + .001 >= nextTick)
            {
                // 迟到时最多补一拍，防止进程暂停后堆积旧输入。
                nextTick = Math.Max(nextTick + TickSeconds, now - TickSeconds);
                var request = new JObject { ["op"] = "step", ["actions"] = actions() };
                StepSent?.Invoke(request);
                pending = process.Send(request);
                stepsSinceChunk++;
                return;
            }
            if (next.HasValue && !chunks.IsBuilding)
            {
                pending = Query("chunk_data", next.Value);
                stepsSinceChunk = 0;
            }
            else if (Ready && Clock.Tick >= nextSurfaceTick)
            {
                nextSurfaceTick = Clock.Tick + 12;
                pending = Query("chunk_surface", chunks.Center);
            }
        }

        Task<JObject> Query(string op, Vector2Int coord) =>
            process.Send(new JObject { ["op"] = op, ["coord"] = new JArray(coord.x, coord.y) });

        void Accept(JObject reply, double now)
        {
            var op = reply.Value<string>("op");
            if (op is "save" or "load") ControlReceived?.Invoke(op, reply.Value<bool>("ok"));
            if (!reply.Value<bool>("ok"))
            {
                if (op is "start" or "step" or "chunk_data") throw new IOException(reply.Value<string>("error"));
                Notice = reply.Value<string>("error");
                return;
            }
            if (op == "chunk_data")
            {
                chunks.BeginAdd(reply["chunk"]);
                return;
            }
            if (op == "chunk_surface")
            {
                chunks.RefreshSurface(reply["chunk"]);
                return;
            }
            Notice = op switch
            {
                "save" => "已保存",
                "load" => "已读取",
                "switch_module" => "已切换推演模块",
                _ => Notice,
            };
            var reset = op is "start" or "load" or "teleport";
            if (reset)
            {
                nextTick = now;
                nextSurfaceTick = 0;
            }
            var snapshot = (JObject)reply["snapshot"];
            if (op == "step" || reset) Clock.Accept(snapshot, now, reset);
            else Clock.RefreshMetadata(snapshot);
            chunks.Sync(snapshot, op is "start" or "load");
            SnapshotReceived?.Invoke(snapshot);
        }

        public void Dispose() => process.Dispose();
    }
}

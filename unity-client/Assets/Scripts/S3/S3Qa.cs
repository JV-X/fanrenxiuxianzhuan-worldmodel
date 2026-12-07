using System;
using System.IO;
using System.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.Rendering;

namespace S3
{
    public sealed class S3Qa : IDisposable
    {
        readonly string output;
        readonly bool flight;
        readonly S3ExamRoute exam;
        readonly StreamWriter frames, events;
        readonly FrameTiming[] timings = new FrameTiming[1];
        readonly double start = Time.realtimeSinceStartupAsDouble;
        Vector3 origin, far, destination;
        float minimumClearance = float.PositiveInfinity, maximumSpeed;
        double measuredAt, finishAt;
        int invalidCollisions, outOfOrder, frameCount, errors, clientCenterMisses;
        long tick;
        int leg;
        bool screenshot, finished;
        string lastError;
        float distance, returnError;
        Vector2Int initialChunk;
        int chunksSeen;
        readonly System.Collections.Generic.HashSet<Vector2Int> visited = new();

        public static S3Qa FromArguments()
        {
            var args = Environment.GetCommandLineArgs();
            var flag = Array.IndexOf(args, "-s3Qa");
            if (flag < 0 || flag + 1 >= args.Length) return null;
            return new S3Qa(Path.GetFullPath(args[flag + 1]), Array.IndexOf(args, "-s3QaFlight") >= 0,
                Array.IndexOf(args, "-s3QaExam") >= 0);
        }

        S3Qa(string output, bool flight, bool group8)
        {
            this.output = output;
            this.flight = flight;
            Directory.CreateDirectory(output);
            frames = new StreamWriter(Path.Combine(output, "frames.csv"));
            events = new StreamWriter(Path.Combine(output, "events.ndjson"));
            frames.WriteLine("seconds,frame_ms,tick,loaded_chunks,pump_ms,view_sync_ms,player_render_ms,cpu_ms,main_thread_ms,present_wait_ms,gpu_ms");
            Application.logMessageReceived += Log;
            if (group8)
            {
                exam = new S3ExamRoute();
                int milestone = 0;
                exam.Milestone += (group, name) =>
                {
                    Record(new JObject { ["type"] = "milestone", ["group"] = group, ["name"] = name, ["tick"] = tick });
                    ScreenCapture.CaptureScreenshot(Path.Combine(output, $"step-{group}-{++milestone:00}.png"));
                    events.Flush();
                };
            }
        }

        void Log(string condition, string trace, LogType type)
        {
            if (type is LogType.Error or LogType.Assert or LogType.Exception)
            {
                errors++;
                lastError = condition;
                Record(new JObject { ["type"] = "error", ["detail"] = condition, ["stack"] = trace });
            }
        }

        void Record(JObject data) => events.WriteLine(data.ToString(Formatting.None));
        public void Action(JObject input) => Record(new JObject { ["type"] = "input", ["tick"] = tick + 1, ["data"] = input });

        public void Observe(JObject state)
        {
            var next = state.Value<long>("tick");
            if (next != tick + 1 && tick != 0 && (leg > 0 || exam != null) && next != tick) outOfOrder++;
            tick = next;
            foreach (var ev in state["events"])
                Record(new JObject { ["type"] = "world", ["data"] = ev });
            if (exam != null)
            {
                var examChunk = state["current_chunk"];
                visited.Add(new Vector2Int(examChunk[0].Value<int>(), examChunk[1].Value<int>()));
                chunksSeen = visited.Count;
                if (!state.Value<bool>("collision_ready") || !state.Value<bool>("collision_prefetched")) invalidCollisions++;
                exam.Observe(state);
                Record(new JObject
                {
                    ["type"] = "sample", ["tick"] = tick, ["group"] = exam.Group, ["action"] = exam.Label,
                    ["player"] = state["player"], ["ambient"] = state["ambient"], ["surface"] = state["surface"],
                    ["player_render"] = state["render"]["player"], ["pine_render"] = state["render"][S3ExamRoute.Pine],
                    ["pine"] = state["entities"].FirstOrDefault(e => e.Value<string>("id") == S3ExamRoute.Pine),
                    ["transients"] = state["transients"].Count(),
                });
                return;
            }
            var p = S3Wire.ToUnity(state["player"]["pos"]);
            var coord = state["current_chunk"];
            var chunk = new Vector2Int(coord[0].Value<int>(), coord[1].Value<int>());
            if (tick == 0)
            {
                origin = p;
                initialChunk = chunk;
                far = new Vector3(p.x + 3030, p.y + 95, p.z - 4040);
                destination = new Vector3(p.x, p.y + 95, p.z);
                Record(new JObject { ["type"] = "start", ["seed"] = state["seed"], ["modules"] = state["modules"] });
            }
            if (leg <= 0 || leg >= 4) return;
            visited.Add(chunk);
            chunksSeen = Mathf.Max(chunksSeen, visited.Count);
            if (!state.Value<bool>("collision_ready") || !state.Value<bool>("collision_prefetched")) invalidCollisions++;
            var bottom = p.y - state["player"]["half"][1].Value<float>();
            minimumClearance = Mathf.Min(minimumClearance, bottom - state["surface"].Value<float>("height"));
            maximumSpeed = Mathf.Max(maximumSpeed, S3Wire.ToUnity(state["player"]["vel"]).magnitude);
            if (leg == 1 && p.y >= destination.y - .1f) leg = 2;
            if (leg == 2 && Vector3.Distance(p, far) < .16f)
            {
                distance = Vector2.Distance(new Vector2(p.x, p.z), new Vector2(origin.x, origin.z));
                leg = 3;
            }
            if (leg == 3 && chunk == initialChunk && Vector3.Distance(p, destination) < .16f)
            {
                returnError = Vector3.Distance(p, destination);
                leg = 4;
                finishAt = Time.realtimeSinceStartupAsDouble + 1;
            }
        }

        public JArray Inputs()
        {
            if (exam != null) return exam.Inputs();
            if (!flight || leg >= 4) return new JArray();
            if (leg == 0) leg = 1;
            return new JArray(new JObject
            {
                ["kind"] = "waypoint", ["target"] = "player",
                ["position"] = S3Wire.ToWorld(leg == 2 ? far : destination), ["amount"] = 55,
            });
        }

        public void FrameCamera(S3FlightCamera camera, JObject state, float dt)
        {
            if (exam == null || exam.Complete) return;
            var label = exam.Label;
            if (exam.Group == 4 || label.Contains("松木") || label.Contains("烟柱") || label.Contains("焦痕"))
            {
                var pine = state["entities"].FirstOrDefault(e => e.Value<string>("id") == S3ExamRoute.Pine);
                if (pine == null) return;
                var offset = S3Wire.ToUnity(pine["pos"]) - S3Wire.ToUnity(state["player"]["pos"]);
                var yaw = Mathf.Atan2(offset.x, offset.z) * Mathf.Rad2Deg;
                camera.FrameExam(yaw, 9, 3.7f, dt);
            }
            else if (label == "墙后风场" || label == "迎风衣摆")
                camera.FrameExam((float)tick * 6, 12, 2.7f, dt);
            else if (state["player"].Value<string>("stance") == "flying")
                camera.FrameExam(67, 28, 5.5f, dt);
        }

        public void Frame(S3WorldLoop world, int transientCount, double pumpMs, double syncMs, double playerMs)
        {
            if (finished) return;
            var now = Time.realtimeSinceStartupAsDouble;
            if (world.Error != null || now - start > (exam != null ? 900 : flight ? 480 : 45))
            {
                Finish(false, world.Error ?? "实机测试超时", transientCount);
                return;
            }
            if (world.Clock.Latest != null && !world.Ready) clientCenterMisses++;
            if (!world.Ready) return;
            if (measuredAt == 0) measuredAt = now;
            frameCount++;
            FrameTimingManager.CaptureFrameTimings();
            var timing = FrameTimingManager.GetLatestTimings(1, timings) > 0 ? timings[0] : default;
            frames.WriteLine(FormattableString.Invariant($"{now - measuredAt:F6},{Time.unscaledDeltaTime * 1000:F4},{tick},{world.LoadedChunks},{pumpMs:F3},{syncMs:F3},{playerMs:F3},{timing.cpuFrameTime:F3},{timing.cpuMainThreadFrameTime:F3},{timing.cpuMainThreadPresentWaitTime:F3},{timing.gpuFrameTime:F3}"));
            if (!screenshot && world.LoadedChunks >= 9 && now - measuredAt > 4)
            {
                ScreenCapture.CaptureScreenshot(Path.Combine(output, "view.png"));
                screenshot = true;
                if (!flight && exam == null) finishAt = now + 4;
            }
            if (exam != null && exam.Complete && finishAt == 0) finishAt = now + 2;
            if (finishAt == 0 || now < finishAt) return;
            var pass = errors == 0 && screenshot && (!flight ||
                (distance >= 5000 && maximumSpeed >= 54.95f && returnError < .16f &&
                 minimumClearance >= -.02f && invalidCollisions == 0 && outOfOrder == 0));
            if (exam != null)
                pass &= exam.Complete && exam.Checks.Properties().All(property => property.Value.Value<bool>())
                    && transientCount == 0 && invalidCollisions == 0 && outOfOrder == 0;
            Finish(pass, lastError, transientCount);
        }

        void Finish(bool pass, string message, int transientCount)
        {
            finished = true;
            frames.Flush();
            events.Flush();
            var summary = new JObject
            {
                ["passed"] = pass, ["mode"] = exam != null ? "group8" : flight ? "flight" : "smoke",
                ["engine"] = Application.unityVersion,
                ["environment"] = Application.isEditor ? "editor" : "player",
                ["graphics"] = SystemInfo.graphicsDeviceName,
                ["pipeline"] = GraphicsSettings.currentRenderPipeline ? GraphicsSettings.currentRenderPipeline.name : "built-in",
                ["width"] = Screen.width, ["height"] = Screen.height, ["counted_frames"] = frameCount,
                ["tick"] = tick, ["seconds"] = Time.realtimeSinceStartupAsDouble - start,
                ["outbound_m"] = distance, ["return_error_m"] = returnError, ["max_speed_mps"] = maximumSpeed,
                ["visited_chunks"] = chunksSeen, ["lowest_clearance_m"] = !float.IsInfinity(minimumClearance) ? minimumClearance : 0,
                ["invalid_model_collisions"] = invalidCollisions, ["client_center_wait_frames"] = clientCenterMisses,
                ["out_of_order_ticks"] = outOfOrder, ["errors"] = errors, ["error"] = message,
                ["transients_remaining"] = transientCount,
            };
            if (exam != null)
            {
                summary["checks"] = exam.Checks;
                summary["route_complete"] = exam.Complete;
                summary["last_action"] = exam.Label;
            }
            File.WriteAllText(Path.Combine(output, "summary.json"), summary.ToString(Formatting.Indented));
            Debug.Log(pass ? "S3_QA_PASS" : "S3_QA_FAIL");
#if UNITY_EDITOR
            UnityEditor.EditorApplication.isPlaying = false;
#else
            Application.Quit(pass ? 0 : 1);
#endif
        }

        public void Dispose()
        {
            Application.logMessageReceived -= Log;
            frames.Dispose();
            events.Dispose();
        }
    }
}

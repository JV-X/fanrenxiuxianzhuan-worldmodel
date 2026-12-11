using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    sealed class RouteFrameTiming
    {
        struct Sample
        {
            public string section;
            public int route, waypoint, frame, fullCollections;
            public double wallSeconds, wallMs;
            public bool focused;
            public FrameTiming timing;
        }

        readonly FrameTiming[] latest = new FrameTiming[1];
        readonly List<Sample> samples = new(64 * 1024);
        readonly bool readEngineCounters;

        public RouteFrameTiming(bool readEngineCounters)
        {
            this.readEngineCounters = readEngineCounters;
        }

        public void Read(int route, int waypoint, double wallSeconds, double wallMs, bool focused,
            string section = "walk")
        {
            var timing = default(FrameTiming);
            if (readEngineCounters)
            {
                FrameTimingManager.CaptureFrameTimings();
                if (FrameTimingManager.GetLatestTimings(1, latest) > 0)
                    timing = latest[0];
            }
            samples.Add(new Sample
            {
                section = section, route = route, waypoint = waypoint, frame = Time.frameCount, focused = focused,
                wallSeconds = wallSeconds, wallMs = wallMs, fullCollections = GC.CollectionCount(GC.MaxGeneration),
                timing = timing
            });
        }

        public void Save(string path)
        {
            using var stream = new StreamWriter(path);
            stream.WriteLine("route,waypoint,frame,wall_seconds,wall_ms,focused,full_collections," +
                "timing_start,timing_cpu_hz,cpu_ms,main_ms,present_wait_ms,render_ms,gpu_ms,section");
            var clock = readEngineCounters ? FrameTimingManager.GetCpuTimerFrequency() : 0ul;
            foreach (var row in samples)
            {
                // GPU 查询延后返回，用原始时间戳识别采样顺序与重复返回。
                var timing = row.timing;
                stream.WriteLine(FormattableString.Invariant(
                    $"{row.route},{row.waypoint},{row.frame},{row.wallSeconds:F6},{row.wallMs:F3},{(row.focused ? 1 : 0)},{row.fullCollections},{timing.frameStartTimestamp},{clock},{timing.cpuFrameTime:F3},{timing.cpuMainThreadFrameTime:F3},{timing.cpuMainThreadPresentWaitTime:F3},{timing.cpuRenderThreadFrameTime:F3},{timing.gpuFrameTime:F3},{row.section}"));
            }
        }
    }
}

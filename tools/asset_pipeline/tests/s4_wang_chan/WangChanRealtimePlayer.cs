using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public sealed class WangChanRealtimePlayer : MonoBehaviour
{
    [Serializable]
    sealed class Motion
    {
        public string action;
        public int frames, correctedFrames, peakCorrectedVertices;
        public float maxDisplacementM, meanFrameMilliseconds;
    }

    [Serializable]
    sealed class Report
    {
        public bool passed;
        public string graphicsDevice, sourceSha256;
        public List<Motion> motions = new();
    }

    public Animator animator;
    public S4HanLiClothClearance clearance;
    public AnimationClip[] clips;
    public string[] actionNames;
    public string sourceSha256;

    IEnumerator Start()
    {
        var args = Environment.GetCommandLineArgs();
        var outputArg = Array.IndexOf(args, "-s4WangChanOutput");
        if (outputArg < 0)
        {
            using var motion = Play(clips[1]);
            while (true)
                yield return null;
        }

        var output = args[outputArg + 1];
        var report = new Report {
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(), sourceSha256 = sourceSha256
        };
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = 60;
        var endOfFrame = new WaitForEndOfFrame();
        for (var frame = 0; frame < 30; frame++)
            yield return endOfFrame;
        for (var index = 0; index < clips.Length; index++)
        {
            var clip = clips[index];
            using var motion = Play(clip);
            var row = new Motion { action = actionNames[index] };
            report.motions.Add(row);
            var start = Time.realtimeSinceStartupAsDouble;
            var animationStart = Time.timeAsDouble;
            Texture2D screenshot = null;
            while (Time.timeAsDouble - animationStart < clip.length)
            {
                yield return endOfFrame;
                row.frames++;
                if (clearance.CorrectedVertices > 0)
                    row.correctedFrames++;
                if (!screenshot && clearance.CorrectedVertices > 0)
                    screenshot = ScreenCapture.CaptureScreenshotAsTexture();
                row.peakCorrectedVertices = Mathf.Max(row.peakCorrectedVertices, clearance.CorrectedVertices);
                row.maxDisplacementM = Mathf.Max(row.maxDisplacementM, clearance.MaxDisplacement);
            }
            row.meanFrameMilliseconds = (float)((Time.realtimeSinceStartupAsDouble - start) * 1000 / row.frames);
            if (screenshot)
            {
                File.WriteAllBytes(Path.Combine(output, $"realtime-{report.motions.Count}.png"), screenshot.EncodeToPNG());
                Destroy(screenshot);
            }
            clearance.RestoreMesh();
        }
        report.passed = !Application.isEditor && SystemInfo.graphicsDeviceType == GraphicsDeviceType.Metal
            && report.motions.Count == 4 && report.motions.All(row => row.frames >= 10)
            && report.motions.Any(row => row.correctedFrames > 0 && row.maxDisplacementM > .001f);
        File.WriteAllText(Path.Combine(output, "unity-realtime-player.json"), JsonUtility.ToJson(report, true));
        Application.Quit(report.passed ? 0 : 1);
    }

    IDisposable Play(AnimationClip clip)
    {
        animator.Rebind();
        var graph = PlayableGraph.Create("Wang Chan realtime");
        graph.SetTimeUpdateMode(DirectorUpdateMode.GameTime);
        AnimationPlayableOutput.Create(graph, clip.name, animator)
            .SetSourcePlayable(AnimationClipPlayable.Create(graph, clip));
        graph.Play();
        return new Playback(graph);
    }

    readonly struct Playback : IDisposable
    {
        readonly PlayableGraph graph;

        public Playback(PlayableGraph graph) => this.graph = graph;

        public void Dispose() => graph.Destroy();
    }
}

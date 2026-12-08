using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

public static class TianlanPlayerAudit
{
    [Serializable] sealed class Report
    {
        public string source = "小说补做", device, unity, error, inputsSha256;
        public string[] levelsSha256;
        public bool standalone, passed, resetAfterDrop, switchesDisplayWhileFalling;
        public List<CastResult> casts = new();
        public List<DropResult> drops = new();
    }

    [Serializable] sealed class CastResult
    {
        public string action, effect, screenshot;
        public int begins, ends, particles, magenta, changedPixels;
        public float jawDegrees;
        public bool inactiveBefore, activeAtStart, activeAtEnd, inactiveAfter, effectVisible, passed;
    }

    [Serializable] sealed class DropResult
    {
        public string level, action;
        public int steps, bodies, shapes, joints, stableSteps;
        public float rootDropM, minimumSkinM, poseJumpM, poseJumpDegrees;
        public bool passed;
    }

    public static string ReportFolder()
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4TianlanPlayerAudit");
        return index >= 0 && args.Length > index + 1 ? args[index + 1] : null;
    }

    public static IEnumerator Run(TianlanPlayer game, string folder)
    {
        Directory.CreateDirectory(folder);
        var report = new Report { device = SystemInfo.graphicsDeviceType.ToString(),
            unity = Application.unityVersion, standalone = !Application.isEditor, inputsSha256 = game.inputsSha256,
            levelsSha256 = game.displays.Select(level => level.sha256).ToArray() };
        var mode = Physics.simulationMode;
        var iterator = Measure(game, folder, report);
        for (;;)
        {
            object item;
            try
            {
                if (!iterator.MoveNext())
                    break;
                item = iterator.Current;
            }
            catch (Exception exception)
            {
                report.error = exception.ToString();
                break;
            }
            yield return item;
        }
        Physics.simulationMode = mode;
        report.passed = string.IsNullOrEmpty(report.error) && report.standalone && report.device == "Metal"
            && report.casts.Count == 5 && report.casts.All(item => item.passed)
            && report.drops.Count == 9 && report.drops.All(item => item.passed)
            && report.switchesDisplayWhileFalling && report.resetAfterDrop;
        File.WriteAllText(Path.Combine(folder,"standalone-report.json"),JsonUtility.ToJson(report,true) + "\n");
        Application.Quit(report.passed ? 0 : 1);
    }

    static IEnumerator Measure(TianlanPlayer game, string folder, Report report)
    {
        if (!report.standalone || report.device != "Metal")
            yield break;
        Physics.simulationMode = SimulationMode.Script;
        yield return null;
        // 先读回口部施术和雾中状态，再用同一套公开玩法入口做三档九次释放。
        foreach (var entry in new[]
        {
            (1, TianlanPlayerEffects.Aura),
            (2, TianlanPlayerEffects.Fire),
            (3, TianlanPlayerEffects.Mist),
            (3, TianlanPlayerEffects.Decoy),
            (3, TianlanPlayerEffects.Roar),
        })
        {
            game.Play(entry.Item1);
            var clip = game.clips[entry.Item1];
            var cue = clip.events.Single(item => item.effect == entry.Item2);
            var row = new CastResult { action = clip.id, effect = cue.effect, begins = cue.frames[0], ends = cue.frames[1] };
            var frame = 1f / game.animationFps;
            if ((row.begins - 1) * frame < clip.startSeconds)
                game.Play(0);
            else
                game.Seek((row.begins - 1) * frame);
            row.inactiveBefore = !game.CueActive(cue.effect);
            if (game.Motion != entry.Item1)
                game.Play(entry.Item1);
            game.Seek(row.begins / (float)game.animationFps);
            row.activeAtStart = game.CueActive(cue.effect);
            yield return new WaitForEndOfFrame();
            yield return new WaitForEndOfFrame();
            row.particles = cue.effect is TianlanPlayerEffects.Aura or TianlanPlayerEffects.Fire or TianlanPlayerEffects.Mist
                ? game.CueParticles(cue.effect) : 0;
            row.jawDegrees = game.JawOpening;
            row.effectVisible = cue.effect switch
            {
                TianlanPlayerEffects.Aura => row.particles > 0,
                TianlanPlayerEffects.Fire => row.particles > 0 && row.jawDegrees > 14,
                TianlanPlayerEffects.Mist => row.particles > 0 && row.jawDegrees > 12,
                TianlanPlayerEffects.Decoy => game.DecoyVisible,
                TianlanPlayerEffects.Roar => !game.TargetArcsVisible,
                _ => false
            };
            row.screenshot = "cast-" + row.effect + ".png";
            var drawn = Capture(game.cameraView, Path.Combine(folder,row.screenshot));
            game.SetCueRenderProbe(cue.effect, true);
            Color32[] without;
            try { without = Capture(game.cameraView, null); }
            finally { game.SetCueRenderProbe(cue.effect, false); }
            row.magenta = drawn.Count(pixel => pixel.r >= 245 && pixel.b >= 245 && pixel.g <= 9);
            row.changedPixels = drawn.Zip(without, (pixel, other) => Math.Abs(pixel.r-other.r)
                + Math.Abs(pixel.g-other.g) + Math.Abs(pixel.b-other.b)).Count(delta => delta > 20);
            game.Seek(row.ends / (float)game.animationFps);
            row.activeAtEnd = game.CueActive(cue.effect);
            var firstInactive = (row.ends + 1) / (float)game.animationFps;
            if (firstInactive > clip.endSeconds)
                game.Play(0);
            else
                game.Seek(firstInactive);
            row.inactiveAfter = !game.CueActive(cue.effect)
                && (cue.effect != TianlanPlayerEffects.Roar || game.TargetArcsVisible);
            row.passed = row.inactiveBefore && row.activeAtStart && row.activeAtEnd && row.inactiveAfter
                && row.effectVisible && row.magenta < 15
                && row.changedPixels > (cue.effect == TianlanPlayerEffects.Roar ? 8 : 30);
            report.casts.Add(row);
        }
        for (var level = 0; level < game.displays.Length; level++)
        foreach (var pose in new[]
        {
            (1,13,Vector3.zero),
            (0,15,new Vector3(5,0,108)),
            (2,14,new Vector3(27,0,-16))
        })
        {
            game.ResetActor();
            game.ChooseDisplay(level);
            game.Play(pose.Item1);
            game.Seek(pose.Item2/(float)game.animationFps);
            game.Release(pose.Item3);
            for (var step = 0; step < 540 && !game.Landing.Settled; step++)
            {
                Physics.Simulate(1f / 60f);
                game.ObservePhysics();
                if (level == 0 && pose.Item1 == 1 && step == 40)
                {
                    var stateBefore = game.Landing;
                    game.ChooseDisplay(2);
                    report.switchesDisplayWhileFalling = game.Selected == 2 && game.Falling
                        && !stateBefore.Settled && ReferenceEquals(stateBefore,game.Landing);
                    game.ChooseDisplay(0);
                }
            }
            var state = game.Landing;
            var result = new DropResult { level = game.displays[level].name, action = game.clips[pose.Item1].id,
                steps = state.steps, bodies = state.bodies, joints = state.joints, shapes = state.shapes,
                rootDropM = state.mainDropM, minimumSkinM = state.lowestSkinM, stableSteps = state.stableSteps,
                poseJumpM = state.startPositionGapM, poseJumpDegrees = state.startRotationGapDegrees };
            result.passed = state.Settled && state.bodies == 25 && state.joints == 24 && state.shapes == 46
                && state.fallbackBoxes == 0 && state.mainDropM > .65f && state.startPositionGapM < .001f
                && state.startRotationGapDegrees < .05f && state.lowestSkinM >= -.10f && state.lowestSkinM <= .085f;
            report.drops.Add(result);
            if (level == 0)
                Capture(game.cameraView, Path.Combine(folder, "settled-" + result.action + ".png"));
            yield return null;
        }
        game.ResetActor();
        game.Play(2);
        game.Seek(14f/24);
        report.resetAfterDrop = !game.Falling && game.CueActive(TianlanPlayerEffects.Fire);
    }

    static Color32[] Capture(Camera camera, string file)
    {
        var target = new RenderTexture(1280,720,24,RenderTextureFormat.ARGB32);
        var image = new Texture2D(1280,720,TextureFormat.RGB24,false);
        var previous = RenderTexture.active;
        try
        {
            RenderPipeline.SubmitRenderRequest(camera,new RenderPipeline.StandardRequest { destination = target });
            RenderTexture.active = target;
            image.ReadPixels(new Rect(0,0,1280,720),0,0);
            if (file != null)
                File.WriteAllBytes(file,image.EncodeToPNG());
            return image.GetPixels32();
        }
        finally
        {
            RenderTexture.active = previous;
            target.Release();
            UnityEngine.Object.Destroy(target);
            UnityEngine.Object.Destroy(image);
        }
    }
}

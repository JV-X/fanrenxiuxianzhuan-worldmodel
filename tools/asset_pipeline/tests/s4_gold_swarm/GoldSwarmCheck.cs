using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

public static class GoldSwarmCheck
{
    [Serializable] sealed class Inputs { public Level[] levels; }
    [Serializable] sealed class Level { public int lod, count; public string path, sha256; public Motion[] motions; }
    [Serializable] sealed class Motion { public string name; public float time; public Agent[] agents; }
    [Serializable] sealed class Agent { public string name; public Vector3 start, sample; }
    [Serializable] sealed class Result
    {
        public bool passed;
        public string unity = Application.unityVersion;
        public string graphics = SystemInfo.graphicsDeviceType.ToString();
        public List<Check> levels = new();
        public List<string> failures = new();
    }
    [Serializable] sealed class Check
    {
        public int lod, count, wings, uniqueMeshes;
        public string sha256;
        public List<MotionCheck> motions = new();
    }
    [Serializable] sealed class MotionCheck
    {
        public string name;
        public float sampleSeconds, meanTravelM, maxDccErrorM, maxLoopSeamM, maxWingLoopDegrees, meanSignedTravelXM;
        public float horizontalSpanM, heightSpanM, laneGapM, meanLaneGapAtStartM, meanLaneGapAtSampleM;
        public int movingInsects, animatedWings;
        public string screenshot;
        public int goldPixels;
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        string Arg(string key) => args[Array.IndexOf(args, key) + 1];
        var output = Arg("-swarmReport");
        var directory = Path.GetDirectoryName(output);
        var inputs = JsonUtility.FromJson<Inputs>(File.ReadAllText(Arg("-swarmInputs")));
        var result = new Result();
        var capture = args.Contains("-swarmCapture");
        if (capture && SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
            result.failures.Add("请求截图时 Unity 未提供图形设备。");
        foreach (var level in inputs.levels)
        {
            try { result.levels.Add(Inspect(level, directory, capture && SystemInfo.graphicsDeviceType != GraphicsDeviceType.Null)); }
            catch (Exception error) { result.failures.Add($"LOD{level.lod}：{error.Message}"); }
        }
        result.passed = result.failures.Count == 0 && result.levels.Count == 3;
        File.WriteAllText(output, JsonUtility.ToJson(result, true) + "\n");
        if (!result.passed)
            throw new InvalidOperationException(string.Join("\n", result.failures));
    }

    static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    static Check Inspect(Level level, string output, bool render)
    {
        var asset = AssetDatabase.LoadAssetAtPath<GameObject>(level.path);
        Require(asset != null, "Unity glTF 导入失败");
        var model = (GameObject)PrefabUtility.InstantiatePrefab(asset);
        try
        {
            var hierarchy = model.GetComponentsInChildren<Transform>(true).ToLookup(node => node.name);
            var root = hierarchy["GoldInsectSwarm"].Single();
            var count = root.childCount;
            Require(count == level.count, $"个体数为 {count}，应为 {level.count}");
            var names = Enumerable.Range(1, count).Select(index => $"Insect_{index:000}").ToArray();
            var bodies = names.Select(name => hierarchy[name].Single()).ToArray();
            var wings = names.SelectMany(name => new[] { hierarchy[name + "_WingL"].Single(), hierarchy[name + "_WingR"].Single() }).ToArray();
            for (int i = 0; i < bodies.Length; i++)
                Require(bodies[i].parent == root && wings[2 * i].parent == bodies[i] && wings[2 * i + 1].parent == bodies[i], "翼与虫身层级不一致");
            var meshes = model.GetComponentsInChildren<MeshFilter>().Select(filter => filter.sharedMesh).Distinct().ToArray();
            Require(meshes.Length == 3, "同档个体应共享三份网格");
            var clips = AssetDatabase.LoadAllAssetsAtPath(level.path).OfType<AnimationClip>().ToLookup(clip => clip.name);
            var row = new Check { lod = level.lod, count = count, wings = wings.Length, uniqueMeshes = meshes.Length, sha256 = level.sha256 };
            foreach (var motion in level.motions)
            {
                var clip = clips[motion.name].Single();
                Require(Mathf.Abs(clip.length - 4) <= .005f, $"{motion.name} 时长 {clip.length:F3} 秒");
                var check = Measure(model, bodies, wings, clip, motion);
                if (render && level.lod == 0)
                    Capture(model, clip, motion, output, check);
                row.motions.Add(check);
            }
            return row;
        }
        finally { UnityEngine.Object.DestroyImmediate(model); }
    }

    static float MeanLaneGap(Vector3[] points)
    {
        var centers = Enumerable.Range(0, 3).Select(lane =>
            points.Where((point, index) => index % 3 == lane).Aggregate(Vector3.zero, (sum, point) => sum + point) / (points.Length / 3)).ToArray();
        return (Vector3.Distance(centers[0], centers[1]) + Vector3.Distance(centers[1], centers[2])
            + Vector3.Distance(centers[0], centers[2])) / 3;
    }

    static MotionCheck Measure(GameObject model, Transform[] bodies, Transform[] wings, AnimationClip clip, Motion motion)
    {
        clip.SampleAnimation(model, 0);
        var start = bodies.Select(body => body.localPosition).ToArray();
        var wingStart = wings.Select(wing => wing.localRotation).ToArray();
        clip.SampleAnimation(model, motion.time);
        var sample = bodies.Select(body => body.localPosition).ToArray();
        var movement = start.Zip(sample, Vector3.Distance).ToArray();
        // 翼拍错相且掠过检查点恰逢完整周期，合并后两帧的采样。
        clip.SampleAnimation(model, motion.time + 1f / 24f);
        var firstWingTravel = wings.Zip(wingStart, (wing, rotation) => Quaternion.Angle(wing.localRotation, rotation)).ToArray();
        clip.SampleAnimation(model, motion.time + 2f / 24f);
        var animatedWings = Enumerable.Range(0, wings.Length).Count(i =>
            Mathf.Max(firstWingTravel[i], Quaternion.Angle(wings[i].localRotation, wingStart[i])) >= 2);
        var measure = new MotionCheck
        {
            name = motion.name,
            sampleSeconds = motion.time,
            horizontalSpanM = sample.Max(p => p.x) - sample.Min(p => p.x),
            heightSpanM = sample.Max(p => p.y) - sample.Min(p => p.y),
            meanTravelM = movement.Average(),
            movingInsects = movement.Count(value => value >= .2f),
            animatedWings = animatedWings,
            maxDccErrorM = Enumerable.Range(0, bodies.Length).Max(i => Mathf.Max(Vector3.Distance(start[i], motion.agents[i].start),
                Vector3.Distance(sample[i], motion.agents[i].sample))),
            meanSignedTravelXM = sample.Zip(start, (current, before) => current.x - before.x).Average(),
            meanLaneGapAtStartM = MeanLaneGap(start),
            meanLaneGapAtSampleM = MeanLaneGap(sample),
        };
        clip.SampleAnimation(model, clip.length);
        measure.maxLoopSeamM = bodies.Zip(start, (body, point) => Vector3.Distance(body.localPosition, point)).Max();
        measure.maxWingLoopDegrees = wings.Zip(wingStart, (wing, rotation) => Quaternion.Angle(wing.localRotation, rotation)).Max();
        Require(measure.maxDccErrorM <= .001f && measure.maxLoopSeamM <= .001f && measure.maxWingLoopDegrees < .1f,
            $"{motion.name} 回读偏差 {measure.maxDccErrorM} 米，循环接缝 {measure.maxLoopSeamM} 米和 {measure.maxWingLoopDegrees} 度");
        Require(measure.movingInsects == bodies.Length && measure.animatedWings == wings.Length,
            $"{motion.name} 个体运动或翼拍不足（{measure.movingInsects} 虫，{measure.animatedWings} 翼）");
        if (motion.name == "gather")
            Require(measure.meanLaneGapAtSampleM < .6f * measure.meanLaneGapAtStartM && measure.horizontalSpanM > 3.4f && measure.heightSpanM > 1,
                $"汇聚轴或双翼宽度不足：{measure.meanLaneGapAtStartM:F2} -> {measure.meanLaneGapAtSampleM:F2} 米，水平宽 {measure.horizontalSpanM:F2} 米");
        else
        {
            var laneHeights = Enumerable.Range(0, 3).Select(lane => sample.Where((point, index) => index % 3 == lane).Average(point => point.y)).ToArray();
            measure.laneGapM = Mathf.Min(laneHeights[1] - laneHeights[0], laneHeights[2] - laneHeights[1]);
            Require(measure.meanSignedTravelXM < -4 && measure.laneGapM > .75f,
                $"三束并行轴或方向错误：最小垂直间距 {measure.laneGapM:F2} 米，横移 {measure.meanSignedTravelXM:F2} 米");
        }
        return measure;
    }

    static void Capture(GameObject model, AnimationClip clip, Motion motion, string output, MotionCheck row)
    {
        clip.SampleAnimation(model, motion.name == "dash" ? 1.08f : motion.time);
        var camera = new GameObject("Swarm Check Camera").AddComponent<Camera>();
        var frame = new RenderTexture(720, 432, 16);
        var pixels = new Texture2D(frame.width, frame.height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        try
        {
            camera.transform.position = new Vector3(0, 2.2f, 10);
            camera.transform.LookAt(new Vector3(0, 1.69f, 0));
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(.020f, .033f, .055f);
            camera.orthographic = true;
            camera.orthographicSize = motion.name == "dash" ? 2.65f : 2.05f;
            camera.targetTexture = frame;
            camera.Render();
            RenderTexture.active = frame;
            pixels.ReadPixels(new Rect(0, 0, frame.width, frame.height), 0, 0);
            pixels.Apply();
            row.goldPixels = pixels.GetPixels32().Count(pixel => pixel.r > 85 && pixel.r > pixel.b * 1.34 && pixel.g > pixel.b);
            Require(row.goldPixels > 150, $"{motion.name} 图像的金色虫群像素不足：{row.goldPixels}");
            row.screenshot = motion.name + "-unity.png";
            File.WriteAllBytes(Path.Combine(output, row.screenshot), pixels.EncodeToPNG());
        }
        finally
        {
            RenderTexture.active = previous;
            camera.targetTexture = null;
            UnityEngine.Object.DestroyImmediate(pixels);
            UnityEngine.Object.DestroyImmediate(frame);
            UnityEngine.Object.DestroyImmediate(camera.gameObject);
        }
    }
}

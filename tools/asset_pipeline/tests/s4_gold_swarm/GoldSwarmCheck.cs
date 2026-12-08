using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using static GoldSwarmMotionCheck;

public static class GoldSwarmCheck
{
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

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        string Arg(string key) => args[Array.IndexOf(args, key) + 1];
        var output = Arg("-swarmReport");
        var directory = Path.GetDirectoryName(output);
        var inputs = JsonUtility.FromJson<GoldSwarmInputs>(File.ReadAllText(Arg("-swarmInputs")));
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

    static Check Inspect(GoldSwarmInputs.Level level, string output, bool render)
    {
        var asset = AssetDatabase.LoadAssetAtPath<GameObject>(level.path);
        Require(asset != null, "Unity glTF 导入失败");
        var model = (GameObject)PrefabUtility.InstantiatePrefab(asset);
        try
        {
            var (bodies, wings) = Bind(model, level.count);
            var meshes = model.GetComponentsInChildren<MeshFilter>().Select(filter => filter.sharedMesh).Distinct().ToArray();
            Require(meshes.Length == 3, "同档个体应共享三份网格");
            var clips = AssetDatabase.LoadAllAssetsAtPath(level.path).OfType<AnimationClip>().ToLookup(clip => clip.name);
            var row = new Check { lod = level.lod, count = bodies.Length, wings = wings.Length, uniqueMeshes = meshes.Length, sha256 = level.sha256 };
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

    static void Capture(GameObject model, AnimationClip clip, GoldSwarmInputs.Motion motion, string output, MotionCheck row)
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

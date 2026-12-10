using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public static class FengXiCheck
{
    const string InputFolder = "Assets/FengXi/";
    static readonly string[] Actions = { "hover", "wingbeat", "bank" };

    [Serializable]
    sealed class Motion
    {
        public string id;
        public int frames, stretched, compressed;
        public float travel;
        public bool visible;
    }

    [Serializable]
    sealed class Level
    {
        public string id, sha256;
        public int bones, triangles;
        public bool front, back, passed;
        public Motion[] motions;
    }

    [Serializable]
    sealed class Report
    {
        public string device, version;
        public bool passed;
        public Level[] levels;
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var outputArg = Array.IndexOf(args, "-s4FengXiOutput");
        if (outputArg < 0 || outputArg + 1 >= args.Length || SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal)
            throw new InvalidOperationException("风希编辑器回读需要 Metal 和输出目录");
        var folder = args[outputArg + 1];
        Directory.CreateDirectory(folder);
        var camera = CreateStage();
        var aim = Vector3.up * 2.6f;
        camera.orthographicSize = 3.2f;
        var report = new Report { device = SystemInfo.graphicsDeviceType.ToString(), version = Application.unityVersion,
            levels = Enumerable.Range(0, 3).Select(lod => Check(lod, camera, aim, folder)).ToArray() };
        report.passed = report.device == "Metal" && report.levels.All(level => level.passed);
        File.WriteAllText(Path.Combine(folder, "unity-report.json"), JsonUtility.ToJson(report, true) + "\n");
        if (!report.passed)
            throw new InvalidOperationException("风希三档导入、动作或画面回读未通过");
    }

    static Level Check(int lod, Camera camera, Vector3 aim, string folder)
    {
        var id = $"LOD{lod}";
        var path = InputFolder + id + ".glb";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        var model = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        var scratch = new Mesh();
        try
        {
            var skin = model.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
            skin.updateWhenOffscreen = true;
            var animator = model.GetComponentInChildren<Animator>() ?? model.AddComponent<Animator>();
            animator.runtimeAnimatorController = null;
            animator.applyRootMotion = false;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            camera.transform.position = aim + Vector3.forward * 14f;
            camera.transform.LookAt(aim);
            var front = CaptureSkin(camera, skin, Path.Combine(folder, id + "-front.png"));
            camera.transform.position = aim - Vector3.forward * 14f;
            camera.transform.LookAt(aim);
            var back = CaptureSkin(camera, skin, Path.Combine(folder, id + "-back.png"));
            camera.transform.position = aim + new Vector3(3.2f, 1.1f, 15f);
            camera.transform.LookAt(aim);
            skin.BakeMesh(scratch);
            var rest = scratch.vertices;
            var triangles = scratch.triangles;
            var edges = new HashSet<(int, int)>();
            for (var index = 0; index < triangles.Length; index += 3)
            for (var side = 0; side < 3; side++)
            {
                var a = triangles[index + side];
                var b = triangles[index + (side + 1) % 3];
                edges.Add((Math.Min(a, b), Math.Max(a, b)));
            }
            var lengths = edges.Select(edge => (edge.Item1, edge.Item2, Vector3.Distance(rest[edge.Item1], rest[edge.Item2])))
                .Where(edge => edge.Item3 > .00001f).ToArray();
            var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().ToDictionary(clip => clip.name);
            using var sha = SHA256.Create();
            using var input = File.OpenRead(path);
            var level = new Level { id = id, bones = skin.bones.Length, triangles = triangles.Length / 3,
                sha256 = BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant(), front = front, back = back,
                motions = Actions.Select(action => Measure(clips[action], animator, skin, scratch, rest, lengths,
                    camera, Path.Combine(folder, id + "-" + action + ".png"))).ToArray() };
            level.passed = level.bones == 18 && front && back && clips.Count == Actions.Length
                && level.motions.All(motion => motion.frames == 49 && motion.stretched == 0 && motion.compressed == 0
                    && motion.travel > .05f && motion.visible);
            return level;
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(scratch);
            UnityEngine.Object.DestroyImmediate(model);
        }
    }

    static Motion Measure(AnimationClip clip, Animator animator, SkinnedMeshRenderer skin, Mesh scratch,
        Vector3[] rest, (int, int, float)[] edges, Camera camera, string picture)
    {
        var result = new Motion { id = clip.name };
        var graph = PlayableGraph.Create("风希动作回读");
        try
        {
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var playable = AnimationClipPlayable.Create(graph, clip);
            playable.SetSpeed(0);
            AnimationPlayableOutput.Create(graph, "风希", animator).SetSourcePlayable(playable);
            graph.Play();
            if (Mathf.Abs(clip.length - 49f / 24f) > .0001f)
                throw new InvalidOperationException($"{clip.name} 实际导入时长不符");
            for (var frame = 1; frame <= 49; frame++)
            {
                playable.SetTime(frame / 24f);
                graph.Evaluate(0);
                skin.BakeMesh(scratch);
                var vertices = scratch.vertices;
                var compressed = 0;
                var stretched = 0;
                foreach (var (a, b, length) in edges)
                {
                    var ratio = Vector3.Distance(vertices[a], vertices[b]) / length;
                    if (ratio > 1.5f) stretched++;
                    if (ratio < .5f) compressed++;
                }
                result.stretched = Mathf.Max(result.stretched, stretched);
                result.compressed = Mathf.Max(result.compressed, compressed);
                result.travel = Mathf.Max(result.travel, vertices.Zip(rest, Vector3.Distance).Max());
                result.frames++;
                if (frame == 13)
                    result.visible = CaptureSkin(camera, skin, picture);
            }
        }
        finally
        {
            graph.Destroy();
        }
        return result;
    }

    static Camera CreateStage()
    {
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var camera = new GameObject("风希验收机位").AddComponent<Camera>();
        camera.orthographic = true;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.123f, .17f, .224f);
        var light = new GameObject("验收主光").AddComponent<Light>();
        light.type = LightType.Directional;
        light.transform.rotation = Quaternion.Euler(43, -36, 0);
        light.intensity = 1.9f;
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.53f, .57f, .62f);
        return camera;
    }

    static bool CaptureSkin(Camera camera, SkinnedMeshRenderer skin, string file)
    {
        var baked = new Mesh();
        skin.BakeMesh(baked);
        var proxy = new GameObject("当前蒙皮");
        proxy.transform.SetParent(skin.transform, false);
        proxy.AddComponent<MeshFilter>().sharedMesh = baked;
        proxy.AddComponent<MeshRenderer>().sharedMaterials = skin.sharedMaterials;
        var hidden = skin.forceRenderingOff;
        skin.forceRenderingOff = true;
        var target = new RenderTexture(1280, 720, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(1280, 720, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        var asynchronous = ShaderUtil.allowAsyncCompilation;
        try
        {
            ShaderUtil.allowAsyncCompilation = false;
            var request = new RenderPipeline.StandardRequest { destination = target };
            RenderPipeline.SubmitRenderRequest(camera, request);
            RenderPipeline.SubmitRenderRequest(camera, request);
            RenderTexture.active = target;
            image.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
            var pixels = image.GetPixels32();
            var background = pixels[0];
            var subject = pixels.Count(color => Math.Abs(color.r-background.r) + Math.Abs(color.g-background.g)
                + Math.Abs(color.b-background.b) > 15);
            var magenta = pixels.Count(color => color.r >= 245 && color.g < 10 && color.b >= 245);
            File.WriteAllBytes(file, image.EncodeToPNG());
            return subject > 500 && magenta < 15;
        }
        finally
        {
            ShaderUtil.allowAsyncCompilation = asynchronous;
            RenderTexture.active = previous;
            skin.forceRenderingOff = hidden;
            UnityEngine.Object.DestroyImmediate(target);
            UnityEngine.Object.DestroyImmediate(image);
            UnityEngine.Object.DestroyImmediate(proxy);
            UnityEngine.Object.DestroyImmediate(baked);
        }
    }

}

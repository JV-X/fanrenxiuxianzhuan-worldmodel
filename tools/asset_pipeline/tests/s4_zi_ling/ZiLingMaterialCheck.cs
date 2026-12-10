using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class ZiLingMaterialCheck
{
    const string AssemblyPath = "Assets/Character/WithVeil.glb";
    const string BodyPath = "Assets/Character/P2Body.glb";
    const string VeilPath = "Assets/Character/Veil.glb";
    const string TestMaterial = "ZiLing_Violet_Silk";
    const int Resolution = 480;

    [Serializable]
    sealed class Report
    {
        public string unity, device, bodySha256, veilSha256, assembledSha256, shader;
        public int bodyMeshes, pbrSlots, assembledMeshes, assembledAnchors;
        public int queue, meshes, anchors, frontDifference, obliqueDifference;
        public int lightBackgroundDifference, frontOccluderDifference, rearOccluderDifference;
        public int errorMaterialPixels;
        public bool passed;
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4VeilOutput");
        if (index < 0 || index + 1 >= args.Length)
            throw new ArgumentException("缺少紫灵面纱验收目录");
        string output = args[index + 1];
        Directory.CreateDirectory(output);
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        Require(pipeline != null, "未找到正式 PC 渲染管线");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var body = Import(BodyPath);
        var veil = Import(VeilPath);
        var assembled = Import(AssemblyPath);
        var meshes = veil.GetComponentsInChildren<MeshRenderer>(true);
        var anchors = veil.GetComponentsInChildren<Transform>(true)
            .Count(node => node.name.StartsWith("VeilMount_", StringComparison.Ordinal));
        var silk = meshes.SelectMany(renderer => renderer.sharedMaterials)
            .Single(material => material != null && material.name == TestMaterial);
        var report = new Report
        {
            unity = Application.unityVersion,
            device = SystemInfo.graphicsDeviceType.ToString(),
            bodySha256 = Digest(BodyPath),
            veilSha256 = Digest(VeilPath),
            assembledSha256 = Digest(AssemblyPath),
            shader = silk.shader.name,
            queue = silk.renderQueue,
            meshes = meshes.Length,
            anchors = anchors
        };
        Require(report.device == "Metal", "此轮需要 Metal 图形设备");
        Require(report.meshes == 6 && report.anchors == 3, "面纱六件或三个挂点缺失");
        Require(silk.shader.isSupported && report.queue >= (int)RenderQueue.Transparent
            && report.queue < (int)RenderQueue.Overlay, "描绘紫纱的透明通道不可用");
        var bodyRenderers = body.GetComponentsInChildren<MeshRenderer>(true);
        report.bodyMeshes = bodyRenderers.Length;
        var bodyMaterials = bodyRenderers.SelectMany(renderer => renderer.sharedMaterials).ToArray();
        report.pbrSlots = bodyMaterials.Count(material => material && material.shader.isSupported &&
            new[]{"baseColorTexture","normalTexture","metallicRoughnessTexture"}.All(property =>
                material.HasProperty(property) && material.GetTexture(property) != null &&
                material.GetTexture(property).width == 2048 && material.GetTexture(property).height == 2048));
        report.assembledMeshes = assembled.GetComponentsInChildren<MeshRenderer>(true).Length;
        report.assembledAnchors = assembled.GetComponentsInChildren<Transform>(true)
            .Count(node => node.name.StartsWith("VeilMount_", StringComparison.Ordinal));
        Require(report.bodyMeshes == 58 && report.pbrSlots == 58, "头身 PBR 分件或贴图不符");
        Require(report.assembledMeshes == 64 && report.assembledAnchors == 3, "合体版分件或挂点不符");
        assembled.SetActive(false);
        var neutralShader = Shader.Find("Universal Render Pipeline/Lit");
        Require(neutralShader != null && neutralShader.isSupported, "白模验收材质不可用");
        var neutral = new Material(neutralShader);
        neutral.SetColor("_BaseColor", new Color(.53f, .51f, .49f));
        neutral.SetFloat("_Smoothness", .25f);

        var camera = new GameObject("验收相机").AddComponent<Camera>();
        camera.orthographic = true;
        camera.orthographicSize = .165f;
        camera.nearClipPlane = .025f;
        camera.farClipPlane = 3f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        var dark = new Color(.08f, .085f, .1f);
        camera.backgroundColor = dark;
        var aim = new Vector3(.002f, 1.455f, .162f);
        var light = new GameObject("验收主光").AddComponent<Light>();
        light.type = LightType.Directional;
        light.intensity = .78f;
        light.transform.rotation = Quaternion.Euler(32f, 163f, 0f);
        var fill = new GameObject("验收补光").AddComponent<Light>();
        fill.type = LightType.Directional;
        fill.intensity = .52f;
        fill.transform.rotation = Quaternion.Euler(24f, -20f, 0f);
        var rim = new GameObject("验收后光").AddComponent<Light>();
        rim.type = LightType.Directional;
        rim.intensity = .34f;
        rim.transform.rotation = Quaternion.Euler(31f, 255f, 0f);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.28f, .28f, .28f);
        var blocker = GameObject.CreatePrimitive(PrimitiveType.Cube);
        blocker.name = "验收深度参照";
        blocker.GetComponent<MeshRenderer>().sharedMaterial = neutral;
        blocker.transform.localScale = new Vector3(.016f, .016f, .002f);
        blocker.SetActive(false);
        var previousTarget = RenderTexture.active;
        var frame = new RenderTexture(Resolution, Resolution, 24, RenderTextureFormat.ARGB32);
        var pixels = new Texture2D(Resolution, Resolution, TextureFormat.RGB24, false);
        camera.targetTexture = frame;
        try
        {
            Aim(Vector3.forward);
            Shot(null, false);
            Shot(null, true);
            var front = Shot("front.png", true);
            var bare = Shot("front-without-veil.png", false);
            report.frontDifference = Difference(front, bare, 160, 75, 320, 300);
            Aim(new Vector3(.65f, .10f, 1f));
            var oblique = Shot("oblique.png", true);
            report.obliqueDifference = Difference(oblique,
                Shot("oblique-without-veil.png", false), 140, 75, 340, 320);
            report.errorMaterialPixels = ErrorMaterialPixels(front) + ErrorMaterialPixels(bare)
                + ErrorMaterialPixels(oblique);
            aim = new Vector3(0, .84f, 0);
            camera.orthographicSize = .96f;
            camera.farClipPlane = 5f;
            Aim(new Vector3(0, .02f, 2.45f));
            Shot("full-front.png", true);
            Aim(new Vector3(.9f, .12f, -2.45f));
            Shot("full-back.png", true);
            Aim(new Vector3(1.33f, .02f, 2.45f));
            Shot("full-oblique.png", true);
            body.SetActive(false);
            assembled.SetActive(true);
            var combined = Shot("full-assembled.png", false);
            assembled.SetActive(false);
            report.errorMaterialPixels += ErrorMaterialPixels(combined);
            aim = new Vector3(.002f, 1.455f, .162f);
            camera.orthographicSize = .165f;
            Aim(Vector3.forward);
            var veilDark = Shot("veil-dark.png", true);
            camera.backgroundColor = new Color(.75f, .75f, .75f);
            report.lightBackgroundDifference = Difference(veilDark, Shot("veil-light.png", true), 235, 230, 245, 240);
            camera.backgroundColor = dark;
            blocker.SetActive(true);
            blocker.transform.position = new Vector3(aim.x, aim.y, .285f);
            report.frontOccluderDifference = Difference(Shot("occluder-in-front.png", true),
                Shot(null, false), 235, 230, 245, 240);
            blocker.transform.position = new Vector3(aim.x, aim.y, .216f);
            report.rearOccluderDifference = Difference(Shot("occluder-behind.png", true),
                Shot(null, false), 235, 230, 245, 240);

            void Aim(Vector3 direction)
            {
                camera.transform.position = aim + direction;
                camera.transform.LookAt(aim);
            }

            Color32[] Shot(string file, bool visible)
            {
                veil.SetActive(visible);
                camera.Render();
                camera.Render();
                RenderTexture.active = frame;
                pixels.ReadPixels(new Rect(0, 0, Resolution, Resolution), 0, 0);
                pixels.Apply(false);
                if (file != null)
                    File.WriteAllBytes(Path.Combine(output, file), pixels.EncodeToPNG());
                return pixels.GetPixels32();
            }
        }
        finally
        {
            RenderTexture.active = previousTarget;
            camera.targetTexture = null;
            frame.Release();
            UnityEngine.Object.DestroyImmediate(frame);
            UnityEngine.Object.DestroyImmediate(pixels);
            UnityEngine.Object.DestroyImmediate(neutral);
        }

        report.passed = report.frontDifference >= 1000 && report.obliqueDifference >= 1000
            && report.lightBackgroundDifference >= 90
            && report.frontOccluderDifference == 0 && report.rearOccluderDifference >= 90
            && report.errorMaterialPixels == 0;
        File.WriteAllText(Path.Combine(output, "unity-material-report.json"), JsonUtility.ToJson(report, true));
        Require(report.passed, "紫纱半透及前后遮挡检查未通过");
    }

    static GameObject Import(string path)
    {
        AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceSynchronousImport | ImportAssetOptions.ForceUpdate);
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        Require(prefab != null, $"glTFast 未载入 {path}");
        return (GameObject)PrefabUtility.InstantiatePrefab(prefab);
    }

    static int Difference(Color32[] first, Color32[] second, int x0, int y0, int x1, int y1)
    {
        int changed = 0;
        for (int y = y0; y < y1; y++)
        for (int x = x0; x < x1; x++)
        {
            int i = y * Resolution + x;
            var a = first[i];
            var b = second[i];
            if (Math.Abs(a.r - b.r) + Math.Abs(a.g - b.g) + Math.Abs(a.b - b.b) > 14)
                changed++;
        }
        return changed;
    }

    static int ErrorMaterialPixels(Color32[] pixels) =>
        pixels.Count(pixel => pixel.r >= 248 && pixel.b >= 248 && pixel.g <= 8);

    static string Digest(string path)
    {
        using var algorithm = SHA256.Create();
        using var stream = File.OpenRead(path);
        return BitConverter.ToString(algorithm.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static void Require(bool valid, string message)
    {
        if (!valid)
            throw new InvalidOperationException(message);
    }
}

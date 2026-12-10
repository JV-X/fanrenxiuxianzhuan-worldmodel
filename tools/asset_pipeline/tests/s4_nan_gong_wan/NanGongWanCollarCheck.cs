using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

public static class NanGongWanCollarCheck
{
    const string BeforePath = "Assets/Character/Before.glb";
    const string AfterPath = "Assets/Character/After.glb";
    const int Size = 640;

    [Serializable]
    sealed class View
    {
        public string name;
        public int changedPixels, magentaPixels;
    }

    [Serializable]
    sealed class Report
    {
        public string unity, device, beforeSha256, afterSha256;
        public int beforeBodyTriangles, afterBodyTriangles, afterRenderers;
        public string[] materials, garmentTextures;
        public View[] views;
        public bool passed;
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var at = Array.IndexOf(args, "-s4NanGongWanCollarOutput");
        if (at < 0 || at + 1 >= args.Length || SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal)
            throw new InvalidOperationException("南宫婉立领需要 Metal 和验收目录");
        var output = args[at + 1];
        Directory.CreateDirectory(output);
        var before = Import(BeforePath);
        var after = Import(AfterPath);
        var oldBody = Body(before);
        var newBody = Body(after);
        var afterRenderers = after.GetComponentsInChildren<MeshRenderer>(true);
        var report = new Report
        {
            unity = Application.unityVersion,
            device = SystemInfo.graphicsDeviceType.ToString(),
            beforeSha256 = Digest(BeforePath),
            afterSha256 = Digest(AfterPath),
            beforeBodyTriangles = Triangles(oldBody),
            afterBodyTriangles = Triangles(newBody),
            afterRenderers = afterRenderers.Length,
            materials = afterRenderers.SelectMany(renderer => renderer.sharedMaterials)
                .Select(material => material.name).Distinct().OrderBy(name => name).ToArray(),
            garmentTextures = newBody.sharedMaterial.GetTexturePropertyNames()
                .Where(name => newBody.sharedMaterial.GetTexture(name)).ToArray()
        };
        if (report.beforeBodyTriangles != 34424 || report.afterBodyTriangles != 34424
            || report.afterRenderers != 21 || report.materials.Length != 5 || report.garmentTextures.Length < 3)
            throw new InvalidOperationException("南宫婉原衣身或新增几何、材质导入不完整");
        if (afterRenderers.Count(renderer => renderer.name.StartsWith("StandingCollar_")) != 2
            || afterRenderers.Count(renderer => renderer.name.StartsWith("SilverFiligree_")) != 6)
            throw new InvalidOperationException("南宫婉立领或银饰分件缺失");

        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var camera = new GameObject("南宫婉固定机位").AddComponent<Camera>();
        camera.orthographic = true;
        camera.orthographicSize = .285f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.26f,.26f,.26f);
        camera.nearClipPlane = .01f;
        var light = new GameObject("主光").AddComponent<Light>();
        light.type = LightType.Directional;
        light.intensity = 1.65f;
        light.transform.rotation = Quaternion.Euler(33,155,0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.48f,.48f,.48f);
        var aim = new Vector3(0f,1.42f,.035f);
        var angles = new[] {("front",new Vector3(.07f,.05f,1f)),
            ("oblique",new Vector3(-.54f,.07f,1f)), ("reverse",new Vector3(.59f,.07f,1f))};
        report.views = angles.Select(angle =>
        {
            camera.transform.position = aim + angle.Item2.normalized * 2;
            camera.transform.LookAt(aim);
            before.SetActive(true);
            after.SetActive(false);
            var baseline = Capture(camera,Path.Combine(output,"before-"+angle.Item1+".png"));
            before.SetActive(false);
            after.SetActive(true);
            var candidate = Capture(camera,Path.Combine(output,"after-"+angle.Item1+".png"));
            return new View
            {
                name = angle.Item1,
                changedPixels = baseline.Zip(candidate, (a,b) => Math.Abs(a.r-b.r)+Math.Abs(a.g-b.g)+Math.Abs(a.b-b.b))
                    .Count(delta => delta > 24),
                magentaPixels = candidate.Count(color => color.r > 240 && color.g < 10 && color.b > 240)
            };
        }).ToArray();
        report.passed = report.views.All(view => view.changedPixels > 500 && view.magentaPixels == 0);
        File.WriteAllText(Path.Combine(output,"unity-collar-report.json"),JsonUtility.ToJson(report,true)+"\n");
        if (!report.passed)
            throw new InvalidOperationException("Unity 三个同机位的衣领及银饰画面检查失败");
    }

    static Color32[] Capture(Camera camera, string path)
    {
        var target = new RenderTexture(Size,Size,24,RenderTextureFormat.ARGB32);
        var image = new Texture2D(Size,Size,TextureFormat.RGB24,false);
        var previous = RenderTexture.active;
        var asyncCompilation = ShaderUtil.allowAsyncCompilation;
        try
        {
            ShaderUtil.allowAsyncCompilation = false;
            var request = new RenderPipeline.StandardRequest { destination = target };
            RenderPipeline.SubmitRenderRequest(camera,request);
            RenderPipeline.SubmitRenderRequest(camera,request);
            RenderTexture.active = target;
            image.ReadPixels(new Rect(0,0,Size,Size),0,0);
            var pixels = image.GetPixels32();
            File.WriteAllBytes(path,image.EncodeToPNG());
            return pixels;
        }
        finally
        {
            ShaderUtil.allowAsyncCompilation = asyncCompilation;
            RenderTexture.active = previous;
            target.Release();
            UnityEngine.Object.DestroyImmediate(target);
            UnityEngine.Object.DestroyImmediate(image);
        }
    }

    static GameObject Import(string path)
    {
        var asset = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (!asset)
            throw new InvalidOperationException("Unity 未导入 " + path);
        return (GameObject)PrefabUtility.InstantiatePrefab(asset);
    }

    static MeshRenderer Body(GameObject model) => model.GetComponentsInChildren<MeshRenderer>(true)
        .Single(renderer => renderer.sharedMaterials.Any(material => material
            && material.name.Contains("NanGongWan_BlueWhiteRobe")));

    static int Triangles(MeshRenderer renderer)
    {
        var mesh = renderer.GetComponent<MeshFilter>().sharedMesh;
        return Enumerable.Range(0,mesh.subMeshCount).Sum(submesh => (int)mesh.GetIndexCount(submesh)/3);
    }

    static string Digest(string path)
    {
        using var stream = File.OpenRead(path);
        using var sha = SHA256.Create();
        return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant();
    }
}

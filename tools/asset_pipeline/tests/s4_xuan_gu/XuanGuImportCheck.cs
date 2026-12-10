using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class XuanGuImportCheck
{
    static readonly string[] MapProperties = { "baseColorTexture", "normalTexture", "metallicRoughnessTexture" };

    [Serializable]
    sealed class Level
    {
        public string name, sha256;
        public int skins, bones, humanoidBones, triangles;
        public string[] materials;
        public float heightM, bottomM;
    }

    [Serializable]
    sealed class Report
    {
        public string unity;
        public Level[] levels;
    }

    public static void Check()
    {
        var args = Environment.GetCommandLineArgs();
        var outputIndex = Array.IndexOf(args, "-xuanGuReport");
        Require(outputIndex >= 0 && outputIndex + 1 < args.Length, "缺少玄骨 Unity 回执路径");
        Directory.CreateDirectory("Assets/Avatars");
        AssetDatabase.Refresh();
        var levels = Enumerable.Range(0, 3).Select(index => Read($"LOD{index}")).ToArray();
        var report = new Report { unity = Application.unityVersion, levels = levels };
        File.WriteAllText(args[outputIndex + 1], JsonUtility.ToJson(report, true));
        int appIndex = Array.IndexOf(args, "-xuanGuApp");
        if (appIndex >= 0)
            BuildPreview(args[appIndex + 1], levels[0].sha256);
    }

    static void BuildPreview(string path, string sha256)
    {
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        Require(pipeline, "玄骨预览缺少 URP 设置");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>("Assets/Character/LOD0.glb");
        var actor = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        var camera = new GameObject("Reference camera").AddComponent<Camera>();
        camera.orthographic = true;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.28f, .30f, .32f);
        var light = new GameObject("Neutral key").AddComponent<Light>();
        light.type = LightType.Directional;
        light.intensity = 1.10f;
        light.transform.rotation = Quaternion.Euler(32, 153, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.46f, .46f, .46f);
        var preview = actor.AddComponent<XuanGuPreview>();
        preview.cameraView = camera;
        preview.sourceSha256 = sha256;
        const string scenePath = "Assets/XuanGuPreview.unity";
        EditorSceneManager.SaveScene(scene, scenePath);
        PlayerSettings.productName = "S4XuanGuPreview";
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scenePath }, locationPathName = path, target = BuildTarget.StandaloneOSX
        });
        Require(report.summary.result == UnityEditor.Build.Reporting.BuildResult.Succeeded, "玄骨预览包构建失败");
    }

    static Level Read(string name)
    {
        var path = $"Assets/Character/{name}.glb";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        Require(prefab, $"未导入玄骨 {name}");
        var root = new GameObject($"Xuan Gu {name}");
        var actor = (GameObject)PrefabUtility.InstantiatePrefab(prefab, root.transform);
        try
        {
            var skins = actor.GetComponentsInChildren<SkinnedMeshRenderer>(true);
            var bridge = skins.SingleOrDefault(skin => skin.name == "XuanGu_GorgetBridge");
            var garment = skins.SingleOrDefault(skin => skin.name == "XuanGu_ContinuousRobe");
            int expectedSkins = garment ? 24 : bridge ? 30 : 29;
            Require(skins.Length == expectedSkins && skins.All(skin => skin.sharedMesh), $"{name} 的蒙皮部件数变化");
            var bones = skins.SelectMany(skin => skin.bones).Distinct().ToArray();
            Require(bones.Length == 23 && bones.All(bone => bone), $"{name} 的骨骼数或挂点变化");

            var materials = skins.SelectMany(skin => skin.sharedMaterials).Distinct().ToArray();
            int expectedMaterials = garment ? 5 : bridge ? 4 : 3;
            Require(materials.Length == expectedMaterials, $"{name} 的材质数变化");
            if (garment)
            {
                Require(garment.sharedMaterials.Any(material => material && material.name == "XuanGu_ContinuousRobe"),
                    $"{name} 缺少连续下袍材质");
                int hip = Array.FindIndex(garment.bones, bone => bone.name == "Hips");
                var weights = garment.sharedMesh.boneWeights;
                Require(hip >= 0 && weights.Length == garment.sharedMesh.vertexCount &&
                    weights.All(weight => weight.boneIndex0 == hip && weight.weight0 > .9999f),
                    $"{name} 连续下袍必须完整绑定到腰骨");
            }
            if (bridge)
                Require(bridge.sharedMaterials.Any(material => material && material.name == "XuanGu_GorgetBridge"),
                    $"{name} 缺少玄骨护喉桥片材质");
            foreach (var material in materials)
            {
                Require(material && material.shader && material.shader.name != "Hidden/InternalErrorShader",
                    $"{name} 有缺失的材质或着色器");
                foreach (var property in MapProperties)
                    Require(material.HasProperty(property) && material.GetTexture(property), $"{name} 的 {material.name} 缺少 {property}");
            }

            var avatar = S0HumanoidPose.EnsureAvatar(root.transform, $"Assets/Avatars/{name}.asset");
            Require(avatar && avatar.avatar && avatar.avatar.isValid && avatar.avatar.isHuman, $"{name} 无法构建人形 Avatar");
            int mapped = Enumerable.Range(0, (int)HumanBodyBones.LastBone)
                .Count(index => avatar.GetBoneTransform((HumanBodyBones)index));
            Require(mapped == 21 && avatar.GetBoneTransform(HumanBodyBones.LeftToes)
                && avatar.GetBoneTransform(HumanBodyBones.RightToes), $"{name} 缺少人形映射骨或鞋尖");

            var (bottom, highest) = ReadSkinHeight(skins);
            var triangles = skins.Sum(skin => Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                .Sum(index => (int)skin.sharedMesh.GetIndexCount(index) / 3));
            Require(Mathf.Abs(bottom) < .01f && Mathf.Abs(highest - bottom - 1.8f) < .03f,
                $"{name} 的引擎尺寸或贴地变化，下沿 {bottom:F5} 米，高度 {highest - bottom:F5} 米");
            return new Level
            {
                name = name, sha256 = Digest(path), bones = bones.Length, humanoidBones = mapped,
                skins = skins.Length, triangles = triangles, heightM = highest - bottom, bottomM = bottom,
                materials = materials.Select(material => material.name).OrderBy(value => value).ToArray()
            };
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(root);
        }
    }

    static (float low, float high) ReadSkinHeight(SkinnedMeshRenderer[] skins)
    {
        float low = float.PositiveInfinity;
        float high = float.NegativeInfinity;
        var scratch = new Mesh();
        try
        {
            foreach (var skin in skins)
            {
                skin.BakeMesh(scratch);
                var world = skin.localToWorldMatrix;
                foreach (var vertex in scratch.vertices)
                {
                    float height = world.MultiplyPoint3x4(vertex).y;
                    low = Mathf.Min(low, height);
                    high = Mathf.Max(high, height);
                }
            }
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(scratch);
        }
        return (low, high);
    }

    static string Digest(string path)
    {
        using var contents = File.OpenRead(path);
        using var hash = SHA256.Create();
        return string.Concat(hash.ComputeHash(contents).Select(value => value.ToString("x2")));
    }

    static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}

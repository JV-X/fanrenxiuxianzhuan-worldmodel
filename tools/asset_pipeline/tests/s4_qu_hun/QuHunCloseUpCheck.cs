using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class QuHunCloseUpCheck
{
    const string Source = "Assets/Character/Actor.glb";

    [Serializable]
    sealed class Receipt
    {
        public string sourceSha256, unity;
        public int skins, materials, mappedTextures, humanoidBones;
        public bool eyesBoundToHead, passed;
    }

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var folder = args[Array.IndexOf(args, "-quHunPreview") + 1];
        var variant = args[Array.IndexOf(args, "-s4GameCharacter") + 1];
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(Source);
        var root = new GameObject("QuHun close-up");
        PrefabUtility.InstantiatePrefab(prefab, root.transform);
        var skins = root.GetComponentsInChildren<SkinnedMeshRenderer>();
        var materials = skins.SelectMany(skin => skin.sharedMaterials).Distinct().ToArray();
        var animator = S0HumanoidPose.EnsureAvatar(root.transform, "Assets/Game/CloseUpAvatar.asset");
        var receipt = new Receipt
        {
            unity = Application.unityVersion,
            sourceSha256 = YuanYinGameCheck.Digest(Source),
            skins = skins.Length,
            materials = materials.Length,
            humanoidBones = Enumerable.Range(0, (int)HumanBodyBones.LastBone).Count(slot => animator.GetBoneTransform((HumanBodyBones)slot)),
            mappedTextures = materials.Sum(material => new[] { "baseColorTexture", "normalTexture", "metallicRoughnessTexture" }
                .Count(name => material.HasProperty(name) && material.GetTexture(name)))
        };
        var eyeSkin = skins.SingleOrDefault(skin => skin.name == "QuHun_Eyes");
        var head = animator.GetBoneTransform(HumanBodyBones.Head);
        if (eyeSkin)
            receipt.eyesBoundToHead = eyeSkin.sharedMesh.boneWeights.All(weight =>
                weight.weight0 >= .999f && eyeSkin.bones[weight.boneIndex0] == head);
        var expectsEyes = variant == "qu-hun-closeup-v6";
        receipt.passed = receipt.skins == (expectsEyes ? 14 : 13) && receipt.materials == 1 &&
            receipt.eyesBoundToHead == expectsEyes &&
            receipt.mappedTextures == 3 && receipt.humanoidBones == 21;
        Directory.CreateDirectory(folder);
        File.WriteAllText(Path.Combine(folder, "unity-closeup-import.json"), JsonUtility.ToJson(receipt, true));
        if (!receipt.passed) throw new InvalidOperationException("曲魂近景包的分件、三张PBR图或人形映射不完整。");

        var camera = new GameObject("QuHun reference camera").AddComponent<Camera>();
        camera.orthographic = true;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.22f, .26f, .31f);
        var light = new GameObject("Neutral key").AddComponent<Light>();
        light.type = LightType.Directional;
        light.intensity = .95f;
        light.transform.rotation = Quaternion.Euler(34, 153, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.25f, .27f, .30f);
        var preview = root.AddComponent<QuHunCloseUpPreview>();
        preview.cameraView = camera;
        preview.sourceSha256 = receipt.sourceSha256;
        const string path = "Assets/Game/QuHunCloseUp.unity";
        EditorSceneManager.SaveScene(EditorSceneManager.GetActiveScene(), path);
        PlayerSettings.productName = "S4QuHunCloseUp";
        var result = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { path }, locationPathName = Path.Combine(folder, "S4QuHunCloseUp.app"),
            target = BuildTarget.StandaloneOSX
        });
        if (result.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("曲魂近景 Metal 包构建失败。");
    }
}

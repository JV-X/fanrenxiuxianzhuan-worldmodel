using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class CrowPerchBuild
{
    const string Folder = "Assets/CrowPerch";

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var appIndex = Array.IndexOf(args, "-crowPerchApp");
        if (appIndex < 0 || appIndex + 1 >= args.Length)
            throw new InvalidOperationException("缺少山鸦栖落独立程序路径");
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline)
            throw new InvalidOperationException("缺少与原妖兽验收场相同的渲染配置");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var trial = new GameObject("Crow perch review").AddComponent<CrowPerchTrial>();
        trial.contract = AssetDatabase.LoadAssetAtPath<TextAsset>(Folder + "/inputs.json");
        trial.crows = Enumerable.Range(0, 3).Select(CreateCrow).ToArray();
        trial.surfaces = new[] { CreateSurface("branch"), CreateSurface("slope") };

        var camera = new GameObject("Perch camera").AddComponent<Camera>();
        camera.backgroundColor = new Color(.35f, .43f, .51f);
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.orthographic = true;
        camera.nearClipPlane = .02f;
        camera.farClipPlane = 40;
        trial.cameraView = camera;
        var daylight = new GameObject("Daylight").AddComponent<Light>();
        daylight.type = LightType.Directional;
        daylight.color = new Color(1f, .95f, .86f);
        daylight.intensity = 1.55f;
        daylight.shadows = LightShadows.Soft;
        daylight.transform.rotation = Quaternion.Euler(56, -22, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.48f, .52f, .58f);

        string scenePath = Folder + "/CrowPerch.unity";
        if (!EditorSceneManager.SaveScene(scene, scenePath))
            throw new InvalidOperationException("未能保存独立栖落验收场");
        PlayerSettings.productName = "CrowPerch";
        PlayerSettings.defaultScreenWidth = 1280;
        PlayerSettings.defaultScreenHeight = 720;
        PlayerSettings.runInBackground = true;
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scenePath },
            target = BuildTarget.StandaloneOSX,
            locationPathName = args[appIndex + 1],
            options = BuildOptions.Development
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("山鸦栖落独立程序构建失败");
    }

    static CrowPerchTrial.Crow CreateCrow(int lod)
    {
        var path = $"{Folder}/LOD{lod}.glb";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (!prefab)
            throw new InvalidOperationException($"无法导入 LOD{lod} 山鸦");
        var model = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        var skinned = model.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
        skinned.updateWhenOffscreen = true;
        if (skinned.bones.Length != 15 || skinned.sharedMesh.GetBlendShapeIndex("PerchCurl") < 0)
            throw new InvalidOperationException($"LOD{lod} 的骨骼或脚爪变形通道导入异常");
        var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().ToArray();
        var expected = new[] { "mountain-crow-01", "mountain-crow-02", "mountain-crow-03-perch", "mountain-crow-04-slope" };
        if (clips.Length != expected.Length || expected.Any(name => clips.Count(clip => clip.name == name) != 1))
            throw new InvalidOperationException($"LOD{lod} 的两段原动作或新增动作缺失");
        var sorted = expected.Select(name => clips.Single(clip => clip.name == name)).ToArray();
        for (int index = 2; index < sorted.Length; index++)
            sorted[index] = OneShot(sorted[index], lod, index);
        model.SetActive(false);
        return new CrowPerchTrial.Crow { model = model, mesh = skinned, clips = sorted };
    }

    static AnimationClip OneShot(AnimationClip source, int lod, int index)
    {
        var asset = UnityEngine.Object.Instantiate(source);
        asset.name = source.name;
        asset.wrapMode = WrapMode.ClampForever;
        var settings = AnimationUtility.GetAnimationClipSettings(asset);
        settings.loopTime = false;
        AnimationUtility.SetAnimationClipSettings(asset, settings);
        var path = $"{Folder}/LOD{lod}-one-shot-{index}.anim";
        var previous = AssetDatabase.LoadAssetAtPath<AnimationClip>(path);
        if (!previous)
        {
            AssetDatabase.CreateAsset(asset, path);
            return asset;
        }
        EditorUtility.CopySerialized(asset, previous);
        EditorUtility.SetDirty(previous);
        UnityEngine.Object.DestroyImmediate(asset);
        return previous;
    }

    static MeshCollider CreateSurface(string name)
    {
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>($"{Folder}/{name}.glb");
        if (!prefab)
            throw new InvalidOperationException($"无法导入 {name} 表面");
        var surface = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        var filter = surface.GetComponentsInChildren<MeshFilter>().Single();
        var collider = filter.gameObject.AddComponent<MeshCollider>();
        collider.sharedMesh = filter.sharedMesh;
        surface.SetActive(false);
        return collider;
    }
}

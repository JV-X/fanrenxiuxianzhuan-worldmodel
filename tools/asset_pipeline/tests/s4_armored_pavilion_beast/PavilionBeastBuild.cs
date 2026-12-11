using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class PavilionBeastBuild
{
    const string Folder = "Assets/PavilionBeast";
    static readonly string[] MotionIds = { "run", "turn", "hit" };

    public static void Build()
    {
        var path = PavilionBeastTrial.Argument("-beastApp");
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline)
            throw new InvalidOperationException("缺少妖兽试件的渲染配置。");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var trial = new GameObject("Pavilion beast trial").AddComponent<PavilionBeastTrial>();
        trial.inputs = AssetDatabase.LoadAssetAtPath<TextAsset>(Folder + "/inputs.json");
        trial.actors = Enumerable.Range(0, 3).Select(CreateActor).ToArray();

        var floor = GameObject.CreatePrimitive(PrimitiveType.Cube);
        floor.name = "Level ground";
        floor.transform.position = new Vector3(0, -.25f, 0);
        floor.transform.localScale = new Vector3(40, .50f, 40);
        floor.layer = S4BeastTrial.FloorLayer;
        var ground = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        ground.color = new Color(.21f, .237f, .249f);
        AssetDatabase.CreateAsset(ground, AssetDatabase.GenerateUniqueAssetPath(Folder + "/Ground.mat"));
        floor.GetComponent<Renderer>().sharedMaterial = ground;
        var camera = new GameObject("Beast Camera").AddComponent<Camera>();
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.22f, .278f, .318f);
        camera.orthographic = true;
        camera.orthographicSize = 3.7f;
        camera.nearClipPlane = .1f;
        camera.farClipPlane = 70f;
        camera.enabled = false;
        trial.cameraView = camera;
        Light("Warm key", new Color(1f,.955f,.864f), 1.8f, new Vector3(40, -35, 0), true);
        Light("Cool fill", new Color(.76f,.89f,1f), .62f, new Vector3(44, 140, 0), false);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.53f, .54f, .55f);
        PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.StandaloneOSX, false);
        PlayerSettings.SetGraphicsAPIs(BuildTarget.StandaloneOSX, new[] { GraphicsDeviceType.Metal });
        PlayerSettings.productName = "PavilionBeast";
        PlayerSettings.runInBackground = true;
        PlayerSettings.defaultScreenWidth = 1280;
        PlayerSettings.defaultScreenHeight = 720;
        var scenePath = Folder + "/PavilionBeast.unity";
        if (!EditorSceneManager.SaveScene(scene, scenePath))
            throw new InvalidOperationException("未能保存驮亭角兽验收场。");
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scenePath },
            target = BuildTarget.StandaloneOSX,
            locationPathName = path,
            options = BuildOptions.Development,
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("驮亭角兽独立程序构建失败。");
    }

    static void Light(string name, Color color, float intensity, Vector3 euler, bool shadows)
    {
        var light = new GameObject(name).AddComponent<Light>();
        light.type = LightType.Directional;
        light.color = color;
        light.intensity = intensity;
        light.shadows = shadows ? LightShadows.Soft : LightShadows.None;
        light.transform.rotation = Quaternion.Euler(euler);
    }

    static S4BeastActor CreateActor(int level)
    {
        var label = $"LOD{level}";
        var source = $"{Folder}/{label}.glb";
        var imported = AssetDatabase.LoadAssetAtPath<GameObject>(source);
        if (!imported)
            throw new InvalidOperationException($"{label} 无法导入。");
        var actor = new GameObject(label).AddComponent<S4BeastActor>();
        actor.id = label;
        actor.displayName = "驮亭角兽";
        actor.model = (GameObject)PrefabUtility.InstantiatePrefab(imported, actor.transform);
        if (actor.model.GetComponentsInChildren<SkinnedMeshRenderer>().Length != 1)
            throw new InvalidOperationException($"{label} 未导入唯一兽体蒙皮。");
        actor.animator = actor.model.GetComponentInChildren<Animator>() ?? actor.model.AddComponent<Animator>();
        actor.animator.runtimeAnimatorController = null;
        actor.animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        actor.animator.applyRootMotion = false;
        actor.clips = MotionIds.Select(name => AssetDatabase.LoadAllAssetsAtPath(source)
                                        .OfType<AnimationClip>().Single(clip => clip.name == name)).ToArray();
        actor.motionIds = MotionIds;
        actor.motionLabels = new[] { "跑动", "转身", "受击" };
        actor.AutomaticMotionPlayback = false;
        actor.feet = Array.Empty<S4BeastActor.Foot>();
        actor.gameObject.SetActive(false);
        return actor;
    }
}

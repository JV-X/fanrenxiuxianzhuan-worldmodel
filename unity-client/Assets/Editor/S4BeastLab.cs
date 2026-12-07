using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class S4BeastLab
{
    const string Root = "Assets/S4BeastsGenerated";
    const string ScenePath = Root + "/BeastLab.unity";

    [Serializable]
    sealed class Manifest { public Entry[] beasts; }

    [Serializable]
    sealed class Entry
    {
        public string id;
        public string title;
        public string sha256;
        public int expectedBones;
        public string[] moves;
        public string[] moveNames;
        public S4BeastActor.Foot[] feet;
        public S4BeastAura.Anchor[] aura;
    }

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4BeastPlayer");
        if (index < 0 || index + 1 >= args.Length)
            throw new InvalidOperationException("缺少非人形验收程序路径。");

        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var floor = GameObject.CreatePrimitive(PrimitiveType.Cube);
        floor.name = "Test ground";
        floor.layer = S4BeastTrial.FloorLayer;
        floor.transform.localScale = new Vector3(24, 1, 24);

        var camera = new GameObject("Beast camera").AddComponent<Camera>();
        camera.transform.position = new Vector3(4f, 3f, 8f);
        camera.transform.LookAt(Vector3.up);
        camera.backgroundColor = new Color(.37f, .44f, .52f);
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.nearClipPlane = .05f;
        camera.farClipPlane = 130f;

        var light = new GameObject("Sunlight").AddComponent<Light>();
        light.type = LightType.Directional;
        light.color = new Color(1f, .94f, .83f);
        light.intensity = 1.55f;
        light.shadows = LightShadows.Hard;
        light.transform.rotation = Quaternion.Euler(57, -29, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.45f, .50f, .54f);
        var floorMaterial = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        floorMaterial.SetColor("_BaseColor", new Color(.26f, .30f, .34f));
        AssetDatabase.CreateAsset(floorMaterial, Root + "/Ground.mat");
        floor.GetComponent<Renderer>().sharedMaterial = floorMaterial;

        var trial = new GameObject("Beast trial").AddComponent<S4BeastTrial>();
        trial.cameraView = camera;
        trial.floor = floor.GetComponent<BoxCollider>();
        trial.inputsSha = AssetDatabase.LoadAssetAtPath<TextAsset>(Root + "/Imports/inputs-sha.txt");
        var input = JsonUtility.FromJson<Manifest>(File.ReadAllText(Root + "/Imports/inputs.json"));
        if (input.beasts.Any(entry => entry.aura is { Length: > 0 }))
        {
            var shader = Shader.Find("S4/Beast Aura");
            if (!shader)
                throw new InvalidOperationException("赤蛛雾焰着色器缺失。");
            var material = new Material(shader);
            AssetDatabase.CreateAsset(material, Root + "/Aura.mat");
            trial.auraMaterial = material;
        }
        trial.beasts = input.beasts.Select(CreateActor).ToArray();
        if (!EditorSceneManager.SaveScene(scene, ScenePath))
            throw new InvalidOperationException("无法保存非人形验收场景。");

        PlayerSettings.productName = "S4Beasts";
        PlayerSettings.defaultScreenWidth = 1280;
        PlayerSettings.defaultScreenHeight = 720;
        PlayerSettings.runInBackground = true;
        if (BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { ScenePath },
            target = BuildTarget.StandaloneOSX,
            locationPathName = args[index + 1],
            options = BuildOptions.Development
        }).summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("非人形独立程序构建失败。");
    }

    static S4BeastActor CreateActor(Entry entry)
    {
        var modelPath = $"{Root}/Imports/{entry.id}.glb";
        var model = AssetDatabase.LoadAssetAtPath<GameObject>(modelPath);
        if (!model)
            throw new InvalidOperationException($"找不到蒙皮试件 {entry.id}。");
        var actor = new GameObject(entry.id).AddComponent<S4BeastActor>();
        actor.model = (GameObject)PrefabUtility.InstantiatePrefab(model, actor.transform);
        actor.id = entry.id;
        actor.displayName = entry.title;
        actor.modelSha256 = entry.sha256;
        actor.expectedBones = entry.expectedBones;
        actor.motionIds = entry.moves;
        actor.motionLabels = entry.moveNames;
        actor.feet = entry.feet;
        actor.aura = entry.aura;
        if (entry.id == "mo-jiao")
            actor.dragonContract = AssetDatabase.LoadAssetAtPath<TextAsset>(Root + "/Imports/mo-jiao.motion.json");
        else
        {
            var clips = AssetDatabase.LoadAllAssetsAtPath(modelPath).OfType<AnimationClip>().ToLookup(clip => clip.name);
            actor.clips = entry.moves.Select(name => clips[name].Single()).ToArray();
            actor.animator = actor.model.GetComponentInChildren<Animator>() ?? actor.model.AddComponent<Animator>();
            actor.animator.runtimeAnimatorController = null;
            actor.animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        }
        actor.gameObject.SetActive(false);
        return actor;
    }
}

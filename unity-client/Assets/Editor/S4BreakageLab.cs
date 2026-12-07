using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class S4BreakageLab
{
    const string Root = "Assets/S4Generated";
    const string ScenePath = Root + "/BreakageLab.unity";
    public static void Build()
    {
        var arguments = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(arguments, "-s4Player");
        if (index < 0 || index + 1 >= arguments.Length)
            throw new InvalidOperationException("缺少 -s4Player 输出路径。");
        var path = arguments[index + 1];
        var scene = MakeScene();
        if (!EditorSceneManager.SaveScene(scene, ScenePath))
            throw new InvalidOperationException("无法保存 S4 验收场。");
        PlayerSettings.productName = "S4BreakageLab";
        PlayerSettings.runInBackground = true;
        PlayerSettings.defaultScreenWidth = 1088;
        PlayerSettings.defaultScreenHeight = 650;
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { ScenePath },
            locationPathName = path,
            target = BuildTarget.StandaloneOSX,
            options = BuildOptions.Development
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"S4 验收程序构建失败 {build.summary.result}。");
    }

    static UnityEngine.SceneManagement.Scene MakeScene()
    {
        Directory.CreateDirectory(Root + "/Generated");
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline)
            throw new InvalidOperationException("S4 验收场缺少 URP 渲染资源。");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;

        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var kinds = new[] { "rock", "pine", "shed", "pillar" }
            .Where(kind => Directory.Exists(Root + "/Imports/" + kind)).ToArray();
        if (kinds.Length == 0)
            throw new InvalidOperationException("S4 验收场没有导入四态样件。");
        var assembly = new S4BreakageAssembly();
        var groundMaterial = S4BreakageAssembly.CreateMaterial("Ground", "Universal Render Pipeline/Lit", new Color(.23f, .21f, .18f));
        var diagnostic = S4BreakageAssembly.CreateMaterial("LodDiagnostic", "Universal Render Pipeline/Unlit", Color.white);

        var ground = GameObject.CreatePrimitive(PrimitiveType.Cube);
        ground.name = "Ground";
        ground.transform.position = new Vector3(3, -.2f, 6f);
        ground.transform.localScale = new Vector3(150f, .4f, 120f);
        ground.GetComponent<Renderer>().sharedMaterial = groundMaterial;

        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.50f, .54f, .60f);
        AddLight("Sun", new Vector3(42, -34, 0), new Color(1f, .92f, .73f), 1.55f, true);
        AddLight("Sky fill", new Vector3(32, 145, 0), new Color(.69f, .81f, 1f), .64f, false);

        var cam = new GameObject("MainCamera").AddComponent<Camera>();
        cam.gameObject.tag = "MainCamera";
        cam.clearFlags = CameraClearFlags.SolidColor;
        cam.backgroundColor = new Color(.14f, .19f, .23f);
        cam.orthographic = true;
        cam.nearClipPlane = .06f;
        cam.farClipPlane = 120f;
        cam.transform.position = new Vector3(3, 6, -11);
        cam.transform.rotation = Quaternion.Euler(23, -5, 0);
        var lab = new GameObject("S4 四态验收").AddComponent<S4BreakageProbe>();
        lab.cameraRig = cam;
        lab.diagnosticMaterial = diagnostic;
        lab.floor = ground.GetComponent<Collider>();
        lab.inputManifestSignature = AssetDatabase.LoadAssetAtPath<TextAsset>(Root + "/InputManifest.sha256.txt");
        if (!lab.inputManifestSignature)
            throw new InvalidOperationException("S4 验收场没有输入指纹。");
        lab.tests = kinds.Select((kind, index) => assembly.CreateLane(kind, new Vector3(0, 0, index * 17f),
            new Vector3(-4, 0, index * 17f + 6), lab.floor)).ToArray();
        return scene;
    }

    static void AddLight(string name, Vector3 rotation, Color color, float intensity, bool shadows)
    {
        var light = new GameObject(name).AddComponent<Light>();
        light.type = LightType.Directional;
        light.transform.rotation = Quaternion.Euler(rotation);
        light.color = color;
        light.intensity = intensity;
        light.shadows = shadows ? LightShadows.Soft : LightShadows.None;
    }

}

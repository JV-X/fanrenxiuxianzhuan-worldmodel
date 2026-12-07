using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

public static class S4OuterSeaTransportBuild
{
    const string Root = "Assets/OuterSeaTransportGenerated";
    const int SolidLayer = 8;

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        int output = Array.IndexOf(args, "-s4TransportPlayer");
        if (output < 0 || output + 1 >= args.Length)
            throw new ArgumentException("缺少外海传送厅 Player 路径。");
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        Directory.CreateDirectory(Root + "/Generated");
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;

        var site = new GameObject("Outer sea transport site");
        var route = CreateSite(site.transform, false);
        route.inputsFingerprint = AssetDatabase.LoadAssetAtPath<TextAsset>(Root + "/Imports/fingerprint.txt");
        CreateActor(route);

        var camera = new GameObject("Main Camera").AddComponent<Camera>();
        camera.gameObject.tag = "MainCamera";
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.nearClipPlane = .05f;
        camera.farClipPlane = 160f;
        camera.fieldOfView = 61f;
        camera.allowHDR = true;
        route.view = camera;
        camera.GetUniversalAdditionalCameraData().renderPostProcessing = true;
        var profile = ScriptableObject.CreateInstance<VolumeProfile>();
        profile.Add<Bloom>(true).intensity.Override(.38f);
        profile.TryGet<Bloom>(out var bloom);
        bloom.threshold.Override(1.03f);
        bloom.scatter.Override(.64f);
        AssetDatabase.CreateAsset(profile, Root + "/Generated/TransportBloom.asset");
        AssetDatabase.AddObjectToAsset(bloom, profile);
        AssetDatabase.SaveAssets();
        var volume = new GameObject("Transport bloom").AddComponent<Volume>();
        volume.isGlobal = true;
        volume.sharedProfile = profile;

        Lamp("Night key", LightType.Directional, Vector3.zero, new Color(.37f, .58f, .85f), .89f)
            .transform.rotation = Quaternion.Euler(34f, -39f, 0f);
        var checkType = Type.GetType("S4OuterSeaTransportPlayCheck, Assembly-CSharp");
        if (checkType != null)
            route.gameObject.AddComponent(checkType);
        var scenePath = Root + "/OuterSeaTransport.unity";
        if (!EditorSceneManager.SaveScene(scene, scenePath))
            throw new InvalidOperationException("传送厅场景保存失败。");
        PlayerSettings.productName = "S4OuterSeaTransport";
        PlayerSettings.runInBackground = true;
        PlayerSettings.fullScreenMode = FullScreenMode.Windowed;
        PlayerSettings.defaultScreenWidth = 1280;
        PlayerSettings.defaultScreenHeight = 720;
        if (BuildPipeline.BuildPlayer(new BuildPlayerOptions
            {
                scenes = new[] { scenePath },
                locationPathName = args[output + 1],
                target = BuildTarget.StandaloneOSX,
                options = BuildOptions.None,
            }).summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("外海传送厅 Player 构建失败。");
    }

    public static S4OuterSeaTransportRoute CreateSite(Transform parent, bool sharedWorld)
    {
        Directory.CreateDirectory(Root + "/Generated");
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var building = (GameObject)PrefabUtility.InstantiatePrefab(Load("outer-sea-transport-hall-ep121"), parent);
        var model = building.transform;
        if (sharedWorld)
        {
            // 独立试玩的封口在合体场改为道路入口。
            var end = Anchor(model, "Solid_EntryEnd");
            end.gameObject.SetActive(false);
        }
        foreach (var source in building.GetComponentsInChildren<MeshFilter>())
        {
            if (!source.name.StartsWith("Solid_", StringComparison.Ordinal))
                continue;
            source.gameObject.layer = SolidLayer;
            source.gameObject.AddComponent<MeshCollider>().sharedMesh = source.sharedMesh;
        }
        var placement = Anchor(model, "DaisPlacement");
        var route = parent.gameObject.AddComponent<S4OuterSeaTransportRoute>();
        route.sharedWorld = sharedWorld;
        route.hallStart = Anchor(model, "HallStart");
        route.arrivalLanding = Anchor(model, "ArrivalLanding");
        route.arrivalExit = Anchor(model, "ArrivalExit");
        route.daisEffects = CreateDais(placement);
        route.lightColumn = CreateLightColumn(placement);
        route.solidLayers = 1 << SolidLayer;

        Light LocalLamp(string name, Vector3 at, Color color, float power, float range)
        {
            var lamp = Lamp(name, LightType.Point, parent.TransformPoint(at), color, power, range);
            lamp.transform.SetParent(parent, true);
            return lamp;
        }
        route.daisLight = LocalLamp("Blue light above main dais", new Vector3(0f, 5.6f, 0f),
            new Color(.42f, .74f, 1f), 3.6f, 13.0f);
        LocalLamp("Cold floor bounce", new Vector3(0f, 1.8f, -5.5f),
            new Color(.21f, .54f, .88f), 3.8f, 10.8f);
        LocalLamp("Silver light from vault", new Vector3(-5f, 6.3f, 5.0f),
            new Color(.47f, .69f, .92f), 7.0f, 13.0f);
        LocalLamp("Far wall cool light", new Vector3(6.1f, 4.9f, 7.4f),
            new Color(.22f, .55f, 1f), 6.1f, 12.0f);
        LocalLamp("Entry guide", new Vector3(0f, 3.85f, -10.80f),
            new Color(.26f, .58f, .91f), 4.2f, 8.1f);
        LocalLamp("Landing window", parent.InverseTransformPoint(route.arrivalLanding.position) + new Vector3(2.9f, 4.4f, 4f),
            new Color(.39f, .67f, 1f), 7.2f, 13.5f);
        return route;
    }

    static S4OuterSeaTransport[] CreateDais(Transform placement)
    {
        var group = new GameObject("Main transport dais");
        group.transform.SetParent(placement, false);
        var lodGroup = group.AddComponent<LODGroup>();
        var levels = new LOD[3];
        var effects = new S4OuterSeaTransport[3];
        float[] thresholds = { .31f, .145f, .015f };
        for (var level = 0; level < levels.Length; level++)
        {
            var model = (GameObject)PrefabUtility.InstantiatePrefab(Load($"DaisLOD{level}"), group.transform);
            effects[level] = model.AddComponent<S4OuterSeaTransport>();
            levels[level] = new LOD(thresholds[level], model.GetComponentsInChildren<Renderer>(true));
        }
        lodGroup.SetLODs(levels);
        lodGroup.RecalculateBounds();
        var support = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
        support.name = "Solid_MainDais";
        support.layer = SolidLayer;
        support.transform.SetParent(group.transform, false);
        support.transform.localPosition = Vector3.up * .24f;
        support.transform.localScale = new Vector3(4.38f, .24f, 4.38f);
        UnityEngine.Object.DestroyImmediate(support.GetComponent<MeshRenderer>());
        UnityEngine.Object.DestroyImmediate(support.GetComponent<Collider>());
        var solid = support.AddComponent<MeshCollider>();
        solid.sharedMesh = support.GetComponent<MeshFilter>().sharedMesh;
        return effects;
    }

    static Renderer CreateLightColumn(Transform placement)
    {
        var node = new GameObject("Blue-white transport column");
        node.transform.SetParent(placement, false);
        var vertices = new Vector3[12];
        var uv = new Vector2[12];
        var triangles = new int[18];
        for (int blade = 0; blade < 3; blade++)
        {
            var axis = Quaternion.Euler(0f, 60f * blade, 0f) * Vector3.right * .83f;
            int index = blade * 4;
            vertices[index] = Vector3.up * .48f - axis;
            vertices[index + 1] = Vector3.up * .48f + axis;
            vertices[index + 2] = Vector3.up * 7.19f - axis;
            vertices[index + 3] = Vector3.up * 7.19f + axis;
            uv[index] = Vector2.zero;
            uv[index + 1] = Vector2.right;
            uv[index + 2] = Vector2.up;
            uv[index + 3] = Vector2.one;
            int start = blade * 6;
            triangles[start] = index;
            triangles[start + 1] = index + 2;
            triangles[start + 2] = index + 1;
            triangles[start + 3] = index + 2;
            triangles[start + 4] = index + 3;
            triangles[start + 5] = index + 1;
        }
        var mesh = new Mesh { name = "Three crossed column surfaces", vertices = vertices, uv = uv, triangles = triangles };
        mesh.RecalculateBounds();
        AssetDatabase.CreateAsset(mesh, Root + "/Generated/TransportColumn.asset");
        node.AddComponent<MeshFilter>().sharedMesh = mesh;
        var renderer = node.AddComponent<MeshRenderer>();
        var material = new Material(Shader.Find("WorldModel/S4OuterSeaTransportGlow"));
        AssetDatabase.CreateAsset(material, Root + "/Generated/TransportColumn.mat");
        renderer.sharedMaterial = material;
        renderer.shadowCastingMode = ShadowCastingMode.Off;
        renderer.receiveShadows = false;
        return renderer;
    }

    static void CreateActor(S4OuterSeaTransportRoute route)
    {
        var actor = new GameObject("Route walker");
        var controller = actor.AddComponent<CharacterController>();
        controller.center = Vector3.up * .91f;
        controller.radius = .32f;
        controller.height = 1.82f;
        controller.stepOffset = .31f;
        controller.skinWidth = .037f;
        controller.minMoveDistance = 0f;
        controller.slopeLimit = 48f;
        var display = new GameObject("Walker's outline").transform;
        display.SetParent(actor.transform, false);
        var cloth = MaterialAsset("Blue-gray travel cloth", new Color(.18f, .27f, .37f));
        var leather = MaterialAsset("Dark cuffs and hair", new Color(.063f, .076f, .100f));
        var face = MaterialAsset("Skin", new Color(.56f, .42f, .34f));
        Primitive(PrimitiveType.Capsule, display, "Robe", new Vector3(0f, .81f, 0f), new Vector3(.52f, .65f, .35f), cloth);
        Primitive(PrimitiveType.Sphere, display, "Head", new Vector3(0f, 1.57f, .015f), new Vector3(.29f, .36f, .28f), face);
        Primitive(PrimitiveType.Sphere, display, "Hair", new Vector3(0f, 1.64f, -.045f), new Vector3(.31f, .31f, .27f), leather);
        for (var side = -1; side <= 1; side += 2)
        {
            Primitive(PrimitiveType.Capsule, display, "Sleeve", new Vector3(.27f * side, .97f, 0f), new Vector3(.16f, .35f, .18f), cloth);
            Primitive(PrimitiveType.Capsule, display, "Boot", new Vector3(.115f * side, .17f, .014f), new Vector3(.16f, .17f, .22f), leather);
        }
        route.actor = controller;
        route.actorDisplay = display;
    }

    static void Primitive(PrimitiveType type, Transform parent, string name, Vector3 center, Vector3 size, Material surface)
    {
        var obj = GameObject.CreatePrimitive(type);
        obj.name = name;
        obj.transform.SetParent(parent, false);
        obj.transform.localPosition = center;
        obj.transform.localScale = size;
        obj.GetComponent<Renderer>().sharedMaterial = surface;
        UnityEngine.Object.DestroyImmediate(obj.GetComponent<Collider>());
    }

    static Material MaterialAsset(string name, Color color)
    {
        string path = $"{Root}/Generated/{name}.mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (!material)
        {
            material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
            AssetDatabase.CreateAsset(material, path);
        }
        material.SetColor("_BaseColor", color);
        material.SetFloat("_Smoothness", .23f);
        EditorUtility.SetDirty(material);
        return material;
    }

    static Light Lamp(string name, LightType type, Vector3 at, Color color, float power, float range = 10f)
    {
        var light = new GameObject(name).AddComponent<Light>();
        light.transform.position = at;
        light.type = type;
        light.color = color;
        light.intensity = power;
        light.range = range;
        return light;
    }

    static Transform Anchor(Transform source, string name) => source.GetComponentsInChildren<Transform>(true)
        .Single(item => item.name == name);

    static GameObject Load(string name) => AssetDatabase.LoadAssetAtPath<GameObject>($"{Root}/Imports/{name}.glb")
        ?? throw new InvalidOperationException($"传送厅缺少导入模型 {name}");
}

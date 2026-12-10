using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static partial class S4LandmarkLab
{
    const string Root = "Assets/S4LandmarksGenerated";
    const string ScenePath = Root + "/LandmarkLab.unity";
    const int SolidLayer = 8;

    [Serializable]
    sealed class Inputs
    {
        public bool baseline;
        public bool combined;
        public bool breakage;
        public bool xutianPalace;
        public bool luoyunBreakthrough;
        public bool huanglongDefense;
        public bool yanFortress;
        public int landmarkCount;
        public Entry[] biomes;
        public CryingSoulInput[] cryingSoul;
        public bool cryingSoulHammer;
        public HanLiDisplayInput hanLiDisplay;
        public TransitionInput tiannanTransition;
        public TransitionInput forbiddenTransition;
        public TransitionInput starSeaTransition;
        public TransitionInput cityGateTransition;
        public ModelInput[] spiritPouch;
        public GoldSwarmInput goldSwarm;
        public TianlanInput tianlanAvatar;
        public ModelInput nascentSoul;
        public ModelInput crowdSample;
        public CoreCharacterInput[] coreCharacters;
        public S4LandmarkHanLiDisplay.MotionSource[] coreMotions;
        public SwordFlightInput hanLiSwordFlight;
        public HuanglingInput huanglingDing;
    }

    [Serializable]
    sealed class TransitionInput
    {
        public string sha256;
        public int renderers;
        public Vector3[] route, routeToSacred;
        public string precedingSha256, scope;
        public S4LandmarkCombined.CityGateView[] views;
    }

    [Serializable]
    sealed class ModelInput
    {
        public string model, sha256;
        public int triangles;
    }

    [Serializable]
    sealed class SwordFlightInput
    {
        public string sword, stance;
    }

    [Serializable]
    sealed class HuanglingInput
    {
        public string model, sha256;
        public int triangles;
        public Vector3 origin, approach, shotEye, shotTarget;
        public float scale, yaw, radius, verticalTolerance, shotFov;
    }

    [Serializable]
    sealed class CryingSoulInput
    {
        public int lod, triangles, bones;
        public string model, sha256;
    }

    [Serializable]
    sealed class HanLiDisplayInput
    {
        public string sha256;
        public int triangles, bones;
        public float hammerYaw;
        public S4LandmarkHanLiDisplay.MotionSource[] motions;
    }

    [Serializable]
    sealed class Entry
    {
        public string id;
        public string title;
        public string scope;
        public string kind;
        public string reference_features;
        public string procedural_scope;
        public Vector3 anchorUnity;
        public Vector3[] routeUnity;
        public Vector3[] flightUnity;
    }

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4LandmarkPlayer");
        if (index < 0 || index + 1 >= args.Length)
            throw new InvalidOperationException("缺少 macOS Player 输出路径。");
        var folder = args[index + 1];
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        Directory.CreateDirectory(Root + "/Generated");
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var inputsPath = Root + "/Imports/manifest.json";
        var inputs = JsonUtility.FromJson<Inputs>(File.ReadAllText(inputsPath));
        var camera = new GameObject("Main Camera").AddComponent<Camera>();
        camera.gameObject.tag = "MainCamera";
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.36f, .54f, .69f);
        camera.nearClipPlane = .06f;
        camera.farClipPlane = 700f;
        camera.fieldOfView = 57f;
        var avoid = camera.gameObject.AddComponent<S4LandmarkCamera>();
        avoid.blockingLayers = 1 << SolidLayer;
        var light = new GameObject("Main sunlight").AddComponent<Light>();
        light.type = LightType.Directional;
        light.color = new Color(1, .90f, .75f);
        light.intensity = 1.32f;
        light.transform.rotation = Quaternion.Euler(44f, -37f, 0);
        light.shadows = LightShadows.Hard;
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.48f, .49f, .53f);
        var rig = inputs.hanLiDisplay is not { bones: > 0 } ? CreateActor("Character", new Color(.78f, .38f, .11f))
            : new GameObject("Han Li character controller");
        rig.layer = 2;
        var collision = rig.AddComponent<CharacterController>();
        collision.center = Vector3.up * .92f;
        collision.radius = .34f;
        collision.height = 1.84f;
        collision.stepOffset = .34f;
        collision.slopeLimit = 50f;
        collision.skinWidth = .045f;
        collision.minMoveDistance = 0f;
        var inputFingerprint = AssetDatabase.LoadAssetAtPath<TextAsset>(Root + "/Imports/manifest-sha.txt");
        if (inputs.yanFortress)
            CreateYanFortress(inputs.biomes.Single(), camera, avoid, collision, light, inputFingerprint);
        else if (inputs.huanglongDefense)
        {
            var stage = CreateHuanglongDefense(inputs.biomes.Single(), camera, avoid, collision, light, inputFingerprint,
                inputs.huanglingDing, inputs.tianlanAvatar);
            if (inputs.hanLiDisplay is { bones: > 0 })
                stage.hanLiDisplay = CreateHanLiDisplay(rig.transform, inputs.hanLiDisplay);
        }
        else if (inputs.luoyunBreakthrough)
            CreateLuoyunBreakthrough(inputs.biomes.Single(), camera, avoid, collision, light, inputFingerprint, inputs.nascentSoul);
        else if (inputs.xutianPalace)
            CreateXutianPalace(inputs.biomes.Single(), camera, avoid, collision, light, inputFingerprint);
        else if (inputs.combined)
            CreateCombined(inputs, camera, avoid, collision, light, inputFingerprint);
        else
        {
            var rock = Load("rock");
            var pine = Load("pine");
            var human = File.Exists(Root + "/Imports/human.glb") ? Load("human") : null;
            var climate = new GameObject("Clouds");
            PutCloud(climate.transform, 59f);
            PutCloud(climate.transform, 72f);
            var probe = new GameObject("Landmark tour").AddComponent<S4LandmarkTour>();
            probe.airCamera = camera;
            probe.followCamera = avoid;
            probe.actor = collision;
            probe.contact = rig.AddComponent<S4LandmarkContact>();
            probe.cloudDeck = climate;
            probe.baseline = inputs.baseline;
            probe.expectedLandmarkCount = inputs.landmarkCount;
            probe.inputsSha = inputFingerprint;
            probe.biomes = inputs.biomes.Select((entry, order) => CreateBiome(entry, order, inputs.baseline, rock, pine, human,
                inputs.biomes[(order + 1) % 8])).ToArray();
            foreach (var biome in probe.biomes)
                biome.root.SetActive(false);
        }

        if (!EditorSceneManager.SaveScene(scene, ScenePath))
            throw new InvalidOperationException("未能保存八群系巡游场。");
        PlayerSettings.productName = "S4Landmarks";
        PlayerSettings.runInBackground = true;
        PlayerSettings.defaultScreenWidth = 1280;
        PlayerSettings.defaultScreenHeight = 720;
        var previousFrameTiming = PlayerSettings.enableFrameTimingStats;
        try
        {
            if (inputs.combined)
                PlayerSettings.enableFrameTimingStats = true;
            if (BuildPipeline.BuildPlayer(new BuildPlayerOptions
            {
                target = BuildTarget.StandaloneOSX,
                locationPathName = folder,
                scenes = new[] { ScenePath },
                options = BuildOptions.Development
            }).summary.result != BuildResult.Succeeded)
                throw new InvalidOperationException("八群系巡游场构建失败。");
        }
        finally
        {
            PlayerSettings.enableFrameTimingStats = previousFrameTiming;
        }
    }

    static S4LandmarkTour.Biome CreateBiome(Entry entry, int order, bool baseline, GameObject rock, GameObject pine,
        GameObject crowd, Entry adjoining)
    {
        var place = new GameObject(entry.id);
        var result = new S4LandmarkTour.Biome
        {
            id = entry.id, title = entry.title, scope = entry.scope, kind = entry.kind, root = place,
            referenceFeatures = entry.reference_features, proceduralScope = entry.procedural_scope,
            route = entry.routeUnity, flightRoute = entry.flightUnity, anchor = entry.anchorUnity,
            skyColor = Color.Lerp(new Color(.38f, .54f, .69f), new Color(.42f, .46f, .55f), order / 8f)
        };
        if (baseline)
        {
            var land = Box("Baseline tile", place.transform, new Vector3(0, -.3f, 0),
                new Vector3(64, .6f, 64), Surface("Baseline ground", new Color(.28f, .32f, .23f)));
            land.layer = SolidLayer;
            Box("Baseline adjoining tile", place.transform, new Vector3(0, -.3f, -64),
                new Vector3(64, .6f, 64), land.GetComponent<MeshRenderer>().sharedMaterial).layer = SolidLayer;
            result.route = new [] { new Vector3(0, 0, 29), new Vector3(0, 0, 14), new Vector3(0, 0, -10) };
            result.anchor = result.route[1];
            foreach (var at in new [] { -24f, -13f, 1f, 17f, 25f })
            {
                Fixture(pine, place.transform, new Vector3(-5.3f, 0, at));
                Fixture(rock, place.transform, new Vector3(5f, 0, at - 2f));
            }
        }
        else
        {
            var tile = Load(entry.id);
            var main = Fixture(tile, place.transform, Vector3.zero);
            var neighbor = Fixture(Load(adjoining.id), place.transform, new Vector3(0, 0, -64));
            var mainSolids = ImportSolidMeshes(main);
            var linkedSolids = ImportSolidMeshes(neighbor);
            if (mainSolids == 0 || linkedSolids == 0)
                throw new InvalidOperationException($"{entry.id} 或邻块的 Solid_ 实体网格缺失。");
            result.adjoiningBiome = adjoining.id;
            result.importedSolidColliders = mainSolids;
            result.importedRenderers = main.GetComponentsInChildren<MeshRenderer>().Count(renderer => renderer.enabled);
        }

        // 南接缝试跑与背景分开；实体撞击探针在群系之外的独立测试台。
        result.seam = new Vector3(0, 0, -32f);
        var fixture = new GameObject("Collision test lane");
        fixture.transform.SetParent(place.transform, false);
        fixture.transform.position = new Vector3(78f, 0, 0);
        result.probeRoot = fixture;
        var deckMaterial = Surface("Collision deck", new Color(.30f, .32f, .34f));
        Box("Collision deck", fixture.transform, new Vector3(0, -.3f, 0),
            new Vector3(30f, .6f, 42f), deckMaterial).layer = SolidLayer;

        var tree = Fixture(pine, fixture.transform, new Vector3(0, 0, -11));
        var treeBounds = VisualBounds(tree);
        var trunk = tree.AddComponent<CapsuleCollider>();
        tree.layer = SolidLayer;
        trunk.center = tree.transform.InverseTransformPoint(new Vector3(treeBounds.center.x,
            treeBounds.min.y + 1.7f, treeBounds.center.z));
        trunk.radius = .46f;
        trunk.height = 3.4f;

        var ridge = Fixture(rock, fixture.transform, new Vector3(0, 0, -3));
        var stoneBody = AddStaticCollider(ridge);
        var wall = Box("Wall probe", fixture.transform, Vector3.forward * 4f + Vector3.up * 1.4f,
            new Vector3(.58f, 2.8f, 2.7f), deckMaterial);
        wall.layer = SolidLayer;
        var human = crowd
            ? Fixture(crowd, fixture.transform, Vector3.forward * 12)
            : CreateActor("Character sized obstruction", new Color(.37f, .32f, .41f));
        if (!crowd)
        {
            human.transform.SetParent(fixture.transform, false);
            human.transform.localPosition = Vector3.forward * 12;
        }
        result.crowdModel = crowd != null;
        human.layer = SolidLayer;
        var body = human.AddComponent<CapsuleCollider>();
        body.radius = .32f;
        body.height = 1.8f;
        body.center = Vector3.up * .9f;

        result.obstacles = new []
        {
            new S4LandmarkTour.Obstacle { kind = "tree-trunk", collider = trunk },
            new S4LandmarkTour.Obstacle { kind = "rock", collider = stoneBody },
            new S4LandmarkTour.Obstacle { kind = "wall", collider = wall.GetComponent<Collider>() },
            new S4LandmarkTour.Obstacle { kind = "character-sized", collider = body }
        };
        return result;
    }

    static int ImportSolidMeshes(GameObject root)
    {
        var count = 0;
        foreach (var filter in root.GetComponentsInChildren<MeshFilter>())
        {
            if (!filter.sharedMesh)
                continue;
            var node = filter.transform;
            while (node && node != root.transform && !node.name.StartsWith("Solid_", StringComparison.Ordinal))
                node = node.parent;
            if (!node || !node.name.StartsWith("Solid_", StringComparison.Ordinal))
                continue;
            filter.gameObject.layer = SolidLayer;
            filter.gameObject.AddComponent<MeshCollider>().sharedMesh = filter.sharedMesh;
            if (node.name.Equals("Solid_TreeTrunks", StringComparison.Ordinal)
                && filter.TryGetComponent<MeshRenderer>(out var renderer))
                renderer.enabled = false;
            count++;
        }
        return count;
    }

    static Collider AddStaticCollider(GameObject obj)
    {
        var filter = obj.GetComponentsInChildren<MeshFilter>().FirstOrDefault(mesh => mesh.sharedMesh);
        if (!filter)
            throw new InvalidOperationException("石块试件缺少碰撞源网格。");
        filter.gameObject.layer = SolidLayer;
        var collider = filter.gameObject.AddComponent<MeshCollider>();
        collider.sharedMesh = filter.sharedMesh;
        return collider;
    }

    static GameObject Load(string id)
    {
        var asset = AssetDatabase.LoadAssetAtPath<GameObject>($"{Root}/Imports/{id}.glb");
        if (!asset)
            throw new InvalidOperationException($"缺少群系或试件 GLB：{id}");
        return asset;
    }

    static GameObject Fixture(GameObject asset, Transform parent, Vector3 at)
    {
        var item = new GameObject(asset.name);
        item.transform.SetParent(parent, false);
        item.transform.localPosition = at;
        PrefabUtility.InstantiatePrefab(asset, item.transform);
        return item;
    }

    static Bounds VisualBounds(GameObject model)
    {
        var objects = model.GetComponentsInChildren<Renderer>();
        var bounds = objects[0].bounds;
        foreach (var renderer in objects)
            bounds.Encapsulate(renderer.bounds);
        return bounds;
    }

    static Material Surface(string name, Color color)
    {
        var material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        material.SetColor("_BaseColor", color);
        material.SetFloat("_Smoothness", .18f);
        AssetDatabase.CreateAsset(material, $"{Root}/Generated/{name}.mat");
        return material;
    }

    static GameObject CreateActor(string name, Color color)
    {
        var root = new GameObject(name);
        var material = Surface(name, color);
        var body = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        body.transform.SetParent(root.transform, false);
        body.transform.localPosition = Vector3.up * .82f;
        body.transform.localScale = new Vector3(.55f, .68f, .55f);
        body.GetComponent<MeshRenderer>().sharedMaterial = material;
        UnityEngine.Object.DestroyImmediate(body.GetComponent<Collider>());
        var head = GameObject.CreatePrimitive(PrimitiveType.Sphere);
        head.transform.SetParent(root.transform, false);
        head.transform.localPosition = Vector3.up * 1.69f;
        head.transform.localScale = Vector3.one * .33f;
        head.GetComponent<MeshRenderer>().sharedMaterial = material;
        UnityEngine.Object.DestroyImmediate(head.GetComponent<Collider>());
        return root;
    }

    static GameObject Box(string name, Transform parent, Vector3 center, Vector3 scale, Material material)
    {
        var item = GameObject.CreatePrimitive(PrimitiveType.Cube);
        item.name = name;
        item.transform.SetParent(parent, false);
        item.transform.localPosition = center;
        item.transform.localScale = scale;
        item.GetComponent<MeshRenderer>().sharedMaterial = material;
        return item;
    }

    static void PutCloud(Transform root, float altitude)
    {
        var layer = GameObject.CreatePrimitive(PrimitiveType.Quad);
        layer.name = "Cloud layer " + altitude;
        layer.transform.SetParent(root, false);
        layer.transform.localPosition = Vector3.up * altitude;
        layer.transform.localRotation = Quaternion.Euler(90f, 0, 0);
        layer.transform.localScale = Vector3.one * 1250f;
        UnityEngine.Object.DestroyImmediate(layer.GetComponent<Collider>());
        var material = new Material(Shader.Find("WorldModel/S4LandmarkCloud"));
        AssetDatabase.CreateAsset(material, $"{Root}/Generated/Cloud-{altitude}.mat");
        var renderer = layer.GetComponent<MeshRenderer>();
        renderer.sharedMaterial = material;
        renderer.shadowCastingMode = ShadowCastingMode.Off;
        renderer.receiveShadows = false;
    }
}

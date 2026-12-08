using System;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

public static partial class S4LandmarkLab
{
    static S4LandmarkYan CreateYanFortress(Entry entry, Camera camera, S4LandmarkCamera avoid,
        CharacterController actor, Light daylight, TextAsset fingerprint, Transform tile = null)
    {
        var root = new GameObject("Yan fortress riverside");
        var stage = root.AddComponent<S4LandmarkYan>();
        stage.embedded = tile != null;
        var map = Fixture(Load(entry.id), root.transform, Vector3.zero);
        stage.map = map.transform;
        stage.solidNodes = ImportSolidMeshes(map);
        stage.cameraView = camera;
        stage.followCamera = avoid;
        stage.actor = actor;
        stage.sun = daylight;
        stage.inputsSha = fingerprint;
        stage.route = new[] { 36f * Vector3.forward }.Concat(entry.routeUnity).ToArray();
        stage.gate = Anchor(map, "Yan_Gate");
        stage.bridge = Anchor(map, "Yan_River");
        stage.market = Anchor(map, "Yan_Market");
        stage.wall = Anchor(map, "Solid_YanGateWalls").GetComponent<Collider>();
        stage.railing = Anchor(map, "Solid_YanBridgeRails").GetComponent<Collider>();
        if (!stage.wall || !stage.railing || stage.solidNodes < 8)
            throw new InvalidOperationException("燕家堡缺少城墙、栏杆或步道实体。");

        stage.artwork = map.GetComponentsInChildren<Transform>(true).Any(part => part.name == "YanBridgeLighting");
        var lantern = Surface("Yan daylight paper", new Color(.83f, .59f, .29f));
        stage.nightPaper = Surface("Yan illuminated paper", new Color(.83f, .48f, .17f));
        stage.nightPaper.EnableKeyword("_EMISSION");
        stage.nightPaper.SetColor("_EmissionColor", new Color(1f, .47f, .12f) * (stage.artwork ? 1.85f : 2.12f));
        stage.dayPaper = lantern;
        var paperNames = new[] { "YanLanternGlass", "YanPaperWindows", "MarketLanterns" };
        if (stage.artwork)
            paperNames = paperNames.Append("YanBridgeLighting").ToArray();
        stage.paper = paperNames.Select(name =>
        {
            var renderer = Anchor(map, name).GetComponent<MeshRenderer>();
            renderer.sharedMaterial = lantern;
            return renderer;
        }).ToArray();
        var river = Anchor(map, "YanRiverWater").GetComponent<MeshRenderer>();
        var shader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkYanRiver.shader");
        if (!shader)
            throw new InvalidOperationException("燕家堡缺少河面着色器。");
        stage.river = new Material(shader);
        stage.river.SetFloat("_Art", stage.artwork ? 1f : 0f);
        AssetDatabase.CreateAsset(stage.river, Root + "/Generated/Yan flowing canal.mat");
        river.sharedMaterial = stage.river;
        river.shadowCastingMode = ShadowCastingMode.Off;

        var lightPositions = stage.artwork
            ? new[] { -15.2f, -10.5f, -7.2f, -3.3f, 1.58f, 5.37f, 9.3f, 14.75f, 18.9f }
            : new[] { -15.2f, -9.9f, -6.5f, -3.0f, 1.58f, 7.0f, 13.3f, 18.6f, 22.5f };
        stage.lanterns = lightPositions
            .SelectMany(z => new[] { -1f, 1f }.Select(side =>
            {
                var x = stage.artwork ? (z is >= -10.5f and < 2f ? 2.08f : 3.92f)
                    : (z is > -10f and < 2f ? 2.28f : 4.42f);
                var y = stage.artwork ? (z < -10f ? 2.82f : (z is > -9f and < 0f ? 3.44f : 3.13f))
                    : (z is > -9f and < 2f ? 3.08f : 2.97f);
                return LuoyunPointLight(root.transform, new Vector3(side * x, y, -z),
                    new Color(1, .54f, stage.artwork ? .23f : .21f),
                    stage.artwork ? 7.0f : 7.6f, stage.artwork ? 5.9f : 5.1f);
            })).ToArray();
        Box("Country lane seam", root.transform, new Vector3(0, -.31f, 36.4f),
            new Vector3(7f, .6f, 8.8f), Surface("Yan approach ground", new Color(.28f, .26f, .22f))).layer = SolidLayer;
        if (!tile)
        {
            camera.farClipPlane = 145f;
            if (stage.artwork)
                SetUpYanAtmosphere(stage);
        }
        if (tile)
            root.transform.SetParent(tile, false);
        return stage;
    }

    static void SetUpYanAtmosphere(S4LandmarkYan stage)
    {
        var camera = stage.cameraView.GetUniversalAdditionalCameraData();
        camera.renderPostProcessing = true;
        camera.antialiasing = AntialiasingMode.SubpixelMorphologicalAntiAliasing;
        camera.antialiasingQuality = AntialiasingQuality.High;
        var volume = new GameObject("Yan camera glow").AddComponent<Volume>();
        volume.transform.SetParent(stage.transform, false);
        volume.isGlobal = true;
        var profile = ScriptableObject.CreateInstance<VolumeProfile>();
        AssetDatabase.CreateAsset(profile, Root + "/Generated/Yan night volume.asset");
        var bloom = profile.Add<Bloom>();
        bloom.threshold.Override(1.08f);
        bloom.intensity.Override(.42f);
        bloom.scatter.Override(.58f);
        AssetDatabase.AddObjectToAsset(bloom, profile);
        EditorUtility.SetDirty(profile);
        volume.sharedProfile = profile;
        stage.nightGlow = volume.gameObject;

        var shader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkYanMist.shader");
        if (!shader)
            throw new InvalidOperationException("燕家堡缺少河面烟气着色器。");
        var cold = new Material(shader);
        cold.SetColor("_Tint", new Color(.31f, .43f, .58f, .31f));
        AssetDatabase.CreateAsset(cold, Root + "/Generated/Yan river haze.mat");
        var warm = new Material(cold);
        warm.SetColor("_Tint", new Color(.58f, .29f, .17f, .26f));
        AssetDatabase.CreateAsset(warm, Root + "/Generated/Yan lamp haze.mat");
        var placements = new (Vector3 position, Vector2 size, Material material)[]
        {
            (new(-9.8f,.32f,4.75f), new(14f,2.48f), cold),
            (new(-5.2f,.60f,2.07f), new(11f,2.81f), cold),
            (new(4.22f,.29f,5.63f), new(9.82f,1.64f), cold),
            (new(9.56f,.43f,7.65f), new(12.6f,2.38f), cold),
            (new(-2.91f,1.82f,7.72f), new(4.32f,2.83f), warm),
            (new(2.74f,1.93f,2.19f), new(5.24f,2.54f), warm)
        };
        stage.mist = placements.Select((part, index) =>
        {
            var cloud = GameObject.CreatePrimitive(PrimitiveType.Quad);
            cloud.name = $"Yan canal haze {index + 1}";
            cloud.transform.SetParent(stage.transform, false);
            cloud.transform.localPosition = part.position;
            cloud.transform.localScale = new Vector3(part.size.x, part.size.y, 1);
            UnityEngine.Object.DestroyImmediate(cloud.GetComponent<Collider>());
            var renderer = cloud.GetComponent<MeshRenderer>();
            renderer.sharedMaterial = part.material;
            renderer.shadowCastingMode = ShadowCastingMode.Off;
            renderer.receiveShadows = false;
            return renderer;
        }).ToArray();
        stage.architectureLights = new[]
        {
            LuoyunPointLight(stage.transform, new Vector3(0, 3.92f, 15.62f), new Color(.92f, .30f, .13f), 14f, 8.1f),
            LuoyunPointLight(stage.transform, new Vector3(-2.75f, 2.38f, 4.1f), new Color(1, .53f, .21f), 13f, 6.7f),
            LuoyunPointLight(stage.transform, new Vector3(2.73f, 2.39f, 4.3f), new Color(1, .55f, .22f), 13f, 6.7f)
        };
        AssetDatabase.SaveAssets();
    }
}

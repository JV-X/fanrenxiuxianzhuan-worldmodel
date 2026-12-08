using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

public static partial class S4LandmarkLab
{
    static S4LandmarkHuanglong CreateHuanglongDefense(Entry entry, Camera camera, S4LandmarkCamera avoid,
        CharacterController actor, Light daylight, TextAsset fingerprint, HuanglingInput huangling, TianlanInput tianlan, Transform tile = null)
    {
        var root = new GameObject("Huanglong defense");
        var stage = root.AddComponent<S4LandmarkHuanglong>();
        stage.embedded = tile != null;
        var ground = Fixture(Load(entry.id), root.transform, Vector3.zero);
        stage.map = ground.transform;
        stage.solidNodes = ImportSolidMeshes(ground);
        stage.cameraView = camera;
        stage.followCamera = avoid;
        stage.actor = actor;
        stage.inputsSha = fingerprint;
        stage.route = new[] { 36f * Vector3.forward }.Concat(entry.routeUnity).ToArray();
        stage.stoneWall = Anchor(ground, "Solid_HuanglongGateWalls").GetComponent<Collider>();
        if (!stage.stoneWall || stage.solidNodes < 7)
            throw new InvalidOperationException("黄龙山石垣或步道缺少实体网格。");

        var seal = Anchor(ground, "Defense_Shield");
        var ward = GameObject.CreatePrimitive(PrimitiveType.Cube);
        ward.name = "Formation shield";
        ward.transform.SetParent(root.transform, false);
        ward.transform.position = seal.position + Vector3.up * 2.02f;
        ward.transform.localScale = new Vector3(4.74f, 4.04f, .20f);
        ward.layer = SolidLayer;
        stage.shield = ward.GetComponent<BoxCollider>();
        var shieldShader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkHuanglongShield.shader");
        var lightShader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkLuoyunLight.shader");
        if (!shieldShader || !lightShader)
            throw new InvalidOperationException("黄龙山缺少护阵或阵塔光束着色器。");
        var shieldMaterial = new Material(shieldShader);
        AssetDatabase.CreateAsset(shieldMaterial, Root + "/Generated/Huanglong shield.mat");
        var display = ward.GetComponent<MeshRenderer>();
        display.sharedMaterial = shieldMaterial;
        display.shadowCastingMode = ShadowCastingMode.Off;
        display.receiveShadows = false;
        stage.shieldVisual = display;
        stage.beamMaterial = new Material(lightShader);
        AssetDatabase.CreateAsset(stage.beamMaterial, Root + "/Generated/Huanglong beam.mat");

        var disc = Fixture(Load("qianyin-array-disc-ep193"), root.transform, Anchor(ground, "Defense_Disc").position);
        stage.discFocus = Anchor(disc, "DiscFocus");
        stage.discGrip = Anchor(disc, "DiscGrip");
        var tower = Load("huanglong-beam-tower-ep193");
        stage.towerEmitters = new[] { "Defense_TowerWest", "Defense_TowerEast", "Defense_TowerRear" }.Select(name =>
        {
            var position = Anchor(ground, name).position;
            var instance = Fixture(tower, root.transform, position);
            var footing = Anchor(instance, "TowerFoot");
            var emitter = Anchor(instance, "BeamEmitter");
            if (Vector3.Distance(footing.position, position) > .005f || emitter.position.y < position.y + 4f)
                throw new InvalidOperationException($"阵塔 {name} 的光束与塔基定位异常。");
            var bounds = VisualBounds(instance);
            instance.layer = SolidLayer;
            var physical = instance.AddComponent<BoxCollider>();
            physical.center = instance.transform.InverseTransformPoint(bounds.center);
            physical.size = bounds.size;
            return emitter;
        }).ToArray();

        Box("Mountain trail join", root.transform, new Vector3(0, -.31f, 36.4f),
            new Vector3(7.0f, .6f, 8.8f), Surface("Defense entry ground", new Color(.18f, .26f, .22f))).layer = SolidLayer;
        if (!tile)
        {
            RenderSettings.fog = true;
            RenderSettings.fogMode = FogMode.ExponentialSquared;
            RenderSettings.fogColor = new Color(.15f, .26f, .24f);
            RenderSettings.fogDensity = .025f;
            RenderSettings.ambientLight = new Color(.28f, .36f, .36f);
            camera.backgroundColor = RenderSettings.fogColor;
            camera.farClipPlane = 145f;
            daylight.color = new Color(.65f, .77f, .89f);
            daylight.intensity = .83f;
            daylight.transform.rotation = Quaternion.Euler(33f, -34f, 0);
        }
        stage.shieldLight = LuoyunPointLight(root.transform, seal.position + new Vector3(0, 1.9f, 1.67f),
            new Color(.18f, .63f, 1f), 9f, 7.6f);
        stage.discLight = LuoyunPointLight(root.transform, stage.discFocus.position + new Vector3(.2f, .48f, .46f),
            new Color(1f, .66f, .25f), 3.8f, 5.4f);
        if (huangling is { model: { Length: > 0 } })
            stage.huangling = CreateHuangling(root.transform, huangling);
        if (tianlan is { site: { Length: > 0 } })
            stage.tianlan = CreateTianlan(root.transform, ground.transform, tianlan);
        if (tile)
            root.transform.SetParent(tile, false);
        return stage;
    }

    static S4LandmarkHuangling CreateHuangling(Transform parent, HuanglingInput input)
    {
        if (input.model != "huangling-ding-ep194" || input.scale <= 0f || input.radius <= 0f ||
            input.verticalTolerance <= 0f || input.shotFov is < 1f or > 179f)
            throw new InvalidOperationException("黄龙山黄灵鼎的场景参数无效。");
        using var digest = SHA256.Create();
        var actualSha = string.Concat(digest.ComputeHash(File.ReadAllBytes($"{Root}/Imports/{input.model}.glb"))
            .Select(value => value.ToString("x2")));
        if (actualSha != input.sha256)
            throw new InvalidOperationException("黄龙山黄灵鼎导入素材与清单指纹不符。");

        var anchor = new GameObject("Defense_HuanglingRest").transform;
        anchor.SetParent(parent, false);
        anchor.localPosition = input.origin;
        anchor.localRotation = Quaternion.Euler(0f, input.yaw, 0f);
        var ding = Fixture(Load(input.model), anchor, Vector3.zero);
        ding.transform.localScale = Vector3.one * input.scale;
        var triangles = ding.GetComponentsInChildren<MeshFilter>().Sum(part =>
            Enumerable.Range(0, part.sharedMesh.subMeshCount).Sum(index => (int)part.sharedMesh.GetIndexCount(index) / 3));
        if (triangles != input.triangles || ding.GetComponentsInChildren<Collider>(true).Length != 0)
            throw new InvalidOperationException("黄龙山黄灵鼎网格面数或通路碰撞状态与清单不符。");
        _ = Anchor(ding, "TripodGrip");
        var shader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkHuanglingLight.shader");
        if (!shader)
            throw new InvalidOperationException("黄龙山黄灵鼎缺少 URP 青光与金色粒子材质。");
        var material = new Material(shader);
        AssetDatabase.CreateAsset(material, Root + "/Generated/Huangling field.mat");
        var cast = anchor.gameObject.AddComponent<S4LandmarkHuangling>();
        cast.ding = ding.AddComponent<S4HuanglingDing>();
        cast.effectAnchor = Anchor(ding, "TripodVfx");
        cast.material = material;
        cast.sha256 = actualSha;
        cast.triangles = triangles;
        cast.approach = input.approach;
        cast.shotEye = input.shotEye;
        cast.shotTarget = input.shotTarget;
        cast.shotFov = input.shotFov;
        cast.interactionRadius = input.radius;
        cast.verticalTolerance = input.verticalTolerance;
        return cast;
    }
}

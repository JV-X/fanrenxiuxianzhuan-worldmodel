using System;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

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

        var lantern = Surface("Yan daylight paper", new Color(.83f, .59f, .29f));
        stage.nightPaper = Surface("Yan illuminated paper", new Color(.83f, .48f, .17f));
        stage.nightPaper.EnableKeyword("_EMISSION");
        stage.nightPaper.SetColor("_EmissionColor", new Color(1f, .47f, .12f) * 2.12f);
        stage.dayPaper = lantern;
        stage.paper = new[] { "YanLanternGlass", "YanPaperWindows", "MarketLanterns" }.Select(name =>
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
        AssetDatabase.CreateAsset(stage.river, Root + "/Generated/Yan flowing canal.mat");
        river.sharedMaterial = stage.river;
        river.shadowCastingMode = ShadowCastingMode.Off;

        stage.lanterns = new[] { -15.2f, -9.9f, -6.5f, -3.0f, 1.58f, 7.0f, 13.3f, 18.6f, 22.5f }
            .SelectMany(z => new[] { -1f, 1f }.Select(side =>
            {
                var x = z is > -10f and < 2f ? 2.28f : 4.42f;
                var y = z is > -9f and < 2f ? 3.08f : 2.97f;
                return LuoyunPointLight(root.transform, new Vector3(side * x, y, -z),
                    new Color(1, .54f, .21f), 7.6f, 5.1f);
            })).ToArray();
        Box("Country lane seam", root.transform, new Vector3(0, -.31f, 36.4f),
            new Vector3(7f, .6f, 8.8f), Surface("Yan approach ground", new Color(.28f, .26f, .22f))).layer = SolidLayer;
        if (!tile)
        {
            camera.farClipPlane = 145f;
        }
        if (tile)
            root.transform.SetParent(tile, false);
        return stage;
    }
}

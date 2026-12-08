using System;
using System.Linq;
using UnityEditor;
using UnityEngine;

public static partial class S4LandmarkLab
{
    static S4LandmarkXutian CreateXutianPalace(Entry entry, Camera camera, S4LandmarkCamera avoid,
        CharacterController actor, Light daylight, TextAsset fingerprint, Transform tile = null)
    {
        var root = new GameObject("Xutian Palace");
        var scene = root.AddComponent<S4LandmarkXutian>();
        scene.embedded = tile != null;
        var model = Fixture(Load(entry.id), root.transform, Vector3.zero);
        var solids = ImportSolidMeshes(model);
        if (solids < 5)
            throw new InvalidOperationException("虚天殿缺少指定的实体路段或石构件。");
        scene.importedSolids = solids;
        scene.modelRoot = model.transform;
        scene.cameraView = camera;
        scene.followCamera = avoid;
        scene.actor = actor;
        scene.inputsSha = fingerprint;
        scene.route = new[] { Vector3.forward * 36f }.Concat(entry.routeUnity).ToArray();
        scene.flamePoint = Anchor(model, "Mechanism_IceFlame");
        scene.dingRest = Anchor(model, "Mechanism_DingRest");
        scene.dingRaised = Anchor(model, "Mechanism_DingRaised");
        scene.dingHeld = Anchor(model, "Mechanism_DingHeld");
        var arm = new GameObject("Receiving palm").transform;
        arm.SetParent(actor.transform, false);
        arm.localPosition = new Vector3(.35f, 1.17f, -.63f);
        var hand = GameObject.CreatePrimitive(PrimitiveType.Sphere);
        hand.name = "Palm";
        hand.transform.SetParent(arm, false);
        hand.transform.localScale = new Vector3(.18f, .11f, .23f);
        hand.GetComponent<Renderer>().sharedMaterial = Surface("Test actor palm", new Color(.56f, .42f, .30f));
        UnityEngine.Object.DestroyImmediate(hand.GetComponent<Collider>());
        var reach = new Vector3(.29f, 1.36f, -.018f) - arm.localPosition;
        var sleeve = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        sleeve.name = "Receiving arm";
        sleeve.transform.SetParent(arm, false);
        sleeve.transform.localPosition = .5f * reach;
        sleeve.transform.localRotation = Quaternion.FromToRotation(Vector3.up, reach);
        sleeve.transform.localScale = new Vector3(.21f, .53f * reach.magnitude, .21f);
        sleeve.GetComponent<Renderer>().sharedMaterial = actor.GetComponentInChildren<Renderer>().sharedMaterial;
        UnityEngine.Object.DestroyImmediate(sleeve.GetComponent<Collider>());
        scene.receivingPalm = arm;
        scene.flame = Fixture(Load("blue-flame-ice-lotus-ep116"), root.transform, scene.flamePoint.position).transform;
        scene.flameMotion = scene.flame.gameObject.AddComponent<S4IceFlameMotion>();
        scene.flameCore = Anchor(scene.flame.gameObject, "FlameCore");
        scene.flameCrown = Anchor(scene.flame.gameObject, "FlameCrown");
        scene.tripod = Fixture(Load("xutian-tripod-ep116"), root.transform, scene.dingRest.position).transform;
        var iceShader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkXutianIce.shader");
        if (!iceShader)
            throw new InvalidOperationException("虚天殿缺少冰屑与冷焰着色器。");
        scene.iceMaterial = new Material(iceShader);
        AssetDatabase.CreateAsset(scene.iceMaterial, Root + "/Generated/Xutian flowing ice.mat");
        scene.iceEffect = new GameObject("Xutian ice and flowing fire").AddComponent<S4LandmarkXutianIce>();
        scene.iceEffect.transform.SetParent(scene.flamePoint, false);

        Box("Connection to ice terrace", root.transform, new Vector3(0, -.31f, 36.4f),
            new Vector3(7f, .6f, 8.8f),
            Surface("Entrance frozen paving", new Color(.26f, .37f, .44f))).layer = SolidLayer;
        if (!tile)
        {
            RenderSettings.fog = true;
            RenderSettings.fogMode = FogMode.ExponentialSquared;
            RenderSettings.fogDensity = .022f;
            RenderSettings.fogColor = new Color(.28f, .41f, .55f);
            RenderSettings.ambientLight = new Color(.31f, .41f, .52f);
            camera.backgroundColor = RenderSettings.fogColor;
            camera.farClipPlane = 120f;
            daylight.color = new Color(.65f, .78f, 1f);
            daylight.intensity = 1.04f;
            daylight.transform.rotation = Quaternion.Euler(29f, 154f, 0);
        }

        var glow = new GameObject("Cold light").AddComponent<Light>();
        glow.transform.SetParent(root.transform, false);
        glow.transform.position = scene.flamePoint.position + Vector3.up * 2.6f;
        glow.type = LightType.Point;
        glow.color = new Color(.20f, .70f, 1f);
        glow.range = 15f;
        glow.intensity = 3.9f;
        scene.coldLight = glow;

        var glints = new GameObject("Tripod glints").AddComponent<Light>();
        glints.transform.SetParent(root.transform, false);
        glints.type = LightType.Point;
        glints.color = new Color(.51f, .84f, .95f);
        glints.range = 9f;
        glints.intensity = 5.4f;
        scene.tripodLight = glints;
        if (tile)
            root.transform.SetParent(tile, false);
        return scene;
    }

    static Transform Anchor(GameObject root, string name)
    {
        var found = root.GetComponentsInChildren<Transform>(true).Where(node => node.name == name).ToArray();
        if (found.Length != 1)
            throw new InvalidOperationException($"需要唯一挂点 {name}，当前有 {found.Length} 个。");
        return found[0];
    }
}

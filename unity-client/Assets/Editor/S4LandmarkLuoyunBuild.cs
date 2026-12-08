using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static partial class S4LandmarkLab
{
    static S4LandmarkLuoyun CreateLuoyunBreakthrough(Entry entry, Camera camera, S4LandmarkCamera avoid,
        CharacterController actor, Light daylight, TextAsset fingerprint, ModelInput nascentSoul, Transform tile = null)
    {
        var root = new GameObject("Luoyun cave ground");
        var trial = root.AddComponent<S4LandmarkLuoyun>();
        trial.embedded = tile != null;
        var model = Fixture(Load(entry.id), root.transform, Vector3.zero);
        trial.model = model.transform;
        trial.importedSolids = ImportSolidMeshes(model);
        if (trial.importedSolids < 8)
            throw new InvalidOperationException("落云宗地块缺少洞府和步道路面的实体。");
        trial.route = new[] { new Vector3(0, 0, 36) }.Concat(entry.routeUnity).ToArray();
        trial.cameraView = camera;
        trial.followCamera = avoid;
        trial.actor = actor;
        trial.inputsSha = fingerprint;
        trial.dais = Anchor(model, "Breakthrough_Dais");
        trial.soulPoint = Anchor(model, "Breakthrough_Soul");
        trial.skyOrigin = Anchor(model, "Breakthrough_SkyOrigin");
        var effects = root.AddComponent<S4LandmarkLuoyunEffects>();
        trial.effects = effects;
        var shader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkLuoyunLight.shader");
        if (!shader)
            throw new InvalidOperationException("缺少落云宗洞府水帘和光枝着色器。");
        effects.lightMaterial = new Material(shader);
        AssetDatabase.CreateAsset(effects.lightMaterial, Root + "/Generated/Luoyun light line.mat");
        var clouds = new GameObject("Clouds over Luoyun peaks");
        clouds.transform.SetParent(root.transform, false);
        PutCloud(clouds.transform, 7.8f);
        PutCloud(clouds.transform, 10.75f);
        clouds.SetActive(false);
        trial.skyClouds = clouds;

        var character = Load("luoyun-hanli");
        var full = Fixture(character, root.transform, trial.dais.position);
        SeatHanLi(full);
        trial.meditator = full;
        var useNascentSoul = nascentSoul is { triangles: > 0 };
        var soul = Fixture(useNascentSoul ? Load("luoyun-nascent-soul") : character, root.transform, trial.soulPoint.position);
        soul.transform.localScale = Vector3.one * .34f;
        if (useNascentSoul)
        {
            var path = $"{Root}/Imports/luoyun-nascent-soul.glb";
            using var digest = SHA256.Create();
            trial.nascentSoulSha = BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes(path))).Replace("-", "").ToLowerInvariant();
            var skins = soul.GetComponentsInChildren<SkinnedMeshRenderer>();
            trial.claspedParts = skins.Where(skin => skin.sharedMesh.GetBlendShapeIndex("Clasped") >= 0).ToArray();
            var meshes = soul.GetComponentsInChildren<MeshFilter>().Select(filter => filter.sharedMesh)
                .Concat(skins.Select(skin => skin.sharedMesh));
            trial.nascentSoulTriangles = meshes.Sum(mesh => Enumerable.Range(0, mesh.subMeshCount)
                .Sum(index => (int)mesh.GetIndexCount(index) / 3));
            if (trial.nascentSoulSha != nascentSoul.sha256 || trial.nascentSoulTriangles != nascentSoul.triangles
                || trial.claspedParts.Length != 3 || !soul.GetComponentsInChildren<Transform>()
                    .Any(node => node.name == "Soul_AuraOrigin"))
                throw new InvalidOperationException("小元婴的指纹、网格、形态键或光晕挂点不符。");
        }
        else foreach (var renderer in soul.GetComponentsInChildren<SkinnedMeshRenderer>())
        {
            var materials = renderer.sharedMaterials.Select((source, index) =>
            {
                var glowing = new Material(source);
                glowing.EnableKeyword("_EMISSION");
                glowing.SetColor("_EmissionColor", new Color(.24f, .99f, .54f) * .85f);
                if (glowing.HasProperty("_BaseColor"))
                    glowing.SetColor("_BaseColor", new Color(.68f, .89f, .68f));
                AssetDatabase.CreateAsset(glowing, Root + $"/Generated/Luoyun soul {index}.mat");
                return glowing;
            }).ToArray();
            renderer.sharedMaterials = materials;
        }
        trial.soul = soul;
        full.SetActive(false);
        soul.SetActive(false);

        Box("Connection to medicinal garden", root.transform, new Vector3(0, -.31f, 36.4f),
            new Vector3(7, .6f, 8.8f), Surface("Medicinal trail verge", new Color(.28f, .32f, .22f))).layer = SolidLayer;
        if (!tile)
        {
            RenderSettings.fog = true;
            RenderSettings.fogMode = FogMode.ExponentialSquared;
            RenderSettings.fogColor = new Color(.28f, .38f, .39f);
            RenderSettings.fogDensity = .016f;
            RenderSettings.ambientLight = new Color(.29f, .34f, .36f);
            camera.backgroundColor = RenderSettings.fogColor;
            camera.farClipPlane = 170f;
            daylight.color = new Color(.94f, .91f, .76f);
            daylight.intensity = 1.18f;
            daylight.transform.rotation = Quaternion.Euler(36f, -29f, 0);
        }
        LuoyunPointLight(root.transform, new Vector3(-4.5f, 4.75f, -8.9f), new Color(.26f, .59f, 1f), 12.5f, 12.8f);
        LuoyunPointLight(root.transform, new Vector3(4.8f, 3.5f, -13.6f), new Color(.30f, .65f, .8f), 12f, 9.1f);
        LuoyunPointLight(root.transform, new Vector3(5.8f, 1.31f, -17.4f), new Color(1f, .61f, .29f), 5f, 5.2f);
        LuoyunPointLight(root.transform, new Vector3(-8.7f, 1.35f, -5.9f), new Color(1f, .62f, .24f), 5.5f, 4.5f);
        LuoyunPointLight(root.transform, new Vector3(.4f, 2.45f, -7.5f), new Color(.69f, .86f, 1f), 6.4f, 4.8f);
        trial.omenLight = LuoyunPointLight(root.transform, trial.dais.position + Vector3.up * 3, new Color(.3f, 1, .68f), 10f, 0);
        if (tile)
            root.transform.SetParent(tile, false);
        return trial;
    }

    static Light LuoyunPointLight(Transform parent, Vector3 point, Color color, float radius, float intensity)
    {
        var lamp = new GameObject("Luoyun cave light").AddComponent<Light>();
        lamp.transform.SetParent(parent, false);
        lamp.transform.position = point;
        lamp.type = LightType.Point;
        lamp.color = color;
        lamp.range = radius;
        lamp.intensity = intensity;
        return lamp;
    }

    static void SeatHanLi(GameObject model)
    {
        var mesh = model.GetComponentInChildren<SkinnedMeshRenderer>();
        if (!mesh)
            throw new InvalidOperationException("落云宗韩立缺少已蒙皮网格。");
        var hips = Anchor(model, "Hips");
        var leftLeg = Anchor(model, "Left_UpperLeg");
        var rightLeg = Anchor(model, "Right_UpperLeg");
        var right = (rightLeg.position - leftLeg.position).normalized;
        var forward = Vector3.Cross(Vector3.up, right).normalized;
        var feet = Anchor(model, "Right_Toes").position - Anchor(model, "Right_Foot").position;
        if (Vector3.Dot(feet, forward) < 0)
            forward = -forward;
        model.transform.rotation = Quaternion.FromToRotation(forward, Vector3.forward);
        void Aim(string top, string bottom, Vector3 direction)
        {
            var bone = Anchor(model, top);
            var joint = Anchor(model, bottom);
            bone.rotation = Quaternion.FromToRotation(joint.position - bone.position, direction) * bone.rotation;
        }

        hips.position -= Vector3.up * .56f;
        for (var side = 0; side < 2; side++)
        {
            var prefix = side == 0 ? "Left" : "Right";
            var sign = side == 0 ? -1f : 1f;
            Aim(prefix + "_UpperLeg", prefix + "_LowerLeg", new Vector3(sign * .88f, -.19f, .57f));
            Aim(prefix + "_LowerLeg", prefix + "_Foot", new Vector3(-sign * .91f, -.09f, .53f));
            Aim(prefix + "_UpperArm", prefix + "_LowerArm", new Vector3(sign * .23f, -.84f, .36f));
            Aim(prefix + "_LowerArm", prefix + "_Hand", new Vector3(sign * .32f, -.6f, .66f));
            var hem = prefix.ToLowerInvariant();
            Aim("hem_" + hem + "_01", "hem_" + hem + "_02", new Vector3(sign * .48f, -.40f, .76f));
            Aim("hem_" + hem + "_02", "hem_" + hem + "_03", new Vector3(sign * .10f, -.31f, .88f));
        }

        using var bake = new LuoyunPoseBounds(mesh);
        model.transform.position += Vector3.up * (model.transform.position.y - bake.LowestY + .018f);
    }

    sealed class LuoyunPoseBounds : IDisposable
    {
        readonly Mesh baked = new Mesh();
        public float LowestY { get; }

        public LuoyunPoseBounds(SkinnedMeshRenderer source)
        {
            source.BakeMesh(baked);
            LowestY = baked.vertices.Min(vertex => source.transform.TransformPoint(vertex).y);
        }

        public void Dispose() => UnityEngine.Object.DestroyImmediate(baked);
    }
}

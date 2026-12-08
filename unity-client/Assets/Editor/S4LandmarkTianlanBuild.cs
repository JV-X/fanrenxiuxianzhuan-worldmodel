using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

public static partial class S4LandmarkLab
{
    [Serializable] sealed class TianlanInput
    {
        public string site, scope, standaloneSha256, sourceLabel;
        public bool originalEpisodeEvidence;
        public int fps;
        public string[] bones;
        public Vector3 approach, origin, target, shotEye, shotTarget, mouthInModel;
        public TianlanLevel[] levels;
        public S4LandmarkTianlan.Move[] moves;
    }

    [Serializable] sealed class TianlanLevel
    {
        public string model, sha256;
        public int triangles;
    }

    static S4LandmarkTianlan CreateTianlan(Transform parent, Transform map, TianlanInput input)
    {
        if (input.site != "huanglong-defense" || input.sourceLabel != "小说补做" || input.originalEpisodeEvidence
            || string.IsNullOrEmpty(input.scope) || input.standaloneSha256?.Length != 64 || input.fps != 24
            || input.levels is not { Length: 3 } || input.moves is not { Length: 4 })
            throw new InvalidOperationException("黄龙山天澜缺少已验收三档或小说补做标记。");
        Physics.SyncTransforms();
        Vector3 Support(Vector3 position)
        {
            if (!Physics.Raycast(position + Vector3.up * .3f, Vector3.down, out var hit, 1.5f, 1 << SolidLayer)
                || !hit.collider.transform.IsChildOf(map) || hit.collider.name != "Solid_HuanglongCourt")
                throw new InvalidOperationException($"天澜摆位 {position} 必须落在原黄龙山内庭。");
            return hit.point;
        }

        var node = new GameObject("天澜圣兽内庭试玩");
        node.transform.SetParent(parent, false);
        node.transform.position = Support(input.approach);
        var actor = node.AddComponent<S4LandmarkTianlan>();
        actor.scope = input.scope;
        actor.standaloneSha256 = input.standaloneSha256;
        actor.shotEye = input.shotEye;
        actor.shotTarget = input.shotTarget;
        actor.mouthInModel = input.mouthInModel;
        actor.moves = input.moves;
        actor.origin = AnchorNode("天澜出场点", parent, Support(input.origin));
        actor.solidMask = 1 << SolidLayer;
        actor.levels = new S4LandmarkTianlan.Level[input.levels.Length];
        for (var lod = 0; lod < input.levels.Length; lod++)
        {
            var expected = input.levels[lod];
            var id = $"tianlan-avatar-lod{lod}";
            var path = $"{Root}/Imports/{id}.glb";
            using var digest = SHA256.Create();
            if (expected.model != id || string.Concat(digest.ComputeHash(File.ReadAllBytes(path))
                    .Select(value => value.ToString("x2"))) != expected.sha256)
                throw new InvalidOperationException($"天澜 LOD{lod} 与独立玩家输入指纹不一致。");
            var prefab = Load(id);
            var skin = prefab.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
            var bones = skin.bones.Select(bone => bone.name).Distinct().OrderBy(name => name).ToArray();
            var triangles = Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                .Sum(index => (int)skin.sharedMesh.GetIndexCount(index) / 3);
            if (!bones.SequenceEqual(input.bones.OrderBy(name => name)) || triangles != expected.triangles
                || prefab.GetComponentInChildren<Collider>(true))
                throw new InvalidOperationException($"天澜 LOD{lod} 的骨架、面数或通路碰撞不符。");
            var byName = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().ToLookup(clip => clip.name);
            var clips = input.moves.Select(move =>
            {
                var clip = byName[move.id].Single();
                if (Mathf.Abs(clip.length - move.endSeconds) > .0001f)
                    throw new InvalidOperationException($"天澜 {move.id} 动作的末关键帧与清单不符。");
                return clip;
            }).ToArray();
            actor.levels[lod] = new S4LandmarkTianlan.Level { sha256 = expected.sha256, triangles = triangles,
                prefab = prefab, clips = clips };
        }

        var target = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
        target.name = "内庭施术示意靶";
        target.transform.SetParent(parent, false);
        target.transform.position = Support(input.target) + Vector3.up * .99f;
        target.transform.localScale = new Vector3(.86f, .99f, .86f);
        UnityEngine.Object.DestroyImmediate(target.GetComponent<Collider>());
        var sensor = target.AddComponent<BoxCollider>();
        sensor.center = Vector3.up * .22f;
        sensor.size = new Vector3(1.18f, 2.65f, 1.16f);
        sensor.isTrigger = true;
        actor.target = sensor;
        actor.targetSurface = target.GetComponent<Renderer>();
        actor.targetSurface.sharedMaterial = Surface("Tianlan practice target", new Color(.27f, .32f, .34f));
        actor.particles = TianlanMaterial("Tianlan particles", "Tianlan/Stage Particles", Color.white);
        actor.ghost = TianlanMaterial("Tianlan mist reflection", "Universal Render Pipeline/Unlit",
            new Color(.54f, .74f, .79f, .27f), true);
        actor.arc = TianlanMaterial("Tianlan lightning marker", "Universal Render Pipeline/Unlit",
            new Color(.43f, .74f, 1f));
        return actor;
    }

    static Transform AnchorNode(string name, Transform parent, Vector3 world)
    {
        var node = new GameObject(name).transform;
        node.SetParent(parent, false);
        node.position = world;
        return node;
    }

    static Material TianlanMaterial(string name, string shaderName, Color color, bool transparent = false)
    {
        var shader = Shader.Find(shaderName);
        if (!shader)
            throw new InvalidOperationException($"缺少天澜地图材质 {shaderName}。");
        var result = new Material(shader);
        if (result.HasProperty("_BaseColor"))
            result.SetColor("_BaseColor", color);
        if (transparent)
        {
            result.SetFloat("_Surface", 1);
            result.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
            result.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
            result.SetFloat("_ZWrite", 0);
            result.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
            result.SetOverrideTag("RenderType", "Transparent");
            result.renderQueue = (int)RenderQueue.Transparent;
        }
        AssetDatabase.CreateAsset(result, $"{Root}/Generated/{name}.mat");
        return result;
    }
}

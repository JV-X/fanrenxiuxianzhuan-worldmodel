using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static partial class S4LandmarkLab
{
    [Serializable]
    sealed class GoldSwarmInput
    {
        public string site, scope, sourceRecord;
        public GoldSwarmInputs.Level[] levels;
    }

    static S4LandmarkGoldSwarm CreateGoldSwarm(GoldSwarmInput input, S4LandmarkCombined.Tile site)
    {
        if (input.site != "ice-fire-trial" || input.sourceRecord != "gold-insect-swarm-shape-ep105"
            || string.IsNullOrEmpty(input.scope) || input.levels is not { Length: 3 })
            throw new InvalidOperationException("噬金虫需使用第 105 集三档交付和冰火道石庭试玩来源。");

        var node = new GameObject("Ice and fire trial swarm encounter");
        node.transform.SetParent(site.root.transform, false);
        // 沿既有石庭入口往内走 11 米，正前方保留 5.6 米供虫群起飞。
        node.transform.position = site.entrance + Vector3.back * 11f;
        Physics.SyncTransforms();
        Vector3 Support(Vector3 at)
        {
            if (!Physics.Raycast(at + Vector3.up * 3f, Vector3.down, out var hit, 6f, 1 << SolidLayer)
                || !hit.collider.transform.IsChildOf(site.root.transform))
                throw new InvalidOperationException("噬金虫接近点或虫群原点未落在冰火道石庭地面。");
            return hit.point;
        }

        node.transform.position = Support(node.transform.position);
        var origin = new GameObject("Gold swarm animation origin").transform;
        origin.SetParent(node.transform, false);
        origin.position = Support(node.transform.position + Vector3.back * 5.6f);
        var encounter = node.AddComponent<S4LandmarkGoldSwarm>();
        encounter.origin = origin;
        encounter.scope = input.scope;
        encounter.levels = new S4LandmarkGoldSwarm.Level[3];
        for (var lod = 0; lod < input.levels.Length; lod++)
        {
            var expected = input.levels[lod];
            var id = $"gold-swarm-lod{lod}";
            using var digest = SHA256.Create();
            if (expected.path != $"{Root}/Imports/{id}.glb" || expected.lod != lod || expected.count != 54 - 18 * lod
                || BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes(expected.path))).Replace("-", "")
                    .ToLowerInvariant() != expected.sha256)
                throw new InvalidOperationException($"合体噬金虫 LOD{lod} 与原交付指纹不一致。");

            var model = (GameObject)PrefabUtility.InstantiatePrefab(Load(id), origin);
            if (model.GetComponentInChildren<Collider>(true))
                throw new InvalidOperationException("试玩虫群应沿原曲线飞行，保持道路可通行。");
            var animator = model.GetComponentInChildren<Animator>(true);
            if (animator)
                animator.enabled = false;
            var clips = AssetDatabase.LoadAllAssetsAtPath(expected.path).OfType<AnimationClip>().ToArray();
            if (clips.Length != 2 || clips.Any(clip => Mathf.Abs(clip.length - S4LandmarkGoldSwarm.ClipSeconds) > .005f))
                throw new InvalidOperationException($"合体噬金虫 LOD{lod} 两段原动作缺失。");
            encounter.levels[lod] = new S4LandmarkGoldSwarm.Level
            {
                instance = model, source = expected,
                gather = clips.Single(clip => clip.name == "gather"),
                dash = clips.Single(clip => clip.name == "dash")
            };
            model.SetActive(false);
        }

        var shader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkGoldSwarmDust.shader");
        if (!shader)
            throw new InvalidOperationException("合体场缺少原噬金虫亮尘着色器。");
        encounter.dustMaterial = new Material(shader);
        AssetDatabase.CreateAsset(encounter.dustMaterial, $"{Root}/Generated/GoldSwarmDust.mat");
        return encounter;
    }
}

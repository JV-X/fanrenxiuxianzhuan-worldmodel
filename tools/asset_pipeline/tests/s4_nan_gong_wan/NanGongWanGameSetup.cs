using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

public static class NanGongWanGameSetup
{
    public static SkinnedMeshRenderer[] PhysicsParts(Transform model, SkinnedMeshRenderer[] parts, Animator animator,
        bool studioP2)
    {
        var dress = parts.Single(part => part.name == NanGongWanSkirtClearance.DressName);
        var boots = parts.Where(part => part.name.StartsWith(NanGongWanSkirtClearance.BootPrefix,
            StringComparison.Ordinal)).ToArray();
        var leggings = parts.Where(part => part.name.StartsWith(NanGongWanSkirtClearance.LeggingPrefix,
            StringComparison.Ordinal)).ToArray();
        var accessory = parts.Single(part => part.name == "NanGongWan_HeadAccessories");
        string[] pbrMaps = { "baseColorTexture", "metallicRoughnessTexture", "normalTexture" };
        if (boots.Length != 2 || leggings.Length != 2 || dress.sharedMaterials.Length != 1 ||
            pbrMaps.Any(map => !dress.sharedMaterial.HasProperty(map) || !dress.sharedMaterial.GetTexture(map)))
            throw new InvalidDataException("南宫婉缺少独立双靴、内裤或主服装 PBR。");
        if (studioP2)
        {
            var textures = pbrMaps.Select(dress.sharedMaterial.GetTexture).ToArray();
            if (textures.Any(texture => texture.width != 4096 || texture.height != 4096))
                throw new InvalidDataException("南宫婉 P2 彩版从 Unity 回读的 PBR 贴图未全达 4096。");
        }
        else
        {
            var collar = parts.Single(part => part.name == "NanGongWan_StandingCollar");
            string[] contained = { "Chest", "Neck", "Spine" };
            int[] collarBoneIds = contained.Select(name => Array.FindIndex(collar.bones, bone => bone.name == name)).ToArray();
            if (collarBoneIds.Any(id => id < 0) || collar.sharedMesh.boneWeights.Any(weight =>
                !collarBoneIds.Contains(weight.boneIndex0) ||
                weight.weight1 > 0 && !collarBoneIds.Contains(weight.boneIndex1) ||
                weight.weight2 > 0 && !collarBoneIds.Contains(weight.boneIndex2) ||
                weight.weight3 > 0 && !collarBoneIds.Contains(weight.boneIndex3)))
                throw new InvalidDataException("立领、银边与绣线没有使用胸颈蒙皮。");
        }
        var head = animator.GetBoneTransform(HumanBodyBones.Head);
        int slot = Array.IndexOf(accessory.bones, head);
        if (slot == -1 || accessory.sharedMesh.boneWeights.Any(weight => weight.boneIndex0 != slot || weight.weight0 < .9999f))
            throw new InvalidDataException("眼睑或银饰没有随头骨。");

        // 裙摆不能充当整个骨盆的刚体。碰撞保留实际着装的躯干、臂袖和头部，
        // 下肢使用内裤与双靴，摆布独立处理地面接触。
        var source = dress.sharedMesh;
        var vertices = source.vertices;
        var weights = source.boneWeights;
        var toModel = model.worldToLocalMatrix * dress.localToWorldMatrix;
        int[] indices = Enumerable.Range(0, vertices.Length)
            .Where(index => toModel.MultiplyPoint3x4(vertices[index]).y >= .865f).ToArray();
        var mesh = new Mesh
        {
            name = "NanGongWan fitted torso samples",
            vertices = indices.Select(index => vertices[index]).ToArray(),
            boneWeights = indices.Select(index => weights[index]).ToArray(),
            bindposes = source.bindposes,
            triangles = Array.Empty<int>()
        };
        mesh.RecalculateBounds();
        const string path = "Assets/Game/PhysicsTorso.asset";
        AssetDatabase.DeleteAsset(path);
        AssetDatabase.CreateAsset(mesh, path);
        var node = new GameObject("NanGongWan fitted torso");
        node.transform.SetParent(dress.transform, false);
        var sample = node.AddComponent<SkinnedMeshRenderer>();
        sample.sharedMesh = mesh;
        sample.bones = dress.bones;
        sample.rootBone = dress.rootBone;
        sample.updateWhenOffscreen = true;
        sample.enabled = false;
        return boots.Concat(leggings).Append(sample).ToArray();
    }
}

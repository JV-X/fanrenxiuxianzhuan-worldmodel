using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class ZiLingRigCheck
{
    const string Source = "Assets/Character/ZiLingRigged.glb";
    const string AvatarAsset = "Assets/Character/ZiLingAvatar.asset";

    [Serializable]
    sealed class Receipt
    {
        public string sourceSha256, unity;
        public int mappedBones, skins, anchors, movingVeilParts, streamerBones, weightedStreamerBones;
        public float anchorRelativeDriftM, maximumVeilRelativeDriftM, maximumVeilTravelM;
        public float maximumStreamerSegmentM;
        public bool passed;
    }

    public static void Run()
    {
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(Source);
        if (!prefab) throw new InvalidOperationException("未找到紫灵蒙皮 GLB");
        var root = new GameObject("ZiLingAvatarRoot");
        PrefabUtility.InstantiatePrefab(prefab, root.transform);
        var animator = S0HumanoidPose.EnsureAvatar(root.transform, AvatarAsset);
        if (!animator || !animator.avatar || !animator.avatar.isValid)
            throw new InvalidOperationException("未生成有效紫灵人形 Avatar");
        var head = animator.GetBoneTransform(HumanBodyBones.Head);
        var anchors = root.GetComponentsInChildren<Transform>().Where(node => node.name.StartsWith("VeilMount_", StringComparison.Ordinal)).ToArray();
        var skins = root.GetComponentsInChildren<SkinnedMeshRenderer>();
        var bones = root.GetComponentsInChildren<Transform>().ToDictionary(node => node.name);
        using var hash = SHA256.Create();
        using var contents = File.OpenRead(Source);
        var report = new Receipt
        {
            unity = Application.unityVersion,
            sourceSha256 = string.Concat(hash.ComputeHash(contents).Select(value => value.ToString("x2"))),
            mappedBones = Enumerable.Range(0, (int)HumanBodyBones.LastBone).Count(bone => animator.GetBoneTransform((HumanBodyBones)bone)),
            skins = skins.Length,
            anchors = anchors.Count(anchor => anchor.IsChildOf(head)),
            streamerBones = bones.Keys.Count(name => name.StartsWith("Left_Streamer_", StringComparison.Ordinal) ||
                name.StartsWith("Right_Streamer_", StringComparison.Ordinal) ||
                name.StartsWith("Left_Ribbon_", StringComparison.Ordinal) ||
                name.StartsWith("Right_Ribbon_", StringComparison.Ordinal))
        };
        foreach (var side in new[] { "Left_Streamer", "Right_Streamer", "Left_Ribbon", "Right_Ribbon" })
            for (var index = 0; index < 8; index++)
            {
                var bone = bones[$"{side}_{index}"];
                if (index > 0 && bone.parent.name != $"{side}_{index - 1}")
                    throw new InvalidOperationException("紫灵披帛柔顺骨链断开");
                if (index > 0)
                    report.maximumStreamerSegmentM = Mathf.Max(report.maximumStreamerSegmentM,
                        Vector3.Distance(bone.position, bone.parent.position));
            }
        foreach (var skin in skins.Where(part => part.name is "ZiLingP2_02" or "ZiLingP2_03"))
        {
            var used = new bool[skin.bones.Length];
            foreach (var weight in skin.sharedMesh.boneWeights)
            {
                used[weight.boneIndex0] |= weight.weight0 > .05f && skin.bones[weight.boneIndex0].name.Contains("Streamer_");
                used[weight.boneIndex1] |= weight.weight1 > .05f && skin.bones[weight.boneIndex1].name.Contains("Streamer_");
                used[weight.boneIndex2] |= weight.weight2 > .05f && skin.bones[weight.boneIndex2].name.Contains("Streamer_");
                used[weight.boneIndex3] |= weight.weight3 > .05f && skin.bones[weight.boneIndex3].name.Contains("Streamer_");
            }
            report.weightedStreamerBones += used.Count(value => value);
        }
        var veil = skins.Where(skin => skin.name.StartsWith("ZiLing_Veil_", StringComparison.Ordinal)).ToArray();
        var mesh = new Mesh();
        var oldHeadRotation = head.rotation;
        var bindPose = veil.Select(Positions).ToArray();
        var anchorPose = anchors.Select(anchor => head.InverseTransformPoint(anchor.position)).ToArray();
        try
        {
            head.rotation = Quaternion.AngleAxis(24f, Vector3.up) * oldHeadRotation;
            report.anchorRelativeDriftM = anchors.Select((anchor, i) =>
                Vector3.Distance(head.InverseTransformPoint(anchor.position), anchorPose[i])).Max();
            for (int part = 0; part < veil.Length; part++)
            {
                var oldToWorld = Matrix4x4.TRS(head.position, oldHeadRotation, head.lossyScale);
                var newToWorld = head.localToWorldMatrix;
                var posed = Positions(veil[part]);
                var travel = 0f;
                for (int index = 0; index < posed.Length; index++)
                {
                    report.maximumVeilRelativeDriftM = Mathf.Max(report.maximumVeilRelativeDriftM,
                        Vector3.Distance(posed[index], bindPose[part][index]));
                    travel = Mathf.Max(travel, Vector3.Distance(oldToWorld.MultiplyPoint3x4(bindPose[part][index]),
                        newToWorld.MultiplyPoint3x4(posed[index])));
                }
                report.maximumVeilTravelM = Mathf.Max(report.maximumVeilTravelM, travel);
                if (travel > .005f) report.movingVeilParts++;
            }
        }
        finally
        {
            head.rotation = oldHeadRotation;
            UnityEngine.Object.DestroyImmediate(mesh);
        }
        report.passed = report.mappedBones == 21 && report.skins == 64 && report.anchors == 3 &&
            report.streamerBones == 32 && report.weightedStreamerBones >= 10 && report.maximumStreamerSegmentM < .31f &&
            report.movingVeilParts == 6 && report.anchorRelativeDriftM < .00001f &&
            report.maximumVeilRelativeDriftM < .00001f;
        var arguments = Environment.GetCommandLineArgs();
        var output = Array.IndexOf(arguments, "-s4RigReport");
        File.WriteAllText(arguments[output + 1], JsonUtility.ToJson(report, true));
        if (!report.passed) throw new InvalidOperationException("紫灵人形骨架或头骨转动后的面纱跟随不符");

        Vector3[] Positions(SkinnedMeshRenderer skin)
        {
            skin.BakeMesh(mesh);
            var headFromSkin = head.worldToLocalMatrix * skin.transform.localToWorldMatrix;
            return mesh.vertices.Select(headFromSkin.MultiplyPoint3x4).ToArray();
        }
    }
}

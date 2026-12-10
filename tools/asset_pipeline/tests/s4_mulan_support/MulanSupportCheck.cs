using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static class MulanSupportCheck
{
    const string Model = "Assets/Character/Actor.glb";

    [Serializable]
    sealed class Report
    {
        public string sourceSha256, unity;
        public int mappedBones, skinnedParts, mappedPbrParts, leftSole, rightSole;
        public float maximumChestDetailDriftM, maximumWeightError, heightM;
        public string[] chestDetails;
        public bool passed;
    }

    public static void Check()
    {
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(Model);
        if (!prefab) throw new InvalidOperationException("慕兰配角 GLB 导入失败");
        var root = new GameObject("Mulan support import");
        PrefabUtility.InstantiatePrefab(prefab, root.transform);
        var actor = S0HumanoidPose.EnsureAvatar(root.transform, "Assets/Character/Avatar.asset");
        if (!actor || !actor.avatar || !actor.avatar.isHuman || !actor.avatar.isValid)
            throw new InvalidOperationException("慕兰配角人形 Avatar 无效");
        var chest = actor.GetBoneTransform(HumanBodyBones.Chest);
        var skins = root.GetComponentsInChildren<SkinnedMeshRenderer>();
        var body = skins.Single(mesh => mesh.name.EndsWith("_Body", StringComparison.Ordinal));
        var details = skins.Where(mesh => mesh != body).ToArray();
        using var read = File.OpenRead(Model);
        using var sha = SHA256.Create();
        var report = new Report
        {
            unity = Application.unityVersion,
            sourceSha256 = string.Concat(sha.ComputeHash(read).Select(value => value.ToString("x2"))),
            mappedBones = Enumerable.Range(0, (int)HumanBodyBones.LastBone)
                .Count(bone => actor.GetBoneTransform((HumanBodyBones)bone)),
            skinnedParts = skins.Length,
            mappedPbrParts = skins.Count(skin => new[] { "baseColorTexture", "normalTexture", "metallicRoughnessTexture" }
                .All(key => skin.sharedMaterial.HasProperty(key) && skin.sharedMaterial.GetTexture(key))),
            chestDetails = details.Select(detail => detail.name).OrderBy(name => name).ToArray()
        };
        var scratch = new Mesh();
        var rotation = chest.rotation;
        try
        {
            body.BakeMesh(scratch);
            var coords = scratch.vertices.Select(body.transform.TransformPoint).ToArray();
            var bottom = coords.Min(point => point.y);
            report.heightM = coords.Max(point => point.y) - bottom;
            for (var index = 0; index < coords.Length; index++)
            {
                var weight = body.sharedMesh.boneWeights[index];
                var name = body.bones[weight.boneIndex0].name;
                if (coords[index].y < bottom + .05f && (name.EndsWith("_Foot") || name.EndsWith("_Toes")))
                {
                    if (name.StartsWith("Left_")) report.leftSole++;
                    else if (name.StartsWith("Right_")) report.rightSole++;
                }
            }
            foreach (var skin in skins)
                foreach (var weight in skin.sharedMesh.boneWeights)
                    report.maximumWeightError = Mathf.Max(report.maximumWeightError,
                        Mathf.Abs(weight.weight0 + weight.weight1 + weight.weight2 + weight.weight3 - 1));
            var rest = details.Select(ChestPositions).ToArray();
            chest.rotation = Quaternion.AngleAxis(24, Vector3.up) * rotation;
            for (var part = 0; part < details.Length; part++)
            {
                var moved = ChestPositions(details[part]);
                for (var index = 0; index < moved.Length; index++)
                    report.maximumChestDetailDriftM = Mathf.Max(report.maximumChestDetailDriftM,
                        Vector3.Distance(moved[index], rest[part][index]));
            }
        }
        finally
        {
            chest.rotation = rotation;
            UnityEngine.Object.DestroyImmediate(scratch);
            UnityEngine.Object.DestroyImmediate(root);
        }

        report.passed = report.mappedBones == 21 && report.skinnedParts == 3 && report.mappedPbrParts == 3 &&
            report.maximumWeightError < .001f && report.maximumChestDetailDriftM < .00001f &&
            report.leftSole >= 30 && report.rightSole >= 30 && report.heightM is >= 1.77f and <= 1.86f;
        var args = Environment.GetCommandLineArgs();
        var output = Array.IndexOf(args, "-mulanSupportReport");
        File.WriteAllText(args[output + 1], JsonUtility.ToJson(report, true));
        if (!report.passed) throw new InvalidOperationException("慕兰配角蒙皮、鞋底或肩部挂件检查失败");

        Vector3[] ChestPositions(SkinnedMeshRenderer skin)
        {
            skin.BakeMesh(scratch);
            var matrix = chest.worldToLocalMatrix * skin.transform.localToWorldMatrix;
            return scratch.vertices.Select(matrix.MultiplyPoint3x4).ToArray();
        }
    }
}

using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

public static class SecondaryHumanoidCheck
{
    [Serializable]
    sealed class Result
    {
        public string level, sha256;
        public int humanoidBones, skinnedParts, triangles, materialsWithUnchangedSize, leftSole, rightSole;
        public float bottomM, heightM, maximumWeightError;
        public bool validHumanoid, rightPalm, backSocketBone, passed;
    }

    [Serializable]
    sealed class Receipt
    {
        public string unity;
        public Result[] levels;
        public bool passed;
    }

    public static void Check()
    {
        Directory.CreateDirectory("Assets/Game");
        AssetDatabase.Refresh();
        var levels = Enumerable.Range(0, 3).Select(CheckLevel).ToArray();
        var args = Environment.GetCommandLineArgs();
        var output = args[Array.IndexOf(args, "-secondaryHumanoidReceipt") + 1];
        var receipt = new Receipt {
            unity = Application.unityVersion, levels = levels,
            passed = levels.All(level => level.passed)
                && levels[0].triangles > levels[1].triangles && levels[1].triangles > levels[2].triangles,
        };
        File.WriteAllText(output, JsonUtility.ToJson(receipt, true) + "\n");
        if (!receipt.passed)
            throw new InvalidOperationException("次级人形三档 Unity 导入未通过。");
    }

    static Result CheckLevel(int index)
    {
        var level = $"LOD{index}";
        var path = index == 0 ? "Assets/Character/Actor.glb" : $"Assets/Character/{level}.glb";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (!prefab) throw new InvalidOperationException($"Unity 无法导入 {level}。");
        var root = new GameObject("Secondary humanoid import");
        var scratch = new Mesh();
        try
        {
            PrefabUtility.InstantiatePrefab(prefab, root.transform);
            var animator = S0HumanoidPose.EnsureAvatar(root.transform, $"Assets/Game/{level}-avatar.asset");
            var skins = root.GetComponentsInChildren<SkinnedMeshRenderer>();
            var result = new Result {
                level = level, sha256 = YuanYinGameCheck.Digest(path), skinnedParts = skins.Length,
                validHumanoid = animator && animator.avatar.isHuman && animator.avatar.isValid,
                triangles = skins.Sum(skin => (int)(skin.sharedMesh.GetIndexCount(0) / 3)),
                materialsWithUnchangedSize = skins.Count(skin => skin.sharedMaterials.All(HasBaseColor)),
            };
            if (result.validHumanoid)
            {
                result.humanoidBones = Enumerable.Range(0, (int)HumanBodyBones.LastBone)
                    .Count(bone => animator.GetBoneTransform((HumanBodyBones)bone));
                result.rightPalm = animator.GetBoneTransform(HumanBodyBones.RightHand);
                result.backSocketBone = animator.GetBoneTransform(HumanBodyBones.Chest);
            }
            var allBottom = float.PositiveInfinity;
            var allTop = float.NegativeInfinity;
            foreach (var skin in skins)
            {
                skin.BakeMesh(scratch);
                var points = scratch.vertices;
                var weights = skin.sharedMesh.boneWeights;
                for (var i = 0; i < points.Length; i++)
                {
                    var weight = weights[i];
                    var height = skin.transform.TransformPoint(points[i]).y;
                    allBottom = Mathf.Min(allBottom, height);
                    allTop = Mathf.Max(allTop, height);
                    result.maximumWeightError = Mathf.Max(result.maximumWeightError,
                        Mathf.Abs(1 - weight.weight0 - weight.weight1 - weight.weight2 - weight.weight3));
                    if (weight.weight0 < .5f || height >= .05f) continue;
                    var bone = skin.bones[weight.boneIndex0].name;
                    if (bone is "Left_Foot" or "Left_Toes") result.leftSole++;
                    if (bone is "Right_Foot" or "Right_Toes") result.rightSole++;
                }
            }
            result.heightM = allTop - allBottom;
            result.bottomM = allBottom;
            result.passed = result.validHumanoid && result.humanoidBones == 21
                && result.rightPalm && result.backSocketBone && result.skinnedParts > 0
                && result.triangles > 0 && result.materialsWithUnchangedSize == result.skinnedParts
                && result.leftSole >= 14 && result.rightSole >= 14
                && Mathf.Abs(result.bottomM) <= .02f && result.heightM is >= 1.77f and <= 1.86f
                && result.maximumWeightError <= .001f;
            return result;
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(scratch);
            UnityEngine.Object.DestroyImmediate(root);
        }
    }

    static bool HasBaseColor(Material material)
    {
        if (!material) return false;
        foreach (var name in new[] { "baseColorTexture", "_BaseMap", "_MainTex" })
        {
            if (material.HasProperty(name) && material.GetTexture(name) is Texture texture
                && texture.width == 4096 && texture.height == 4096)
                return true;
        }
        return false;
    }
}

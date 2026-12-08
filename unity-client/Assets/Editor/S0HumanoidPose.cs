using System;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEngine;

public static class S0HumanoidPose
{
    public static void AlignArms(Transform root, IReadOnlyDictionary<string, Transform> byHuman)
    {
        AlignSide("Left");
        AlignSide("Right");

        void AlignSide(string side)
        {
            if (!byHuman.TryGetValue(side + "UpperArm", out var upper) ||
                !byHuman.TryGetValue(side + "LowerArm", out var lower))
                return;

            var sign = Vector3.Dot(lower.position - upper.position, root.right) >= 0f ? 1f : -1f;
            var outward = root.right * sign;
            AlignBoneVector(upper, lower, outward);
            if (byHuman.TryGetValue(side + "Hand", out var hand))
                AlignBoneVector(lower, hand, outward);
        }
    }

    static void AlignBoneVector(Transform bone, Transform child, Vector3 direction)
    {
        var current = child.position - bone.position;
        if (current.sqrMagnitude < 1e-6f || direction.sqrMagnitude < 1e-6f)
            return;
        bone.rotation = Quaternion.FromToRotation(current.normalized, direction.normalized) * bone.rotation;
    }

    static readonly string[] HumanBoneNames = HumanTrait.BoneName;

    public static Animator EnsureAvatar(Transform model, string avatarPath)
    {
        if (!model)
            return null;
        var animator = model.GetComponentsInChildren<Animator>()
            .FirstOrDefault(candidate => candidate.avatar && candidate.avatar.isHuman && candidate.avatar.isValid);
        if (animator)
            return animator;

        var root = model.GetChild(0);
        var transforms = root.GetComponentsInChildren<Transform>();
        var savedPose = transforms.Select(bone => (bone.localPosition, bone.localRotation, bone.localScale)).ToArray();
        var humanBones = new List<HumanBone>();
        var byHuman = new Dictionary<string, Transform>(StringComparer.Ordinal);
        for (var i = 0; i < HumanBoneNames.Length; i++)
        {
            var label = HumanBoneNames[i];
            var expected = NormalizeBoneName(label);
            var match = transforms.FirstOrDefault(bone => NormalizeBoneName(bone.name) == expected);
            if (!match && label == "Hips")
                match = transforms.FirstOrDefault(bone => NormalizeBoneName(bone.name) == "pelvis");
            if (match)
            {
                humanBones.Add(new HumanBone { boneName = match.name, humanName = label, limit = new HumanLimit { useDefaultValues = true } });
                byHuman[label] = match;
            }
            else if (HumanTrait.RequiredBone(i))
                return null;
        }

        // 韩立建模静态姿态为双臂下垂约 49° 的 A-Pose；Unity Humanoid 构建 Avatar 要求骨架参考姿态为标准 T-Pose。
        // 生成 Avatar 时拉平双臂，随即还原 A-Pose，避免重定向动作内扣穿入躯干。
        Avatar avatar = null;
        try
        {
            AlignArms(root, byHuman);
            var skeleton = transforms.Select(bone => new SkeletonBone {
                name = bone.name, position = bone.localPosition, rotation = bone.localRotation, scale = bone.localScale
            }).ToArray();

            var desc = new HumanDescription {
                human = humanBones.ToArray(), skeleton = skeleton, armStretch = .05f, legStretch = .05f,
                upperArmTwist = .35f, lowerArmTwist = .35f, upperLegTwist = .5f, lowerLegTwist = .5f,
                feetSpacing = 0, hasTranslationDoF = false
            };
            avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, desc);
        }
        finally
        {
            for (var i = 0; i < transforms.Length; i++)
            {
                transforms[i].SetLocalPositionAndRotation(savedPose[i].localPosition, savedPose[i].localRotation);
                transforms[i].localScale = savedPose[i].localScale;
            }
        }
        if (!avatar || !avatar.isValid || !avatar.isHuman)
        {
            if (avatar)
                UnityEngine.Object.DestroyImmediate(avatar);
            return null;
        }

        AssetDatabase.DeleteAsset(avatarPath);
        avatar.name = "HanLi";
        AssetDatabase.CreateAsset(avatar, avatarPath);
        animator = root.GetComponent<Animator>();
        if (!animator)
            animator = root.gameObject.AddComponent<Animator>();
        animator.avatar = avatar;
        animator.applyRootMotion = false;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        return animator;
    }

    static string NormalizeBoneName(string label)
    {
        var normalized = new string(label.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
        const string mixamo = "mixamorig";
        return normalized.StartsWith(mixamo, StringComparison.Ordinal) ? normalized[mixamo.Length..] : normalized;
    }

}

using System.Collections.Generic;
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
}

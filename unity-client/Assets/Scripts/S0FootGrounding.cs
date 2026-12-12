using System;
using System.Linq;
using UnityEngine;

public sealed class S0FootGrounding
{
    const float TargetClearance = .008f;
    const float SupportWindow = .045f;
    const float MaxLiftSpeed = .48f;
    const float MaxWalkLift = .24f;
    const float MaxJumpLift = .04f;

    readonly Transform actor;
    readonly Collider floor;
    readonly Transform leftThigh;
    readonly Transform leftKnee;
    readonly Transform leftFoot;
    readonly Transform rightThigh;
    readonly Transform rightKnee;
    readonly Transform rightFoot;
    readonly S0ShoeIk leftIk;
    readonly S0ShoeIk rightIk;
    readonly float leftSoleOffset;
    readonly float rightSoleOffset;
    readonly float baseY;
    float currentLift;

    S0FootGrounding(Transform actor, Animator animator, Collider floor, float leftOffset, float rightOffset)
    {
        this.actor = actor;
        this.floor = floor;
        leftThigh = animator.GetBoneTransform(HumanBodyBones.LeftUpperLeg);
        leftKnee = animator.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
        leftFoot = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
        rightThigh = animator.GetBoneTransform(HumanBodyBones.RightUpperLeg);
        rightKnee = animator.GetBoneTransform(HumanBodyBones.RightLowerLeg);
        rightFoot = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        leftIk = new S0ShoeIk(animator, HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot);
        rightIk = new S0ShoeIk(animator, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot);
        leftSoleOffset = leftOffset;
        rightSoleOffset = rightOffset;
        baseY = actor.position.y;
    }

    public static S0FootGrounding Prepare(Transform actor, Animator animator, Collider floor)
    {
        if (!actor || !animator || !animator.avatar || !animator.avatar.isHuman)
            return null;
        var leftFoot = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
        var rightFoot = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        if (!leftFoot || !rightFoot)
            return null;
        var (leftOffset, rightOffset) = MeasureSoleOffsets(actor, animator, leftFoot, rightFoot);
        return new S0FootGrounding(actor, animator, floor, leftOffset, rightOffset);
    }

    public static bool IsGroundMovementClip(string name)
    {
        if (string.IsNullOrEmpty(name))
            return false;
        var normalized = new string(name.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
        return normalized.Contains("walk") || normalized.Contains("run") || normalized.Contains("jump");
    }

    public static bool IsJumpClip(string name)
    {
        if (string.IsNullOrEmpty(name))
            return false;
        var normalized = new string(name.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
        return normalized.Contains("jump");
    }

    public void Apply(float deltaTime, bool isJump)
    {
        if (!actor || !leftFoot || !rightFoot)
            return;
        var dt = Mathf.Clamp(deltaTime, .001f, .05f);
        var pos = actor.position;
        if (!isJump)
        {
            pos.y = baseY;
            actor.position = pos;
        }
        else if (currentLift != 0f)
        {
            pos.y -= currentLift;
            actor.position = pos;
        }

        if (!TrySampleSoleClearance(leftFoot.position, leftSoleOffset, out var leftClearance) ||
            !TrySampleSoleClearance(rightFoot.position, rightSoleOffset, out var rightClearance))
            return;

        var lowest = Mathf.Min(leftClearance, rightClearance);
        var targetLift = isJump
            ? (lowest < SupportWindow ? Mathf.Clamp(-lowest - .016f, 0f, MaxJumpLift) : 0f)
            : Mathf.Clamp(TargetClearance - lowest, -.05f, MaxWalkLift);

        var leftLocked = leftClearance < SupportWindow && leftClearance <= rightClearance + .025f;
        var rightLocked = rightClearance < SupportWindow && rightClearance <= leftClearance + .025f;
        if (!isJump)
        {
            if (leftLocked)
                targetLift = LimitLift(targetLift, leftThigh, leftKnee, leftFoot, TargetClearance - leftClearance);
            if (rightLocked)
                targetLift = LimitLift(targetLift, rightThigh, rightKnee, rightFoot, TargetClearance - rightClearance);
        }

        var step = MaxLiftSpeed * dt;
        currentLift = Mathf.MoveTowards(currentLift, targetLift, step);
        pos = actor.position;
        pos.y += currentLift;
        actor.position = pos;

        if (leftLocked && TrySampleSoleClearance(leftFoot.position, leftSoleOffset, out var leftAfter))
            leftIk.Place(Vector3.up * Mathf.Clamp(TargetClearance - leftAfter, -.16f, .18f));
        if (rightLocked && TrySampleSoleClearance(rightFoot.position, rightSoleOffset, out var rightAfter))
            rightIk.Place(Vector3.up * Mathf.Clamp(TargetClearance - rightAfter, -.16f, .18f));
    }

    public void Restore()
    {
        if (actor)
        {
            var pos = actor.position;
            pos.y = baseY;
            actor.position = pos;
        }
        currentLift = 0f;
    }

    bool TrySampleSoleClearance(Vector3 anklePosition, float soleOffset, out float clearance)
    {
        var ray = new Ray(anklePosition + Vector3.up * 2f, Vector3.down);
        if (floor && floor.Raycast(ray, out var hit, 4f))
        {
            clearance = anklePosition.y - soleOffset - hit.point.y;
            return true;
        }
        if (Physics.Raycast(ray, out hit, 4f, 1 << 0, QueryTriggerInteraction.Ignore))
        {
            clearance = anklePosition.y - soleOffset - hit.point.y;
            return true;
        }
        clearance = 0f;
        return false;
    }

    static float LimitLift(float requested, Transform thigh, Transform knee, Transform foot, float footDeltaY)
    {
        if (!thigh || !knee || !foot)
            return requested;
        var reach = Vector3.Distance(thigh.position, knee.position) + Vector3.Distance(knee.position, foot.position);
        var target = foot.position + Vector3.up * footDeltaY;
        var horizontal = Vector3.ProjectOnPlane(thigh.position - target, Vector3.up).sqrMagnitude;
        var vertical = Mathf.Sqrt(Mathf.Max(0f, (reach - .003f) * (reach - .003f) - horizontal));
        return Mathf.Min(requested, Mathf.Max(-.05f, target.y - thigh.position.y + vertical));
    }

    internal static (float left, float right) MeasureSoleOffsets(Transform actor, Animator animator, Transform leftFoot, Transform rightFoot)
    {
        var leftMinY = float.PositiveInfinity;
        var rightMinY = float.PositiveInfinity;
        var leftToe = animator.GetBoneTransform(HumanBodyBones.LeftToes);
        var rightToe = animator.GetBoneTransform(HumanBodyBones.RightToes);
        var scratch = new Mesh();
        try
        {
            foreach (var skin in actor.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (!skin.sharedMesh || !skin.sharedMesh.isReadable)
                    continue;
                skin.BakeMesh(scratch);
                var vertices = scratch.vertices;
                var bones = skin.bones;
                var toWorld = skin.localToWorldMatrix;
                var weights = skin.sharedMesh.GetAllBoneWeights();
                var counts = skin.sharedMesh.GetBonesPerVertex();
                var cursor = 0;
                for (var index = 0; index < counts.Length; index++)
                {
                    var leftW = 0f;
                    var rightW = 0f;
                    for (var k = 0; k < counts[index]; k++, cursor++)
                    {
                        var entry = weights[cursor];
                        if (entry.boneIndex >= bones.Length)
                            continue;
                        var bone = bones[entry.boneIndex];
                        if (bone == leftFoot || leftToe && bone == leftToe)
                            leftW += entry.weight;
                        if (bone == rightFoot || rightToe && bone == rightToe)
                            rightW += entry.weight;
                    }
                    if (index >= vertices.Length || Mathf.Max(leftW, rightW) < .65f)
                        continue;
                    var y = toWorld.MultiplyPoint3x4(vertices[index]).y;
                    if (leftW >= rightW)
                        leftMinY = Mathf.Min(leftMinY, y);
                    else
                        rightMinY = Mathf.Min(rightMinY, y);
                }
            }
        }
        finally
        {
            if (Application.isPlaying) UnityEngine.Object.Destroy(scratch);
            else UnityEngine.Object.DestroyImmediate(scratch);
        }
        var leftOffset = float.IsFinite(leftMinY) ? Mathf.Clamp(leftFoot.position.y - leftMinY, .02f, .18f) : .075f;
        var rightOffset = float.IsFinite(rightMinY) ? Mathf.Clamp(rightFoot.position.y - rightMinY, .02f, .18f) : .075f;
        return (leftOffset, rightOffset);
    }
}

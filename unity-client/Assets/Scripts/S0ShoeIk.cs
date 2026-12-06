using UnityEngine;

public readonly struct S0ShoeIk
{
    const float Tiny = .0001f;
    readonly Transform thigh;
    readonly Transform shin;
    readonly Transform ankle;

    public S0ShoeIk(Animator animator, HumanBodyBones upper, HumanBodyBones lower, HumanBodyBones foot)
    {
        thigh = animator.GetBoneTransform(upper);
        shin = animator.GetBoneTransform(lower);
        ankle = animator.GetBoneTransform(foot);
    }

    public void Place(Vector3 shift)
    {
        if (!thigh || !shin || !ankle || shift.sqrMagnitude < Tiny * Tiny)
            return;
        var hipPosition = thigh.position;
        var knee = shin.position;
        var heel = ankle.position;
        var footRotation = ankle.rotation;
        var upperLength = Vector3.Distance(hipPosition, knee);
        var lowerLength = Vector3.Distance(knee, heel);
        var target = heel + shift;
        var towards = (target - hipPosition).normalized;
        if (towards == Vector3.zero)
            return;
        var reach = Mathf.Clamp(Vector3.Distance(target, hipPosition),
            Mathf.Abs(upperLength - lowerLength) + Tiny, upperLength + lowerLength - Tiny);
        var bend = Vector3.ProjectOnPlane(knee - hipPosition, towards).normalized;
        if (bend == Vector3.zero)
            bend = Vector3.ProjectOnPlane(thigh.forward, towards).normalized;
        var kneeAlong = (upperLength * upperLength - lowerLength * lowerLength + reach * reach) / (2f * reach);
        var kneeSide = Mathf.Sqrt(Mathf.Max(0f, upperLength * upperLength - kneeAlong * kneeAlong));
        var desiredKnee = hipPosition + towards * kneeAlong + bend * kneeSide;
        var desiredHeel = hipPosition + towards * reach;

        thigh.rotation = Quaternion.FromToRotation(knee - hipPosition, desiredKnee - hipPosition) * thigh.rotation;
        shin.rotation = Quaternion.FromToRotation(ankle.position - shin.position, desiredHeel - shin.position) * shin.rotation;
        ankle.rotation = footRotation;
    }
}

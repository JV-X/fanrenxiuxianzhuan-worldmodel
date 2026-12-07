using UnityEngine;

public sealed class CrowdSlopeGrounding
{
    const float Clearance = .008f;
    const float ContactWindow = .065f;
    readonly Transform actor;
    readonly Collider ground;
    readonly CrowdClothProbe.FootSamples soles;
    readonly S0ShoeIk leftIk;
    readonly S0ShoeIk rightIk;

    public CrowdSlopeGrounding(Transform actor, Animator animator, Collider ground, CrowdClothProbe.FootSamples soles)
    {
        this.actor = actor;
        this.ground = ground;
        this.soles = soles;
        leftIk = new S0ShoeIk(animator, HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot);
        rightIk = new S0ShoeIk(animator, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot);
    }

    public float Apply(bool jumping)
    {
        var (left, right, _) = soles.Measure(ground);
        var lowest = Mathf.Min(left, right);
        if (jumping && lowest >= ContactWindow)
            return 0;

        // 走跑在当前坡高上微调髋高。跳跃保留源动画的离地方向和高度，只补腾起及落地时的侵入。
        var lift = jumping ? Mathf.Clamp(-lowest, 0, .04f) : Mathf.Clamp(-lowest * .32f, -.055f, .045f);
        actor.position += Vector3.up * lift;
        var supportHeight = lowest + ContactWindow;
        Place(leftIk, left, lift, supportHeight, jumping);
        Place(rightIk, right, lift, supportHeight, jumping);

        // 趾骨也参与蒙皮。用实际烘焙过的鞋底检查求解余量，保留摆动脚与地面的原始间距。
        (left, right, _) = soles.Measure(ground);
        var remainder = Mathf.Clamp(Clearance - Mathf.Min(left, right), 0, .09f);
        actor.position += Vector3.up * remainder;
        return lift + remainder;
    }

    static void Place(S0ShoeIk leg, float height, float lift, float supportHeight, bool jumping)
    {
        var shift = Clearance - height - lift;
        if (shift > 0 || !jumping && height <= supportHeight)
            leg.Place(Vector3.up * Mathf.Clamp(shift, -.13f, .19f));
    }
}

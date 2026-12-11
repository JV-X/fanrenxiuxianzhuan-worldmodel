using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

public sealed class LiFeiyuFallDrape : IDisposable
{
    public const string RobeName = "LiFeiyu_RobeBody";
    const float Waist = 1.057f;
    const float MidHem = .281f;

    readonly SkinnedMeshRenderer source;
    readonly Transform hips, leftKnee, rightKnee, leftHeel, rightHeel;
    readonly Matrix4x4 restHips;
    readonly Mesh pose = new();
    readonly Mesh posedRobe;
    readonly GameObject display;
    readonly Vector3[] rest, previous;
    readonly List<Vector3> points = new();
    readonly List<Vector3> normals = new();
    readonly List<Vector3> bakedNormals = new();
    readonly List<Vector4> tangents = new();
    readonly float[] blend;
    Vector3 previousSide;
    float seconds;

    public Mesh Visible => display.activeSelf ? posedRobe : null;
    public float MaxCorrectionM { get; private set; }
    public float MaxFrameMotionM { get; private set; }
    public float HemHeightM { get; private set; }

    public LiFeiyuFallDrape(Transform actor, Animator animator, SkinnedMeshRenderer robe)
    {
        source = robe;
        hips = animator.GetBoneTransform(HumanBodyBones.Hips);
        leftKnee = animator.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
        rightKnee = animator.GetBoneTransform(HumanBodyBones.RightLowerLeg);
        leftHeel = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
        rightHeel = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        restHips = actor.worldToLocalMatrix * hips.localToWorldMatrix;
        source.BakeMesh(pose);
        var toActor = actor.worldToLocalMatrix * source.localToWorldMatrix;
        rest = pose.vertices;
        previous = new Vector3[rest.Length];
        blend = new float[rest.Length];
        for (var i = 0; i < rest.Length; i++)
        {
            rest[i] = toActor.MultiplyPoint3x4(rest[i]);
            // 袖口与前襟高度接近，靠横向位置保护袖口和手。
            float sleeve = Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.189f, .245f, Mathf.Abs(rest[i].x)));
            float hands = sleeve * Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.815f, .895f, rest[i].y));
            blend[i] = (1 - hands) * Mathf.SmoothStep(1, 0, Mathf.InverseLerp(.802f, Waist, rest[i].y));
        }
        posedRobe = Object.Instantiate(robe.sharedMesh);
        posedRobe.MarkDynamic();
        display = new GameObject("LiFeiyu fallen robe");
        display.transform.SetParent(robe.transform, false);
        display.AddComponent<MeshFilter>().sharedMesh = posedRobe;
        display.AddComponent<MeshRenderer>().sharedMaterials = robe.sharedMaterials;
        display.SetActive(false);
    }

    public void Apply(float floor, float dt)
    {
        source.BakeMesh(pose);
        pose.GetVertices(points);
        var toWorld = source.localToWorldMatrix;
        var toLocal = toWorld.inverse;
        var knee = (leftKnee.position + rightKnee.position) * .5f;
        var heel = (leftHeel.position + rightHeel.position) * .5f;
        var posedActor = hips.localToWorldMatrix * restHips.inverse;
        var down = (heel - hips.position).normalized;
        var bentSide = Vector3.ProjectOnPlane(posedActor.MultiplyVector(Vector3.right), down).normalized;
        var fallFlat = Mathf.SmoothStep(1, 0, Mathf.InverseLerp(.23f, .78f, Mathf.Abs(down.y)));
        var floorSide = Vector3.Cross(Vector3.up, down).normalized;
        if (Vector3.Dot(floorSide, bentSide) < 0) floorSide = -floorSide;
        var side = Vector3.Slerp(bentSide, floorSide, fallFlat).normalized;
        if (seconds > 0)
        {
            var last = Vector3.ProjectOnPlane(previousSide, down).normalized;
            if (last.sqrMagnitude > .5f)
                side = Vector3.RotateTowards(last, side, 7.5f * dt, 0).normalized;
        }
        previousSide = side;
        var forward = Vector3.Cross(down, side).normalized;
        var kneeWidth = rightKnee.position - leftKnee.position;
        var heelWidth = rightHeel.position - leftHeel.position;
        var settle = Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.08f, .42f, seconds)) * fallFlat;
        MaxCorrectionM = MaxFrameMotionM = HemHeightM = 0;
        for (var i = 0; i < rest.Length; i++)
        {
            var baked = toWorld.MultiplyPoint3x4(points[i]);
            var target = baked;
            if (blend[i] > 0)
            {
                var t = Mathf.Clamp01((Waist - rest[i].y) / (Waist - MidHem));
                // 袍片止于胫骨中部，保留原来分开的侧下摆和中央衣片。
                var center = t < .61f ? Vector3.Lerp(hips.position, knee, t / .61f)
                    : Vector3.Lerp(knee, heel, .58f * (t - .61f) / .39f);
                var spread = t < .61f ? Vector3.Lerp(side * .23f, kneeWidth, t / .61f)
                    : Vector3.Lerp(kneeWidth, heelWidth, .58f * (t - .61f) / .39f);
                var width = Mathf.Max(1, (.12f + .5f * Mathf.Abs(Vector3.Dot(side, spread))) / .220f);
                var around = rest[i].z - Mathf.Lerp(.052f, -.012f, t);
                var free = rest[i].x * width;
                var depth = .32f * around;
                var settled = center + side * free + forward * depth;
                // 上侧衣面略过裤腿，下侧衣面贴地。保留两者原来的前后关系。
                float facingUp = Mathf.Clamp01(Mathf.Sign(around) * forward.y);
                float overLeg = Mathf.SmoothStep(1, 0, Mathf.InverseLerp(.14f, .26f, Mathf.Abs(free)));
                float roof = center.y + (.048f + .5f * Mathf.Abs(spread.y)) * overLeg;
                settled.y = Mathf.Lerp(settled.y, Mathf.Max(roof, settled.y), facingUp);
                var desired = Vector3.Lerp(baked, settled, settle * blend[i]);
                if (seconds > 0)
                    target = Vector3.MoveTowards(previous[i], desired, dt * 3.35f);
            }
            target.y = Mathf.Max(floor + .002f, target.y);
            MaxCorrectionM = Mathf.Max(MaxCorrectionM, Vector3.Distance(baked, target));
            if (blend[i] > .8f)
            {
                HemHeightM = Mathf.Max(HemHeightM, target.y - floor);
                if (seconds > 0)
                    MaxFrameMotionM = Mathf.Max(MaxFrameMotionM, Vector3.Distance(previous[i], target));
            }
            previous[i] = target;
            points[i] = toLocal.MultiplyPoint3x4(target);
        }
        seconds += dt;
        posedRobe.SetVertices(points);
        posedRobe.RecalculateNormals();
        posedRobe.GetNormals(normals);
        pose.GetNormals(bakedNormals);
        for (var i = 0; i < normals.Count; i++)
            normals[i] = Vector3.Slerp(bakedNormals[i], normals[i], blend[i] * settle);
        posedRobe.SetNormals(normals);
        pose.GetTangents(tangents);
        if (tangents.Count == rest.Length) posedRobe.SetTangents(tangents);
        posedRobe.RecalculateBounds();
        source.enabled = false;
        display.SetActive(true);
    }

    public void Restore()
    {
        display.SetActive(false);
        source.enabled = true;
        seconds = 0;
        previousSide = Vector3.zero;
    }

    public void Dispose()
    {
        Restore();
        Object.Destroy(display);
        Object.Destroy(posedRobe);
        Object.Destroy(pose);
    }
}

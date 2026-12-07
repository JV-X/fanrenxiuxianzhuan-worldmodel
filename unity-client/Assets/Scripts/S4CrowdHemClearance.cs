using System;
using System.Collections.Generic;
using UnityEngine;

public sealed class S4CrowdHemClearance : MonoBehaviour
{
    [SerializeField] Animator body;
    [SerializeField] SkinnedMeshRenderer robe;

    const float Clearance = .003f;
    readonly Transform[] chain = new Transform[6];
    readonly Segment[] capsule = new Segment[4];
    Transform[] bones;
    Matrix4x4[] bindPoses;
    Matrix4x4[] skinMatrices;
    Mesh source;
    Mesh working;
    Vector3[] rest;
    Vector3[] posed;
    Sample[] samples;
    float legRadius;
    bool dirty;

    readonly struct Sample
    {
        public readonly int index;
        public readonly bool left;
        public readonly BoneWeight weights;
        public readonly Vector3 localOutward;

        public Sample(int index, bool left, BoneWeight weights, Vector3 localOutward)
        {
            this.index = index;
            this.left = left;
            this.weights = weights;
            this.localOutward = localOutward;
        }
    }

    readonly struct Segment
    {
        readonly Vector3 start;
        readonly Vector3 axis;
        readonly float reciprocal;
        readonly float radius;

        public Segment(Vector3 start, Vector3 end, float radius)
        {
            this.start = start;
            axis = end - start;
            reciprocal = 1 / Mathf.Max(axis.sqrMagnitude, 1e-8f);
            this.radius = radius;
        }

        public Vector3 Nearest(Vector3 point) => start + axis * Mathf.Clamp01(Vector3.Dot(point - start, axis) * reciprocal);

        public Vector3 Resolve(Vector3 point, Vector3 fallback)
        {
            var center = Nearest(point);
            var normal = point - center;
            var target = radius + Clearance;
            if (normal.sqrMagnitude >= target * target)
                return point;

            var direction = normal.normalized;
            if (normal.sqrMagnitude < .000025f)
                direction = Vector3.ProjectOnPlane(fallback, axis).normalized;
            if (direction.sqrMagnitude < .1f)
                direction = Vector3.Cross(axis, Vector3.forward).normalized;
            return center + direction * target;
        }
    }

    public int CorrectedVertices { get; private set; }
    public float MaximumDisplacement { get; private set; }

    static float LegRadius(Animator animator)
    {
        var width = Vector3.Distance(animator.GetBoneTransform(HumanBodyBones.LeftUpperArm).position,
            animator.GetBoneTransform(HumanBodyBones.RightUpperArm).position);
        return Mathf.Clamp(width * .137f, .042f, .061f);
    }

    public void Configure(Animator animator, SkinnedMeshRenderer renderer)
    {
        body = animator;
        robe = renderer;
    }

    bool Initialize()
    {
        if (working)
            return true;
        if (!body || !robe || !robe.sharedMesh || !body.isHuman)
            return false;
        chain[0] = body.GetBoneTransform(HumanBodyBones.LeftUpperLeg);
        chain[1] = body.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
        chain[2] = body.GetBoneTransform(HumanBodyBones.LeftFoot);
        chain[3] = body.GetBoneTransform(HumanBodyBones.RightUpperLeg);
        chain[4] = body.GetBoneTransform(HumanBodyBones.RightLowerLeg);
        chain[5] = body.GetBoneTransform(HumanBodyBones.RightFoot);
        legRadius = LegRadius(body);
        UpdateSegments();
        source = robe.sharedMesh;
        rest = source.vertices;
        posed = (Vector3[])rest.Clone();
        bones = robe.bones;
        bindPoses = source.bindposes;
        skinMatrices = new Matrix4x4[bones.Length];
        UpdateMatrices();

        var weights = source.boneWeights;
        var hip = body.GetBoneTransform(HumanBodyBones.Hips).position;
        var known = new List<Sample>();
        for (var index = 0; index < rest.Length; index++)
        {
            var weight = weights[index];
            var left = WeightOn(weight, chain[0], chain[1]);
            var right = WeightOn(weight, chain[3], chain[4]);
            if (Mathf.Max(left, right) <= .5f)
                continue;
            var world = Blend(weight).MultiplyPoint3x4(rest[index]);
            if (world.y >= hip.y - .045f)
                continue;

            var isLeft = left > right;
            var offset = isLeft ? 0 : 2;
            var upper = capsule[offset].Nearest(world);
            var lower = capsule[offset + 1].Nearest(world);
            var radial = world - ((world - upper).sqrMagnitude < (world - lower).sqrMagnitude ? upper : lower);
            var localOutward = bones[weight.boneIndex0].InverseTransformDirection(radial.normalized);
            known.Add(new Sample(index, isLeft, weight, localOutward));
        }
        samples = known.ToArray();
        working = Instantiate(source);
        working.name = $"{source.name} / hem clearance";
        working.MarkDynamic();
        robe.sharedMesh = working;
        return true;
    }

    public void Prepare() => Initialize();

    void LateUpdate()
    {
        if (!body || !body.isActiveAndEnabled)
        {
            RestoreMesh();
            return;
        }
        if (robe && robe.isVisible)
            Correct();
    }

    public void Correct()
    {
        if (!Initialize())
            return;
        UpdateSegments();
        UpdateMatrices();
        CorrectedVertices = 0;
        MaximumDisplacement = 0f;

        foreach (var sample in samples)
        {
            var matrix = Blend(sample.weights);
            var initial = matrix.MultiplyPoint3x4(rest[sample.index]);
            var point = initial;
            var outward = bones[sample.weights.boneIndex0].TransformDirection(sample.localOutward);
            var start = sample.left ? 0 : 2;
            // 交叉步与收膝时两条腿会同时靠近侧袍，交替处理四个腿段。
            for (var pass = 0; pass < 4; pass++)
            {
                var previous = point;
                for (var step = 0; step < 4; step++)
                    point = capsule[(start + step) % 4].Resolve(point, outward);
                if ((point - previous).sqrMagnitude < 1e-8f)
                    break;
            }
            var delta = (point - initial).magnitude;
            posed[sample.index] = delta > .0001f ? matrix.inverse.MultiplyPoint3x4(point) : rest[sample.index];
            if (delta <= .0001f)
                continue;
            CorrectedVertices++;
            MaximumDisplacement = Mathf.Max(MaximumDisplacement, delta);
        }

        if (dirty || CorrectedVertices > 0)
            working.SetVertices(posed, 0, posed.Length, UnityEngine.Rendering.MeshUpdateFlags.DontRecalculateBounds);
        dirty = CorrectedVertices > 0;
    }

    public void RestoreMesh()
    {
        if (!dirty)
            return;
        Array.Copy(rest, posed, rest.Length);
        working.SetVertices(posed, 0, posed.Length, UnityEngine.Rendering.MeshUpdateFlags.DontRecalculateBounds);
        dirty = false;
    }

    void OnDisable() => RestoreMesh();

    void OnDestroy()
    {
        if (!working)
            return;
        if (robe && robe.sharedMesh == working)
            robe.sharedMesh = source;
        if (Application.isPlaying)
            Destroy(working);
        else
            DestroyImmediate(working);
    }

    void UpdateSegments()
    {
        capsule[0] = new Segment(chain[0].position, chain[1].position, legRadius);
        capsule[1] = new Segment(chain[1].position, chain[2].position, legRadius * .75f);
        capsule[2] = new Segment(chain[3].position, chain[4].position, legRadius);
        capsule[3] = new Segment(chain[4].position, chain[5].position, legRadius * .75f);
    }

    void UpdateMatrices()
    {
        for (var index = 0; index < bones.Length; index++)
            skinMatrices[index] = bones[index].localToWorldMatrix * bindPoses[index];
    }

    float WeightOn(BoneWeight weight, Transform upper, Transform lower)
    {
        return Side(weight.boneIndex0, weight.weight0) + Side(weight.boneIndex1, weight.weight1) +
            Side(weight.boneIndex2, weight.weight2) + Side(weight.boneIndex3, weight.weight3);

        float Side(int index, float amount) => bones[index] == upper || bones[index] == lower ? amount : 0f;
    }

    Matrix4x4 Blend(BoneWeight weight)
    {
        var a = skinMatrices[weight.boneIndex0];
        var b = skinMatrices[weight.boneIndex1];
        var c = skinMatrices[weight.boneIndex2];
        var d = skinMatrices[weight.boneIndex3];
        return new Matrix4x4(Column(0), Column(1), Column(2), Column(3));

        Vector4 Column(int index) => a.GetColumn(index) * weight.weight0 + b.GetColumn(index) * weight.weight1 +
            c.GetColumn(index) * weight.weight2 + d.GetColumn(index) * weight.weight3;
    }
}

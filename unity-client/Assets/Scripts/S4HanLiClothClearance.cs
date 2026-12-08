using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

[DefaultExecutionOrder(150)]
public sealed class S4HanLiClothClearance : MonoBehaviour
{
    public const float DepthThreshold = .015f;
    const int ExtraSampleLimit = 8;

    [SerializeField] Animator body;
    [SerializeField] SkinnedMeshRenderer skin;
    [SerializeField] bool applyClearance = true;
    [SerializeField] bool selectClothFromLimbWeights;
    [SerializeField, Min(0)] float displacementLimit;

    enum Region { Hem, Sleeve }

    [Serializable]
    public sealed class Contact
    {
        public int hemPoints;
        public int sleevePoints;
        public int hemInside;
        public int sleeveInside;
        public float maxHemDepth;
        public float maxSleeveDepth;
        public float maxHemAbsoluteDepth;
        public float maxSleeveAbsoluteDepth;
        public int hemIndex = -1;
        public int sleeveIndex = -1;
        public string hemProxy;
        public string sleeveProxy;
    }

    readonly struct Sample
    {
        public readonly int index;
        public readonly Region region;
        public readonly BoneWeight weights;
        public readonly Vector3 localOutward;
        public readonly Vector4 restDepth;
        public readonly float influence;

        public Sample(int index, Region region, BoneWeight weights, Vector3 localOutward, Vector4 restDepth, float influence)
        {
            this.index = index;
            this.region = region;
            this.weights = weights;
            this.localOutward = localOutward;
            this.restDepth = restDepth;
            this.influence = influence;
        }
    }

    readonly struct Capsule
    {
        public readonly string name;
        readonly Vector3 start;
        readonly Vector3 axis;
        readonly float inverseLengthSquared;
        readonly float radius;

        public Capsule(string name, Vector3 start, Vector3 end, float radius)
        {
            this.name = name;
            this.start = start;
            axis = end - start;
            inverseLengthSquared = 1f / Mathf.Max(axis.sqrMagnitude, 1e-8f);
            this.radius = radius;
        }

        public Vector3 Nearest(Vector3 point) => start + axis * Mathf.Clamp01(Vector3.Dot(point - start, axis) * inverseLengthSquared);
        public float Depth(Vector3 point) => radius - Vector3.Distance(point, Nearest(point));

        public Vector3 Resolve(Vector3 point, Vector3 fallback, float referenceDepth)
        {
            var center = Nearest(point);
            var direction = point - center;
            var target = Mathf.Max(0f, radius - referenceDepth - .003f);
            if (direction.sqrMagnitude >= target * target)
                return point;
            if (direction.sqrMagnitude < .000025f)
                direction = Vector3.ProjectOnPlane(fallback, axis);
            if (direction.sqrMagnitude < 1e-8f)
                direction = Vector3.Cross(axis, Vector3.forward);
            return center + direction.normalized * target;
        }
    }

    readonly Capsule[] legCapsules = new Capsule[4];
    readonly Capsule[] torsoCapsules = new Capsule[2];
    Transform[] bones;
    Transform[] bodyBones;
    Mesh source;
    Mesh corrected;
    Matrix4x4[] inverseBind;
    Matrix4x4[] boneMatrices;
    Vector3[] rest;
    Vector3[] targets;
    Sample[] samples;
    float scale;
    bool dirty;

    public int CorrectedVertices { get; private set; }
    public float MaxDisplacement { get; private set; }

    public void Configure(Animator animator, SkinnedMeshRenderer renderer, bool enabled)
    {
        body = animator;
        skin = renderer;
        applyClearance = enabled;
        Initialize();
    }

    public void ConfigureLimbWeightedRobe(Animator animator, SkinnedMeshRenderer renderer)
    {
        selectClothFromLimbWeights = true;
        displacementLimit = .055f;
        Configure(animator, renderer, true);
    }

    void Awake()
    {
        if (body && skin)
            Initialize();
    }

    void Initialize()
    {
        if (source)
            return;
        source = skin.sharedMesh;
        rest = source.vertices;
        targets = (Vector3[])rest.Clone();
        bones = skin.bones;
        inverseBind = source.bindposes;
        boneMatrices = new Matrix4x4[bones.Length];
        bodyBones = new[] { HumanBodyBones.Hips, HumanBodyBones.Spine, HumanBodyBones.Chest,
            HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot,
            HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot,
            HumanBodyBones.LeftUpperArm, HumanBodyBones.RightUpperArm }
            .Select(body.GetBoneTransform).ToArray();
        if (bodyBones.Any(bone => !bone))
            throw new InvalidOperationException("韩立宽袍测量缺少人形骨骼。");
        scale = Mathf.Clamp(Vector3.Distance(bodyBones[9].position, bodyBones[10].position) / .37f, .8f, 1.25f);
        UpdatePose();
        var weights = source.boneWeights;
        var cloth = new List<Sample>();
        for (var index = 0; index < weights.Length; index++)
        {
            var weight = weights[index];
            var hem = Weight(weight, "hem_");
            var sleeve = Weight(weight, "sleeve_");
            if (selectClothFromLimbWeights)
            {
                hem = Weight(weight, "Left_UpperLeg") + Weight(weight, "Right_UpperLeg")
                    + Weight(weight, "Left_LowerLeg") + Weight(weight, "Right_LowerLeg");
                sleeve = Weight(weight, "Left_Sleeve") + Weight(weight, "Right_Sleeve")
                    + Weight(weight, "Left_LowerArm") * .75f + Weight(weight, "Right_LowerArm") * .75f;
            }
            var classified = Mathf.Max(hem, sleeve);
            if (classified < .23f)
                continue;
            var region = hem > sleeve ? Region.Hem : Region.Sleeve;
            var world = Blend(weight).MultiplyPoint3x4(rest[index]);
            var influence = selectClothFromLimbWeights ? Mathf.SmoothStep(0f, 1f, (classified - .23f) / .52f) : 1f;
            var proxies = Proxies(region);
            var nearest = proxies[0].Nearest(world);
            var referenceDepth = Vector4.zero;
            referenceDepth[0] = Mathf.Max(0f, proxies[0].Depth(world));
            for (var part = 1; part < proxies.Length; part++)
            {
                referenceDepth[part] = Mathf.Max(0f, proxies[part].Depth(world));
                var candidate = proxies[part].Nearest(world);
                if ((candidate - world).sqrMagnitude < (nearest - world).sqrMagnitude)
                    nearest = candidate;
            }
            var radial = bones[weight.boneIndex0].InverseTransformDirection((world - nearest).normalized);
            cloth.Add(new Sample(index, region, weight, radial, referenceDepth, influence));
        }
        if (cloth.Count(sample => sample.region == Region.Hem) < 100 ||
            cloth.Count(sample => sample.region == Region.Sleeve) < 100)
            throw new InvalidOperationException("宽袍的衣摆或衣袖蒙皮取样不足。");
        samples = cloth.ToArray();
    }

    void LateUpdate()
    {
        if (!body || !body.isActiveAndEnabled || !skin || !skin.isVisible)
        {
            RestoreMesh();
            return;
        }
        Correct();
    }

    public void Correct()
    {
        if (!applyClearance)
            return;
        Initialize();
        UpdatePose();
        CorrectedVertices = 0;
        MaxDisplacement = 0f;
        foreach (var sample in samples)
        {
            var matrix = Blend(sample.weights);
            var initial = matrix.MultiplyPoint3x4(rest[sample.index]);
            var current = initial;
            var fallback = bones[sample.weights.boneIndex0].TransformDirection(sample.localOutward);
            var proxies = Proxies(sample.region);
            for (var pass = 0; pass < 4; pass++)
            {
                var previous = current;
                for (var part = 0; part < proxies.Length; part++)
                    current = proxies[part].Resolve(current, fallback, sample.restDepth[part]);
                if ((previous - current).sqrMagnitude < 1e-8f)
                    break;
            }
            var displacement = (current - initial) * sample.influence;
            if (displacementLimit > 0)
                displacement = Vector3.ClampMagnitude(displacement, displacementLimit);
            current = initial + displacement;
            var travel = displacement.magnitude;
            targets[sample.index] = travel <= .0001f ? rest[sample.index] : matrix.inverse.MultiplyPoint3x4(current);
            if (travel > .0001f)
            {
                MaxDisplacement = Mathf.Max(MaxDisplacement, travel);
                CorrectedVertices++;
            }
        }
        if (CorrectedVertices > 0 && !corrected)
        {
            corrected = Instantiate(source);
            corrected.MarkDynamic();
            skin.sharedMesh = corrected;
        }
        if (dirty || CorrectedVertices > 0)
            corrected.SetVertices(targets, 0, targets.Length, UnityEngine.Rendering.MeshUpdateFlags.DontRecalculateBounds);
        dirty = CorrectedVertices > 0;
    }

    public Contact Measure(Mesh baked)
    {
        Initialize();
        UpdatePose();
        var result = new Contact();
        skin.BakeMesh(baked);
        var points = baked.vertices;
        foreach (var sample in samples)
        {
            var point = skin.transform.TransformPoint(points[sample.index]);
            var depth = 0f;
            var absolute = 0f;
            var proxy = "";
            var capsules = Proxies(sample.region);
            for (var part = 0; part < capsules.Length; part++)
            {
                var absoluteDepth = capsules[part].Depth(point);
                absolute = Mathf.Max(absolute, absoluteDepth);
                var value = absoluteDepth - sample.restDepth[part];
                if (value <= depth)
                    continue;
                depth = value;
                proxy = capsules[part].name;
            }
            if (sample.region == Region.Hem)
            {
                result.hemPoints++;
                result.maxHemAbsoluteDepth = Mathf.Max(result.maxHemAbsoluteDepth, absolute);
                if (depth > DepthThreshold)
                    result.hemInside++;
                if (depth > result.maxHemDepth)
                    (result.maxHemDepth, result.hemIndex, result.hemProxy) = (depth, sample.index, proxy);
            }
            else
            {
                result.sleevePoints++;
                result.maxSleeveAbsoluteDepth = Mathf.Max(result.maxSleeveAbsoluteDepth, absolute);
                if (depth > DepthThreshold)
                    result.sleeveInside++;
                if (depth > result.maxSleeveDepth)
                    (result.maxSleeveDepth, result.sleeveIndex, result.sleeveProxy) = (depth, sample.index, proxy);
            }
        }
        return result;
    }

    public (Vector3 point, string bone) Identify(int index)
    {
        var sample = samples.First(value => value.index == index);
        return (rest[index], bones[sample.weights.boneIndex0].name);
    }

    public static bool OverThreshold(Contact posed) => posed.hemInside > ExtraSampleLimit || posed.sleeveInside > ExtraSampleLimit;

    public void RestoreMesh()
    {
        if (!dirty)
            return;
        Array.Copy(rest, targets, rest.Length);
        corrected.SetVertices(rest, 0, rest.Length, UnityEngine.Rendering.MeshUpdateFlags.DontRecalculateBounds);
        dirty = false;
    }

    void OnDisable() => RestoreMesh();

    void OnDestroy()
    {
        if (!corrected)
            return;
        if (skin && skin.sharedMesh == corrected)
            skin.sharedMesh = source;
        if (Application.isPlaying)
            Destroy(corrected);
        else
            DestroyImmediate(corrected);
    }

    Capsule[] Proxies(Region region) => region == Region.Hem ? legCapsules : torsoCapsules;

    void UpdatePose()
    {
        legCapsules[0] = CapsuleBetween("左大腿", 3, 4, .077f);
        legCapsules[1] = CapsuleBetween("左小腿", 4, 5, .053f);
        legCapsules[2] = CapsuleBetween("右大腿", 6, 7, .077f);
        legCapsules[3] = CapsuleBetween("右小腿", 7, 8, .053f);
        torsoCapsules[0] = CapsuleBetween("髋腰", 0, 1, .081f);
        torsoCapsules[1] = CapsuleBetween("胸腹", 1, 2, .105f);
        for (var index = 0; index < bones.Length; index++)
            boneMatrices[index] = bones[index].localToWorldMatrix * inverseBind[index];

        Capsule CapsuleBetween(string name, int start, int end, float radius) =>
            new Capsule(name, bodyBones[start].position, bodyBones[end].position, radius * scale);
    }

    float Weight(BoneWeight weight, string prefix) =>
        Term(weight.boneIndex0, weight.weight0, prefix) + Term(weight.boneIndex1, weight.weight1, prefix) +
        Term(weight.boneIndex2, weight.weight2, prefix) + Term(weight.boneIndex3, weight.weight3, prefix);

    float Term(int index, float weight, string prefix) =>
        weight > 0 && bones[index].name.StartsWith(prefix, StringComparison.Ordinal) ? weight : 0f;

    Matrix4x4 Blend(BoneWeight weight)
    {
        var a = boneMatrices[weight.boneIndex0];
        var b = boneMatrices[weight.boneIndex1];
        var c = boneMatrices[weight.boneIndex2];
        var d = boneMatrices[weight.boneIndex3];
        return new Matrix4x4(Column(0), Column(1), Column(2), Column(3));

        Vector4 Column(int index) => a.GetColumn(index) * weight.weight0 + b.GetColumn(index) * weight.weight1 +
            c.GetColumn(index) * weight.weight2 + d.GetColumn(index) * weight.weight3;
    }
}

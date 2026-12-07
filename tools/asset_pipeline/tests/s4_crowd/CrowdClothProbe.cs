using System;
using System.Linq;
using UnityEngine;

public sealed class CrowdClothProbe
{
    const float SkinTolerance = .015f;
    const int MoreThanRest = 8;
    readonly SkinnedMeshRenderer robe;
    readonly Mesh scratch;
    readonly int[] sleeves;
    readonly (int index, HemSection section)[] hems;
    readonly Vector3[] restPoints;
    readonly string[] dominantBones;
    readonly Transform hip;
    readonly Transform spine;
    readonly Transform chest;
    readonly Transform leftHip;
    readonly Transform leftKnee;
    readonly Transform leftAnkle;
    readonly Transform rightHip;
    readonly Transform rightKnee;
    readonly Transform rightAnkle;
    readonly float torsoRadius;
    readonly float thighRadius;

    enum HemSection { Left, Right, Front, Back }

    [Serializable]
    public sealed class Counts
    {
        public int sleeveSamples;
        public int hemSamples;
        public int sleeveInside;
        public int hemInside;
        public int frontPanelInside;
        public int backPanelInside;
        public int sidePanelIntoOwnLeg;
        public int sidePanelIntoOtherLeg;
        public float deepestSleeveM;
        public float deepestHemM;
        public Vector3 deepestHemRestPoint;
        public string deepestHemBone;
        public int worstFrame;
        public float worstTime;
        public int overThresholdFrames;
        public int checkedFrames;

        public void Include(Counts row, Counts rest, int frame, float time)
        {
            checkedFrames++;
            if (Mathf.Max(row.deepestSleeveM, row.deepestHemM) > Mathf.Max(deepestSleeveM, deepestHemM))
            {
                worstFrame = frame;
                worstTime = time;
            }
            sleeveSamples = row.sleeveSamples;
            hemSamples = row.hemSamples;
            sleeveInside = Mathf.Max(sleeveInside, row.sleeveInside);
            hemInside = Mathf.Max(hemInside, row.hemInside);
            frontPanelInside = Mathf.Max(frontPanelInside, row.frontPanelInside);
            backPanelInside = Mathf.Max(backPanelInside, row.backPanelInside);
            sidePanelIntoOwnLeg = Mathf.Max(sidePanelIntoOwnLeg, row.sidePanelIntoOwnLeg);
            sidePanelIntoOtherLeg = Mathf.Max(sidePanelIntoOtherLeg, row.sidePanelIntoOtherLeg);
            deepestSleeveM = Mathf.Max(deepestSleeveM, row.deepestSleeveM);
            if (row.deepestHemM > deepestHemM)
            {
                deepestHemM = row.deepestHemM;
                deepestHemRestPoint = row.deepestHemRestPoint;
                deepestHemBone = row.deepestHemBone;
            }
            var sleeveLimit = Mathf.Max(MoreThanRest, Mathf.CeilToInt(row.sleeveSamples * .018f));
            var hemLimit = Mathf.Max(MoreThanRest, Mathf.CeilToInt(row.hemSamples * .018f));
            if (row.sleeveInside > rest.sleeveInside + sleeveLimit || row.hemInside > rest.hemInside + hemLimit)
                overThresholdFrames++;
        }
    }

    public CrowdClothProbe(Animator body, SkinnedMeshRenderer robe, Mesh scratch)
    {
        this.robe = robe;
        this.scratch = scratch;
        hip = body.GetBoneTransform(HumanBodyBones.Hips);
        spine = body.GetBoneTransform(HumanBodyBones.Spine);
        chest = body.GetBoneTransform(HumanBodyBones.Chest);
        leftHip = body.GetBoneTransform(HumanBodyBones.LeftUpperLeg);
        leftKnee = body.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
        leftAnkle = body.GetBoneTransform(HumanBodyBones.LeftFoot);
        rightHip = body.GetBoneTransform(HumanBodyBones.RightUpperLeg);
        rightKnee = body.GetBoneTransform(HumanBodyBones.RightLowerLeg);
        rightAnkle = body.GetBoneTransform(HumanBodyBones.RightFoot);
        var width = Vector3.Distance(body.GetBoneTransform(HumanBodyBones.LeftUpperArm).position,
            body.GetBoneTransform(HumanBodyBones.RightUpperArm).position);
        torsoRadius = Mathf.Clamp(width * .20f, .055f, .086f);
        thighRadius = Mathf.Clamp(width * .137f, .042f, .061f);
        restPoints = BakeWorld(robe, scratch);
        var weights = robe.sharedMesh.boneWeights;
        var bones = robe.bones;
        dominantBones = weights.Select(weight => bones[weight.boneIndex0].name).ToArray();
        var front = Vector3.ProjectOnPlane(body.GetBoneTransform(HumanBodyBones.LeftToes).position - leftAnkle.position,
            Vector3.up).normalized;
        var hemTop = hip.position.y - .045f;
        sleeves = Enumerable.Range(0, weights.Length).Where(index =>
            restPoints[index].y > spine.position.y && DistalArmWeight(weights[index], bones) >= .77f).ToArray();
        hems = Enumerable.Range(0, weights.Length).Where(index =>
            restPoints[index].y < hemTop && Weight(weights[index], bones, bone => bone.name == "RobeBack" ||
                bone == leftHip || bone == leftKnee || bone == rightHip || bone == rightKnee) >= .58f)
            .Select(index => (index, Section(index))).ToArray();
        if (sleeves.Length < 40 || hems.Length < 40)
            throw new InvalidOperationException("衣物取样不足，检查袍服网格与蒙皮命名");

        HemSection Section(int index)
        {
            var left = Weight(weights[index], bones, bone => bone == leftHip || bone == leftKnee);
            var right = Weight(weights[index], bones, bone => bone == rightHip || bone == rightKnee);
            if (left > .5f || right > .5f)
                return left > right ? HemSection.Left : HemSection.Right;
            return Vector3.Dot(restPoints[index] - hip.position, front) > 0 ? HemSection.Front : HemSection.Back;
        }
    }

    static float DistalArmWeight(BoneWeight item, Transform[] bones) =>
        Weight(item, bones, bone => bone.name.EndsWith("_LowerArm", StringComparison.Ordinal) ||
            bone.name.EndsWith("_Sleeve", StringComparison.Ordinal));

    static float Weight(BoneWeight item, Transform[] bones, Func<Transform, bool> matches)
    {
        return Term(item.boneIndex0, item.weight0) + Term(item.boneIndex1, item.weight1) +
            Term(item.boneIndex2, item.weight2) + Term(item.boneIndex3, item.weight3);

        float Term(int index, float weight) => weight > 0 && index < bones.Length &&
            bones[index] && matches(bones[index]) ? weight : 0;
    }

    public Counts Sample()
    {
        var points = BakeWorld(robe, scratch);
        var row = new Counts { sleeveSamples = sleeves.Length, hemSamples = hems.Length };
        // 探针只测衣物顶点进入人体内部代理的深度。接缝相邻和轻触不计作穿撞。
        foreach (var index in sleeves)
        {
            var point = points[index];
            var depth = Mathf.Max(Depth(point, hip.position, spine.position, torsoRadius * .90f),
                Depth(point, spine.position, chest.position + chest.up * .064f, torsoRadius));
            row.sleeveInside += depth > SkinTolerance ? 1 : 0;
            row.deepestSleeveM = Mathf.Max(row.deepestSleeveM, depth);
        }
        foreach (var (index, section) in hems)
        {
            var point = points[index];
            var leftDepth = Mathf.Max(
                Depth(point, leftHip.position, leftKnee.position, thighRadius),
                Depth(point, leftKnee.position, leftAnkle.position, thighRadius * .75f));
            var rightDepth = Mathf.Max(
                Depth(point, rightHip.position, rightKnee.position, thighRadius),
                Depth(point, rightKnee.position, rightAnkle.position, thighRadius * .75f));
            var depth = Mathf.Max(leftDepth, rightDepth);
            row.hemInside += depth > SkinTolerance ? 1 : 0;
            if (depth > row.deepestHemM)
            {
                row.deepestHemM = depth;
                row.deepestHemRestPoint = restPoints[index];
                row.deepestHemBone = dominantBones[index];
            }
            if (depth <= SkinTolerance)
                continue;
            if (section == HemSection.Front)
                row.frontPanelInside++;
            else if (section == HemSection.Back)
                row.backPanelInside++;
            else
            {
                var own = section == HemSection.Left ? leftDepth : rightDepth;
                var other = section == HemSection.Left ? rightDepth : leftDepth;
                row.sidePanelIntoOwnLeg += own > SkinTolerance ? 1 : 0;
                row.sidePanelIntoOtherLeg += other > SkinTolerance ? 1 : 0;
            }
        }
        return row;
    }

    static float Depth(Vector3 point, Vector3 start, Vector3 end, float radius)
    {
        var vector = end - start;
        var along = Mathf.Clamp01(Vector3.Dot(point - start, vector) / Mathf.Max(vector.sqrMagnitude, 1e-8f));
        return radius - Vector3.Distance(start + vector * along, point);
    }

    public static Vector3[] BakeWorld(SkinnedMeshRenderer renderer, Mesh scratch)
    {
        renderer.BakeMesh(scratch);
        var points = scratch.vertices;
        var matrix = renderer.localToWorldMatrix;
        for (var index = 0; index < points.Length; index++)
            points[index] = matrix.MultiplyPoint3x4(points[index]);
        return points;
    }

    public sealed class FootSamples
    {
        readonly SkinnedMeshRenderer skin;
        readonly Mesh scratch;
        readonly int[] left;
        readonly int[] right;
        readonly int[] leftBoot;
        readonly int[] rightBoot;
        readonly Transform leftFoot;
        readonly Transform rightFoot;
        public int leftCount => left.Length;
        public int rightCount => right.Length;

        public FootSamples(Animator body, SkinnedMeshRenderer skin, Mesh scratch)
        {
            this.skin = skin;
            this.scratch = scratch;
            var points = BakeWorld(skin, scratch);
            var weights = skin.sharedMesh.boneWeights;
            var bones = skin.bones;
            leftFoot = body.GetBoneTransform(HumanBodyBones.LeftFoot);
            var leftToe = body.GetBoneTransform(HumanBodyBones.LeftToes);
            rightFoot = body.GetBoneTransform(HumanBodyBones.RightFoot);
            var rightToe = body.GetBoneTransform(HumanBodyBones.RightToes);
            leftBoot = SelectBoot(leftFoot, leftToe);
            rightBoot = SelectBoot(rightFoot, rightToe);
            left = SelectSole(leftBoot);
            right = SelectSole(rightBoot);
            if (left.Length < 12 || right.Length < 12)
                throw new InvalidOperationException("左右鞋底样本过少");

            int[] SelectBoot(Transform foot, Transform toe) => Enumerable.Range(0, weights.Length).Where(index =>
                Weight(weights[index], bones, bone => bone == foot || bone == toe) >= .7f).ToArray();

            int[] SelectSole(int[] matched)
            {
                var bottom = matched.Min(index => points[index].y);
                return matched.Where(index => points[index].y <= bottom + .022f).ToArray();
            }
        }

        public Collider[] AddFallContacts(S0Ragdoll ragdoll)
        {
            var posed = BakeWorld(skin, scratch);
            var contacts = new[] { AddCapsule(leftFoot, leftBoot), AddCapsule(rightFoot, rightBoot) };
            Physics.SyncTransforms();
            Physics.IgnoreCollision(contacts[0], contacts[1]);
            foreach (var contact in contacts)
            foreach (var bodyShape in ragdoll.shapes)
                if (contact.attachedRigidbody != bodyShape.attachedRigidbody)
                    Physics.IgnoreCollision(contact, bodyShape);
            return contacts;

            CapsuleCollider AddCapsule(Transform foot, int[] indices)
            {
                if (!foot.GetComponentInParent<Rigidbody>())
                    throw new InvalidOperationException($"鞋底碰撞体缺少小腿刚体：{foot.name}");
                var bounds = new Bounds(foot.InverseTransformPoint(posed[indices[0]]), Vector3.zero);
                foreach (var index in indices)
                    bounds.Encapsulate(foot.InverseTransformPoint(posed[index]));
                var size = bounds.size;
                var axis = size.x > size.y ? (size.x > size.z ? 0 : 2) : (size.y > size.z ? 1 : 2);
                var capsule = foot.gameObject.AddComponent<CapsuleCollider>();
                capsule.center = bounds.center;
                capsule.direction = axis;
                capsule.radius = Mathf.Min(size[(axis + 1) % 3], size[(axis + 2) % 3]) * .5f;
                capsule.height = size[axis];
                return capsule;
            }
        }

        public (float left, float right, Vector3 leftAverage) Measure(Collider floor)
        {
            var posed = BakeWorld(skin, scratch);
            return (left.Min(index => Delta(index)), right.Min(index => Delta(index)),
                left.Aggregate(Vector3.zero, (sum, index) => sum + posed[index]) / left.Length);

            float Delta(int index) => posed[index].y - CrowdMotionCheck.GroundHeight(floor, posed[index]);
        }
    }
}

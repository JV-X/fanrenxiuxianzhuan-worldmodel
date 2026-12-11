using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

/// <summary>收束轻跳手势，并在受击倒地后将长袍铺回膝脚。</summary>
internal sealed class MulanSupportMotion : IDisposable
{
    readonly Animator animator;
    readonly Transform hips;
    readonly Transform[] legs;
    readonly Transform[] upperArms, forearms, hands;
    readonly SkinnedMeshRenderer body;
    readonly GameObject display;
    readonly Mesh visible, baked = new();
    readonly Vector3[] rest, shinLocal;
    readonly float[] robeWeight, shinWeight;
    readonly bool[] leftShin;
    readonly List<Vector3> moved = new();
    readonly float hem;
    const float Waist = 1.03f;
    readonly float pivot;
    readonly bool biShenShi;

    public int DrapeVertices { get; private set; }
    public float DrapeMinimum { get; private set; }
    public float MaximumUpperArmAngle { get; private set; }
    public float RawUpperArmAngle { get; private set; }
    public float FloorCorrection { get; private set; }
    public float RawBodyDepth { get; private set; }
    public Vector3 LowestRawPattern { get; private set; }
    public float LowestRawMask { get; private set; }

    public MulanSupportMotion(Animator animator, Transform facing, Transform[] legs, SkinnedMeshRenderer body)
    {
        this.animator = animator;
        this.legs = legs;
        this.body = body;
        hips = legs[0];
        biShenShi = body.name == "BiShenShi_Body";
        hem = biShenShi ? .238f : .137f;
        pivot = biShenShi ? -.018f : -.045f;
        upperArms = Bones(HumanBodyBones.LeftUpperArm, HumanBodyBones.RightUpperArm);
        forearms = Bones(HumanBodyBones.LeftLowerArm, HumanBodyBones.RightLowerArm);
        hands = Bones(HumanBodyBones.LeftHand, HumanBodyBones.RightHand);
        var meshToPattern = facing.worldToLocalMatrix * body.localToWorldMatrix;
        rest = body.sharedMesh.vertices.Select(meshToPattern.MultiplyPoint3x4).ToArray();
        if (rest.Max(point => point.y) < 1.7f || rest.Min(point => point.y) < -.02f)
            throw new InvalidOperationException("慕兰配角的袍面坐标系不符。");
        robeWeight = rest.Select(point =>
        {
            float waistWeight = 1f - Smooth(.84f, Waist, point.y);
            float bootCore = BoxDistance(Mathf.Abs(point.x) - (biShenShi ? .247f : .205f),
                point.z - (biShenShi ? -.035f : -.075f));
            float outsideBoot = Smooth(.057f, .115f, bootCore);
            float lower = Smooth(hem + .02f, hem + .18f, point.y);
            float edge = Smooth(hem - .049f, hem + .027f, point.y);
            float sleeve = Smooth(.255f, .337f, Mathf.Abs(point.x)) * Smooth(.70f, .84f, point.y);
            return waistWeight * edge * Mathf.Max(lower, outsideBoot) * (1f - sleeve);
        }).ToArray();
        if (robeWeight.Count(weight => weight > .5f) < 200)
            throw new InvalidOperationException("慕兰配角的有效下袍顶点不足。");
        shinLocal = new Vector3[rest.Length];
        shinWeight = new float[rest.Length];
        leftShin = new bool[rest.Length];
        if (biShenShi)
        {
            var bound = body.sharedMesh.vertices;
            var boneWeights = body.sharedMesh.boneWeights;
            var matrices = body.sharedMesh.bindposes;
            var leftIndex = Array.IndexOf(body.bones, legs[2]);
            var rightIndex = Array.IndexOf(body.bones, legs[6]);
            if (leftIndex < 0 || rightIndex < 0)
                throw new InvalidOperationException("毕神师主网格缺少小腿骨绑定。");
            for (int index = 0; index < rest.Length; index++)
            {
                var point = rest[index];
                if (point.y < .185f || point.y > .355f || robeWeight[index] > .36f) continue;
                var weight = boneWeights[index];
                float shinInfluence = 0f;
                for (int slot = 0; slot < 4; slot++)
                {
                    (int bone, float value) = slot switch
                    {
                        0 => (weight.boneIndex0, weight.weight0), 1 => (weight.boneIndex1, weight.weight1),
                        2 => (weight.boneIndex2, weight.weight2), _ => (weight.boneIndex3, weight.weight3),
                    };
                    if (bone == leftIndex || bone == rightIndex) shinInfluence += value;
                }
                leftShin[index] = rest[index].x < 0f;
                int boneIndex = leftShin[index] ? leftIndex : rightIndex;
                shinLocal[index] = matrices[boneIndex].MultiplyPoint3x4(bound[index]);
                shinWeight[index] = Smooth(.24f, .41f, shinInfluence)
                    * Smooth(.185f, .244f, point.y) * (1f - Smooth(.305f, .355f, point.y))
                    * (1f - Smooth(.22f, .36f, robeWeight[index]));
            }
        }
        visible = Object.Instantiate(body.sharedMesh);
        visible.MarkDynamic();
        display = new GameObject(body.name + " 倒地袍面");
        display.transform.SetParent(body.transform, false);
        display.AddComponent<MeshFilter>().sharedMesh = visible;
        display.AddComponent<MeshRenderer>().sharedMaterials = body.sharedMaterials;
        display.SetActive(false);
    }

    Transform[] Bones(HumanBodyBones left, HumanBodyBones right) =>
        new[] { animator.GetBoneTransform(left), animator.GetBoneTransform(right) };

    public void CompactJump(Transform facing)
    {
        MaximumUpperArmAngle = 0f;
        RawUpperArmAngle = 0f;
        for (int index = 0; index < upperArms.Length; index++)
        {
            var upper = upperArms[index];
            var elbow = forearms[index];
            var hand = hands[index];
            var arm = (elbow.position - upper.position).normalized;
            var direction = (facing.forward * .61f - facing.up * .74f + facing.right * (index == 0 ? -.31f : .31f)).normalized;
            var constrained = Vector3.RotateTowards(direction, arm, 34f * Mathf.Deg2Rad, 0f);
            float elevation = Vector3.Angle(-facing.up, arm);
            float weight = Smooth(51f, 108f, elevation);
            RawUpperArmAngle = Mathf.Max(RawUpperArmAngle, elevation);
            upper.rotation = Quaternion.Slerp(Quaternion.identity,
                Quaternion.FromToRotation(arm, constrained), weight) * upper.rotation;
            var forearm = (hand.position - elbow.position).normalized;
            var elbowAxis = (elbow.position - upper.position).normalized;
            var forearmTarget = Vector3.RotateTowards(elbowAxis, forearm, 93f * Mathf.Deg2Rad, 0f);
            elbow.rotation = Quaternion.Slerp(Quaternion.identity,
                Quaternion.FromToRotation(forearm, forearmTarget), weight) * elbow.rotation;
            MaximumUpperArmAngle = Mathf.Max(MaximumUpperArmAngle, Vector3.Angle(-facing.up, elbowAxis));
        }
    }

    public void SolveFloor(float floor, S0Ragdoll fall)
    {
        float depth = fall.shapes.Min(shape => shape.bounds.min.y) - floor;
        if (depth < -.005f)
            LiftRagdoll(fall, -.005f - depth);
    }

    public void ApplyFloor(float floor)
    {
        body.BakeMesh(baked);
        baked.GetVertices(moved);
        var toWorld = body.localToWorldMatrix;
        var toMesh = toWorld.inverse;
        var knee = (legs[2].position + legs[6].position) * .5f;
        var shoe = (legs[3].position + legs[7].position) * .5f;
        var travel = Vector3.ProjectOnPlane(shoe - hips.position, Vector3.up);
        var kneeTravel = Vector3.ProjectOnPlane(knee - hips.position, Vector3.up);
        var direction = travel + .7f * kneeTravel;
        if (direction.sqrMagnitude < .0001f) direction = Vector3.ProjectOnPlane(hips.forward, Vector3.up);
        var along = direction.normalized;
        var sideways = Vector3.Cross(Vector3.up, along);
        var worldRight = toWorld.MultiplyVector(Vector3.right);
        if (Vector3.Dot(sideways, worldRight) < 0f) sideways = -sideways;
        var oppositeKnee = legs[6].position - legs[2].position;
        var oppositeShoe = legs[7].position - legs[3].position;
        float settled = 1f - Smooth(.32f, .88f, hips.position.y - floor);
        DrapeVertices = 0;
        DrapeMinimum = float.PositiveInfinity;
        float bodyMinimum = float.PositiveInfinity;
        for (int index = 0; index < moved.Count; index++)
        {
            if (shinWeight[index] > .001f)
            {
                var footBone = legs[leftShin[index] ? 2 : 6];
                var shinPoint = toMesh.MultiplyPoint3x4(footBone.TransformPoint(shinLocal[index]));
                moved[index] = Vector3.Lerp(moved[index], shinPoint, shinWeight[index]);
            }
            float mask = robeWeight[index];
            if (mask < .001f) continue;
            var pattern = rest[index];
            float length = Mathf.InverseLerp(Waist, hem, pattern.y);
            bool beforeKnee = length < .55f;
            float step = beforeKnee ? length/.55f : (length-.55f)/.45f;
            var center = beforeKnee ? Vector3.Lerp(hips.position, knee, step) : Vector3.Lerp(knee, shoe, step);
            var gap = beforeKnee ? Vector3.Lerp(sideways*.24f, oppositeKnee, step) :
                Vector3.Lerp(oppositeKnee, oppositeShoe, step);
            var poseAxis = Vector3.ProjectOnPlane(gap, Vector3.up);
            if (Vector3.Dot(poseAxis, sideways) < 0f) poseAxis = -poseAxis;
            float spread = Mathf.Lerp(.156f, .091f, length);
            float patternWidth = Mathf.Lerp(.212f, .338f, length);
            float opening = Mathf.Clamp(pattern.x / patternWidth, -1.30f, 1.30f);
            float sectionDepth = Mathf.Clamp((pattern.z - pivot)/.235f, -1f, 1f);
            float covering = Mathf.Max(center.y + .5f*Mathf.Abs(gap.y) + Mathf.Lerp(.132f,.049f,length),
                floor + .07f);
            var shape = center + (sideways*spread + .49f*poseAxis)*opening + along*(.052f*sectionDepth);
            shape.y = Mathf.Lerp(floor+.008f, covering, .5f+.5f*sectionDepth);
            var original = toWorld.MultiplyPoint3x4(moved[index]);
            float amount = settled * Smooth(0f, .36f, mask) * Smooth(.035f, .37f, length);
            var corrected = Vector3.Lerp(original, shape, amount);
            corrected.y = Mathf.Lerp(corrected.y, Mathf.Max(corrected.y, floor+.004f), mask);
            if (Vector3.Distance(original, corrected) > .001f) DrapeVertices++;
            DrapeMinimum = Mathf.Min(DrapeMinimum, corrected.y - floor);
            moved[index] = toMesh.MultiplyPoint3x4(corrected);
        }
        for (int index = 0; index < moved.Count; index++)
        {
            var height = toWorld.MultiplyPoint3x4(moved[index]).y - floor;
            if (height >= bodyMinimum) continue;
            bodyMinimum = height;
            LowestRawPattern = rest[index];
            LowestRawMask = robeWeight[index];
        }
        RawBodyDepth = bodyMinimum;
        FloorCorrection = Mathf.Max(0f, -.018f - bodyMinimum);
        if (FloorCorrection > 0f)
        {
            // 宽袖和长袍布面允许比贴体刚体更早触地，局部从地面抬回。
            for (int index = 0; index < moved.Count; index++)
            {
                var world = toWorld.MultiplyPoint3x4(moved[index]);
                if (world.y >= floor-.018f) continue;
                world.y = floor-.018f;
                moved[index] = toMesh.MultiplyPoint3x4(world);
            }
            DrapeMinimum = Mathf.Max(DrapeMinimum, -.018f);
        }
        visible.SetVertices(moved);
        visible.SetNormals(baked.normals);
        visible.RecalculateBounds();
        body.enabled = false;
        display.SetActive(true);
    }

    public static List<Vector3> LowerBodySamples(Transform bone, List<Vector3> originals)
    {
        // 物理包络只按髋与腿的长度取样，避免闭壳长袍把髋刚体延伸到脚边。
        if (bone.name.EndsWith("_LowerLeg", StringComparison.Ordinal))
        {
            string side = bone.name.Substring(0, bone.name.IndexOf('_'));
            var foot = bone.Find(side + "_Foot");
            if (!foot) throw new InvalidOperationException($"慕兰碰撞缺少 {bone.name} 的脚踝");
            var endpoint = bone.InverseTransformPoint(foot.position);
            var direction = endpoint.normalized;
            var realFoot = originals.Where(point =>
                Vector3.Dot(point, direction) > endpoint.magnitude*.72f &&
                Vector3.ProjectOnPlane(point, direction).magnitude < .21f).ToList();
            return realFoot.Count >= 8 ? realFoot : originals;
        }
        float radius;
        Vector3 axis;
        if (bone.name == "Hips")
        {
            radius = .134f;
            axis = bone.InverseTransformVector(Vector3.up) * .142f;
        }
        else if (bone.name.EndsWith("_UpperLeg", StringComparison.Ordinal))
        {
            string side = bone.name.Substring(0, bone.name.IndexOf('_'));
            var next = bone.Find(side + "_LowerLeg");
            if (!next) throw new InvalidOperationException($"慕兰碰撞缺少 {bone.name} 的下一节");
            axis = bone.InverseTransformPoint(next.position) * .99f;
            radius = .096f;
        }
        else return null;
        var upright = axis.normalized;
        var transverse = Vector3.Cross(upright,
            Mathf.Abs(Vector3.Dot(upright, Vector3.right)) > .85f ? Vector3.forward : Vector3.right).normalized;
        var second = Vector3.Cross(upright, transverse);
        var result = new List<Vector3> { -upright * (.38f * radius), axis + upright * (.42f * radius) };
        for (int ring = 0; ring < 3; ring++)
        {
            float t = .07f + .43f*ring;
            float width = radius * (1f - .32f*t);
            for (int segment = 0; segment < 12; segment++)
            {
                float angle = segment * Mathf.PI / 6f;
                result.Add(axis*t + transverse*(Mathf.Cos(angle)*width) + second*(Mathf.Sin(angle)*width));
            }
        }
        return result;
    }

    static void LiftRagdoll(S0Ragdoll fall, float rise)
    {
        var positions = fall.bodies.Select(item => item.position + Vector3.up*rise).ToArray();
        for (int index = 0; index < fall.bodies.Length; index++)
        {
            fall.bodies[index].position = positions[index];
            fall.bodies[index].transform.position = positions[index];
        }
        Physics.SyncTransforms();
    }

    public bool CopyVisible(SkinnedMeshRenderer source, List<Vector3> destination)
    {
        if (body != source || !display.activeSelf) return false;
        visible.GetVertices(destination);
        return true;
    }

    public void Restore()
    {
        body.enabled = true;
        display.SetActive(false);
    }

    public void Dispose()
    {
        Restore();
        Object.Destroy(visible);
        Object.Destroy(baked);
        Object.Destroy(display);
    }

    static float BoxDistance(float x, float z) => Mathf.Max(Mathf.Abs(x), Mathf.Abs(z));

    static float Smooth(float min, float max, float point)
    {
        float v = Mathf.InverseLerp(min, max, point);
        return v*v*(3f-2f*v);
    }
}

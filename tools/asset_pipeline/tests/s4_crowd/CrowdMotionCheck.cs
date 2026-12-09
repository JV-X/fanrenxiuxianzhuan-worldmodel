using System;
using System.Collections.Generic;
using System.Linq;
using Unity.Collections;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public static class CrowdMotionCheck
{
    const float Step = 1f / 30;
    const float PhysicsStep = .01f;
    const float GroundTolerance = .03f;
    const float SupportHoverLimit = .040f;
    public static readonly string[] ClipNames = { "walk", "run", "jump", "sword-swing", "hit-reaction" };
    public static IEnumerable<string> MotionNames(bool mother) =>
        mother ? ClipNames.Append("idle") : ClipNames;

    [Serializable]
    public sealed class ActorResult
    {
        public float slopeDegrees;
        public bool passed;
        public int clothIssues;
        public CrowdClothProbe.Counts clothRest;
        public List<ClipResult> clips = new();
        public FallResult fall;
    }

    [Serializable]
    public sealed class ClipResult
    {
        public string clip;
        public bool passed;
        public int frames;
        public string sourceClip;
        public float sourceDuration;
        public int leftSoleSamples;
        public int rightSoleSamples;
        public int penetratedFramesBefore;
        public int penetratedFramesAfter;
        public float worstSoleBelowBeforeM;
        public float worstSoleBelowAfterM;
        public float highestSupportGapAfterM;
        public float maxBakedShoeMovementM;
        public float maxRootCorrectionM;
        public int maxCorrectedHemVertices;
        public float maxHemCorrectionM;
        public int hoveredSupportFramesAfter;
        public int airborneFramesAfter;
        public CrowdClothProbe.Counts cloth;
    }

    [Serializable]
    public sealed class FallResult
    {
        public bool passed;
        public string clip;
        public string sourceClip;
        public int physicsSteps;
        public int bodies;
        public int bootColliders;
        public int fittedColliders;
        public int contactBones;
        public int finalContactBones;
        public float animationSeconds;
        public float handoffPositionJumpM;
        public float handoffRotationJumpDegrees;
        public float inheritedSpeedMps;
        public float hipsDropM;
        public float finalTorsoAngleFromSlopeDegrees;
        public float lowestSkinVsSlopeM;
        public string lowestSkin;
        public string lowestBone;
        public Vector3 lowestPoint;
        public float shoulderMotionM;
    }

    public static Action BindPose(Animator animator)
    {
        var bones = animator.GetComponentsInChildren<Transform>();
        var bind = bones.Select(node => (node.localPosition, node.localRotation, node.localScale)).ToArray();
        return () => {
            for (var i = 0; i < bones.Length; i++)
            {
                bones[i].SetLocalPositionAndRotation(bind[i].localPosition, bind[i].localRotation);
                bones[i].localScale = bind[i].localScale;
            }
        };
    }

    public static ActorResult Measure(Transform actor, Animator animator, SkinnedMeshRenderer baseMesh,
        SkinnedMeshRenderer robe, Dictionary<string, AnimationClip> clips, Action bind,
        Action<string, Transform, Collider> preview = null, bool mother = false)
    {
        const float slopeDegrees = 13f;
        var ramp = GameObject.CreatePrimitive(PrimitiveType.Cube);
        ramp.name = "Crowd 13 Degree Ramp";
        ramp.transform.localScale = new Vector3(10, .32f, 10);
        ramp.transform.rotation = Quaternion.Euler(-slopeDegrees, 0, 0);
        ramp.transform.position = ramp.transform.up * -.16f;
        var ground = ramp.GetComponent<Collider>();
        var scratch = new Mesh();
        var previousSimulation = Physics.simulationMode;
        Physics.simulationMode = SimulationMode.Script;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        var actorPosition = actor.position;
        try
        {
            Physics.SyncTransforms();
            bind();
            var feet = new CrowdClothProbe.FootSamples(animator, baseMesh, scratch);
            var cloth = new CrowdClothProbe(animator, robe, scratch);
            var clearance = robe.gameObject.AddComponent<S4CrowdHemClearance>();
            clearance.Configure(animator, robe);
            clearance.Prepare();
            var result = new ActorResult { slopeDegrees = slopeDegrees, clothRest = cloth.Sample() };
            foreach (var action in MotionNames(mother).Where(name => name != "hit-reaction"))
                result.clips.Add(MeasureClip(actor, animator, action, clips[action], ground, feet, cloth, clearance,
                    bind, result.clothRest, preview, mother));
            result.fall = MeasureFall(actor, animator, clips["hit-reaction"], ground, feet, bind, scratch,
                mother ? baseMesh : null, robe == baseMesh, mother ? preview : null);
            result.clothIssues = result.clips.Sum(clip => clip.cloth.overThresholdFrames);
            result.passed = result.clips.All(clip => clip.passed) && result.fall.passed && result.clothIssues == 0;
            return result;
        }
        finally
        {
            actor.position = actorPosition;
            bind();
            Physics.simulationMode = previousSimulation;
            UnityEngine.Object.DestroyImmediate(scratch);
            UnityEngine.Object.DestroyImmediate(ramp);
        }
    }

    static ClipResult MeasureClip(Transform actor, Animator animator, string action, AnimationClip clip,
        Collider ground, CrowdClothProbe.FootSamples feet, CrowdClothProbe cloth, S4CrowdHemClearance clearance, Action bind,
        CrowdClothProbe.Counts clothRest, Action<string, Transform, Collider> preview, bool captureAll)
    {
        var walking = action == "walk" || action == "run";
        var jump = action == "jump";
        var idle = action == "idle";
        var moving = walking || jump;
        var travel = action == "run" ? 1.7f : action == "walk" ? .84f : jump ? .65f : 0;
        var count = Mathf.Clamp(Mathf.CeilToInt(clip.length / Step) + 1, 18, 100);
        var row = new ClipResult {
            clip = action, frames = count, leftSoleSamples = feet.leftCount, rightSoleSamples = feet.rightCount,
            sourceClip = clip.name, sourceDuration = clip.length,
            cloth = new CrowdClothProbe.Counts()
        };
        var bindPosition = actor.position;
        try
        {
            Grounded(false);
            Grounded(true);
        }
        finally
        {
            actor.position = bindPosition;
            bind();
        }
        // 剑击在斜坡静止位仅用于衣物抽样。跳跃独立记录离地，不用走跑悬浮阈值。
        row.passed = idle ? row.penetratedFramesAfter == 0 && row.hoveredSupportFramesAfter <= count / 4
            : !moving || (row.maxBakedShoeMovementM > .10f &&
            row.penetratedFramesAfter == 0 &&
            row.worstSoleBelowAfterM < (jump ? .065f : .045f) &&
            (jump ? row.airborneFramesAfter > 0 : row.hoveredSupportFramesAfter <= count / 4));
        return row;

        void Grounded(bool ik)
        {
            bind();
            animator.Rebind();
            var baseZ = -travel / 2;
            actor.position = new Vector3(0, GroundHeight(ground, new Vector3(0, 0, baseZ)), baseZ);
            var grounding = ik ? new CrowdSlopeGrounding(actor, animator, ground, feet) : null;
            var graph = PlayableGraph.Create($"群演 {action} 斜坡");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var playable = AnimationClipPlayable.Create(graph, clip);
            AnimationPlayableOutput.Create(graph, clip.name, animator).SetSourcePlayable(playable);
            animator.applyRootMotion = jump;
            graph.Play();
            var last = 0f;
            var first = Vector3.zero;
            var poseLift = 0f;
            try
            {
                for (var frame = 0; frame < count; frame++)
                {
                    var t = frame / (count - 1f);
                    var seconds = clip.length * t;
                    var z = baseZ + travel * t;
                    var y = GroundHeight(ground, new Vector3(0, 0, z));
                    if (jump)
                    {
                        // 跳跃保留源动作根的竖直运动，水平路线取斜坡上的固定测试轨迹。
                        graph.Evaluate(seconds - last);
                        poseLift = animator.rootPosition.y - actor.position.y;
                    }
                    else
                    {
                        playable.SetTime(seconds);
                        graph.Evaluate(0);
                    }
                    actor.position = new Vector3(0, y, z);
                    if (jump)
                        actor.position += Vector3.up * poseLift;
                    var correction = grounding?.Apply(jump) ?? 0;
                    var (left, right, toePosition) = feet.Measure(ground);
                    var minimum = Mathf.Min(left, right);
                    if (frame == 0)
                        first = toePosition;
                    if (!ik)
                    {
                        row.worstSoleBelowBeforeM = Mathf.Max(row.worstSoleBelowBeforeM, -minimum);
                        row.penetratedFramesBefore += minimum < -GroundTolerance ? 1 : 0;
                    }
                    else
                    {
                        row.worstSoleBelowAfterM = Mathf.Max(row.worstSoleBelowAfterM, -minimum);
                        row.penetratedFramesAfter += minimum < -GroundTolerance ? 1 : 0;
                        row.highestSupportGapAfterM = Mathf.Max(row.highestSupportGapAfterM, minimum);
                        row.hoveredSupportFramesAfter += minimum > SupportHoverLimit ? 1 : 0;
                        row.airborneFramesAfter += minimum > .065f ? 1 : 0;
                        row.maxRootCorrectionM = Mathf.Max(row.maxRootCorrectionM, Mathf.Abs(correction));
                        row.maxBakedShoeMovementM = Mathf.Max(row.maxBakedShoeMovementM, Vector3.Distance(first, toePosition));
                        clearance.Correct();
                        row.maxCorrectedHemVertices = Mathf.Max(row.maxCorrectedHemVertices, clearance.CorrectedVertices);
                        row.maxHemCorrectionM = Mathf.Max(row.maxHemCorrectionM, clearance.MaximumDisplacement);
                        row.cloth.Include(cloth.Sample(), clothRest, frame, seconds);
                        bool capture = captureAll ? frame == count / 2 :
                            (action == "run" || jump) && frame == (jump ? count / 2 : count - 1);
                        if (capture)
                            preview?.Invoke(action, actor, ground);
                    }
                    last = seconds;
                }
            }
            finally
            {
                graph.Destroy();
                animator.applyRootMotion = false;
                clearance.RestoreMesh();
                bind();
            }
        }

    }

    static FallResult MeasureFall(Transform actor, Animator animator, AnimationClip clip, Collider ground,
        CrowdClothProbe.FootSamples feet, Action bind, Mesh scratch, SkinnedMeshRenderer fittedSkin, bool fullBody,
        Action<string, Transform, Collider> preview)
    {
        bind();
        animator.Rebind();
        var anchor = new Vector3(0, .12f, 0);
        actor.position = anchor;
        Physics.SyncTransforms();
        using var transition = S0HitTransition.Create(actor, animator, clip);
        if (transition == null)
            throw new InvalidOperationException("无法初始化 S0 受击动画");
        if (!fittedSkin)
            transition.Sample(transition.HandoffSeconds * .5f);
        using var ragdoll = transition.Transfer(out var handoff);
        if (ragdoll == null)
            throw new InvalidOperationException("S0 受击后未生成布娃娃刚体");
        using var fit = fittedSkin
            ? (fullBody ? S4CrowdTunicCollision.FitFullBody(ragdoll, fittedSkin) : S4CrowdTunicCollision.Fit(ragdoll, fittedSkin))
            : null;
        var firstHips = ragdoll.mainBody.position;
        var leftShoulder = ragdoll.bodies.First(body => body.name == "Left_UpperArm");
        var initialShoulder = leftShoulder.position;
        var head = ragdoll.bodies.First(body => body.name == "Head");
        var moved = new FallResult {
            clip = "hit-reaction", sourceClip = clip.name, bodies = ragdoll.bodies.Length, animationSeconds = transition.HandoffSeconds,
            handoffPositionJumpM = handoff.positionJumpMetres, handoffRotationJumpDegrees = handoff.rotationJumpDegrees,
            inheritedSpeedMps = handoff.maximumInheritedSpeed, fittedColliders = fit?.Count ?? 0,
        };
        var touched = new HashSet<Rigidbody>();
        var active = new HashSet<Collider>();
        var boots = feet.AddFallContacts(ragdoll);
        moved.bootColliders = boots.Length;
        var boneShapes = ragdoll.shapes.Concat(boots).ToHashSet();
        foreach (var shape in boneShapes)
            shape.providesContacts = true;
        Physics.ContactEvent += Track;
        try
        {
            Physics.SyncTransforms();
            const int steps = 360;
            for (var f = 0; f < steps; f++)
                Physics.Simulate(PhysicsStep);
            moved.physicsSteps = steps;
            moved.hipsDropM = firstHips.y - ragdoll.mainBody.position.y;
            moved.finalTorsoAngleFromSlopeDegrees = Vector3.Angle(head.position - ragdoll.mainBody.position, ground.transform.up);
            moved.finalTorsoAngleFromSlopeDegrees = Mathf.Abs(90 - moved.finalTorsoAngleFromSlopeDegrees);
            moved.contactBones = touched.Count;
            moved.finalContactBones = active.Select(collider => collider.attachedRigidbody).Distinct().Count();
            moved.shoulderMotionM = Vector3.Distance(initialShoulder, leftShoulder.position);
            moved.lowestSkinVsSlopeM = float.PositiveInfinity;
            foreach (var skin in actor.GetComponentsInChildren<SkinnedMeshRenderer>())
            {
                var points = CrowdClothProbe.BakeWorld(skin, scratch);
                var weights = skin.sharedMesh.boneWeights;
                var bones = skin.bones;
                for (var index = 0; index < points.Length; index++)
                {
                    var point = points[index];
                    var distance = point.y - GroundHeight(ground, point);
                    if (distance >= moved.lowestSkinVsSlopeM)
                        continue;
                    moved.lowestSkinVsSlopeM = distance;
                    moved.lowestSkin = skin.name;
                    moved.lowestBone = bones[weights[index].boneIndex0].name;
                    moved.lowestPoint = point;
                }
            }
            moved.passed = moved.bodies >= 11 && moved.contactBones >= 3 && moved.finalContactBones >= 2 &&
                moved.handoffPositionJumpM < .005f && moved.handoffRotationJumpDegrees < 1.0f &&
                moved.inheritedSpeedMps > .05f && moved.hipsDropM > .18f && moved.shoulderMotionM > .20f &&
                moved.finalTorsoAngleFromSlopeDegrees < 35 && moved.lowestSkinVsSlopeM >= -.12f;
            preview?.Invoke("hit-reaction", actor, ground);
        }
        finally
        {
            Physics.ContactEvent -= Track;
            foreach (var boot in boots)
                UnityEngine.Object.DestroyImmediate(boot);
        }
        return moved;

        void Track(PhysicsScene scene, NativeArray<ContactPairHeader>.ReadOnly headers)
        {
            foreach (var header in headers)
            for (var n = 0; n < header.pairCount; n++)
            {
                var pair = header.GetContactPair(n);
                var limb = pair.collider == ground ? pair.otherCollider : pair.otherCollider == ground ? pair.collider : null;
                if (!limb || !boneShapes.Contains(limb))
                    continue;
                if (pair.isCollisionExit)
                    active.Remove(limb);
                else if (pair.contactCount > 0)
                {
                    touched.Add(limb.attachedRigidbody);
                    active.Add(limb);
                }
            }
        }
    }

    public static float GroundHeight(Collider floor, Vector3 point)
    {
        var ray = new Ray(new Vector3(point.x, floor.bounds.max.y + .5f, point.z), Vector3.down);
        if (!floor.Raycast(ray, out var hit, 8f))
            throw new InvalidOperationException($"脚底测点越出试验坡：{point}");
        return hit.point.y;
    }
}

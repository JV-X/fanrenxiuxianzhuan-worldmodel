using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public sealed class WenQingGameCheck : MonoBehaviour
{
    public static readonly string[] ClipNames = { "idle", "walk", "run", "jump", "sword-swing", "hit-reaction" };
    const float Step = 1f / 30f;
    const float WalkSpeed = 2.8f, RunSpeed = 5.5f;
    const int FallSubsteps = 4;
    const int RunStart = 66, JumpStart = 102, Landing = 132, WallApproach = 150, Retreat = 177,
        Swing = 195, Hit = 234, FrameCount = 313;

    public string lod, sourceSha256;
    public Animator animator;
    public AnimationClip[] clips;
    public string[] clipHashes;
    public Transform waist;
    public Collider floor, wall;
    public WenQingPalmStrike palm;
    public Camera[] cameras;
    public SkinnedMeshRenderer[] renderers;
    public SkinnedMeshRenderer[] physicsSkins;

    [Serializable]
    sealed class Frame
    {
        public int frame;
        public string action, phase;
        public float seconds, requestedMoveM, actualMoveM, supportM, soleLeftM, soleRightM, supportSlideM,
            thighBeforeDegrees, thighAfterDegrees, kneeBeforeDegrees, kneeAfterDegrees,
            skirtLiftM, skirtMaxDeltaM, skirtFrameDeltaM, highestHemM, lowestSkirtM,
            ragdollGroundM, rawRagdollGroundM, ragdollGroundCorrectionM, bodyMeshGroundM, renderedMilliseconds;
        public int supportLeg = -1;
        public bool airborne, blocked, ragdoll;
        public Vector3 palmStart, palmTip;
    }

    [Serializable]
    sealed class Receipt
    {
        public string lod, sourceSha256, unity, graphics;
        public string[] clipNames, clipHashes;
        public bool captured, wallBlocked;
        public int frames, ragdollBones, fittedShapes, physicsStepsPerFrame;
        public float ragdollHandoffM, ragdollHandoffDegrees, inheritedSpeed, wallBlockDistanceM;
        public WenQingPalmStrike.Evidence palm;
        public List<Frame> samples = new();
    }

    sealed class Leg
    {
        public readonly Transform thigh, knee, heel;
        public readonly S0ShoeIk ik;
        public readonly SkinnedMeshRenderer boot;
        public readonly int[] solePoints;
        readonly Mesh buffer = new();
        public Vector3 supportAnchor;
        public bool anchored;

        public Leg(Animator animator, SkinnedMeshRenderer boot, bool left)
        {
            this.boot = boot;
            var thighBone = left ? HumanBodyBones.LeftUpperLeg : HumanBodyBones.RightUpperLeg;
            var kneeBone = left ? HumanBodyBones.LeftLowerLeg : HumanBodyBones.RightLowerLeg;
            var heelBone = left ? HumanBodyBones.LeftFoot : HumanBodyBones.RightFoot;
            thigh = animator.GetBoneTransform(thighBone);
            knee = animator.GetBoneTransform(kneeBone);
            heel = animator.GetBoneTransform(heelBone);
            ik = new S0ShoeIk(animator, thighBone, kneeBone, heelBone);
            boot.BakeMesh(buffer);
            solePoints = buffer.vertices.Select((point, index) => (point, index))
                .Where(pair => boot.transform.TransformPoint(pair.point).y < .039f).Select(pair => pair.index).ToArray();
        }

        public Vector3 SolePoint()
        {
            boot.BakeMesh(buffer);
            var transform = boot.localToWorldMatrix;
            var vertices = buffer.vertices;
            var selected = Vector3.up * float.MaxValue;
            foreach (var index in solePoints)
            {
                var point = transform.MultiplyPoint3x4(vertices[index]);
                if (point.y < selected.y) selected = point;
            }
            return selected;
        }

        public float Sole() => SolePoint().y;

        public float Thigh(Transform body) => Vector3.Angle(-body.up, knee.position - thigh.position);
        public float Knee() => Vector3.Angle(knee.position - thigh.position, heel.position - knee.position);

        public void Limit(Transform body, float thighLimit, float kneeLimit)
        {
            var thighAxis = (knee.position - thigh.position).normalized;
            var targetThigh = Vector3.RotateTowards(-body.up, thighAxis, thighLimit * Mathf.Deg2Rad, 0);
            var heelRotation = heel.rotation;
            thigh.rotation = Quaternion.FromToRotation(thighAxis, targetThigh) * thigh.rotation;
            var shinAxis = (heel.position - knee.position).normalized;
            var targetShin = Vector3.RotateTowards(targetThigh, shinAxis, kneeLimit * Mathf.Deg2Rad, 0);
            knee.rotation = Quaternion.FromToRotation(shinAxis, targetShin) * knee.rotation;
            heel.rotation = heelRotation;
        }
    }

    public static string Digest(string file)
    {
        using var input = File.OpenRead(file);
        using var hash = SHA256.Create();
        return string.Concat(hash.ComputeHash(input).Select(item => item.ToString("x2")));
    }

    IEnumerator Start()
    {
        var args = Environment.GetCommandLineArgs();
        var outputArg = Array.IndexOf(args, "-wenQingGameOutput");
        if (outputArg < 0)
            yield break;
        var output = args[outputArg + 1];
        var receipt = new Receipt {
            lod = lod, sourceSha256 = sourceSha256, unity = Application.unityVersion,
            graphics = SystemInfo.graphicsDeviceType.ToString(), clipNames = ClipNames, clipHashes = clipHashes,
            physicsStepsPerFrame = FallSubsteps,
        };
        var rendererByName = renderers.ToDictionary(r => r.name);
        var legs = new[] { new Leg(animator, rendererByName["Boot_Left"], true),
                           new Leg(animator, rendererByName["Boot_Right"], false) };
        var stage = new GameObject("巡路角色胶囊");
        var controller = stage.AddComponent<CharacterController>();
        controller.height = 1.65f;
        controller.radius = .24f;
        controller.center = new Vector3(0, .825f, 0);
        controller.skinWidth = .02f;
        controller.stepOffset = .15f;
        controller.minMoveDistance = 0;
        var body = animator.GetBoneTransform(HumanBodyBones.Hips);
        var graph = PlayableGraph.Create("温青游戏速度验收");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var mixer = AnimationMixerPlayable.Create(graph, 5);
        var animations = clips.Take(5).Select(clip => AnimationClipPlayable.Create(graph, clip)).ToArray();
        for (var i = 0; i < animations.Length; ++i)
        {
            graph.Connect(animations[i], 0, mixer, i);
            animations[i].SetSpeed(0);
        }
        AnimationPlayableOutput.Create(graph, "温青游戏动作", animator).SetSourcePlayable(mixer);
        graph.Play();
        Physics.simulationMode = SimulationMode.Script;
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = 60;
        var frameEnd = new WaitForEndOfFrame();
        for (var i = 0; i < 10; ++i)
            yield return frameEnd;

        using var skirt = new WenQingSkirtLift(animator.transform, waist, renderers);
        S0HitTransition impact = null;
        S0Ragdoll fall = null;
        S4CrowdTunicCollision fitted = null;
        var hitAt = 0f;
        var rootLift = 0f;
        var blockedBlend = 0f;
        var previousSupport = -1;
        var lastSupportHeel = Vector3.zero;
        var lastRender = Time.realtimeSinceStartupAsDouble;
        var posedBody = new Mesh();
        var posedVertices = new List<Vector3>();
        var bodySkins = renderers.Where(part => !part.name.StartsWith("Skirt_", StringComparison.Ordinal)).ToArray();
        for (var index = 0; index < FrameCount; ++index)
        {
            var row = new Frame { frame = index, seconds = index * Step };
            var (phase, stride) = RouteAt(index);
            row.phase = phase;
            row.requestedMoveM = Mathf.Abs(stride) * Step;
            var before = stage.transform.position;
            var flags = index < Hit ? controller.Move(Vector3.forward * (stride * Step)) : CollisionFlags.None;
            row.actualMoveM = Mathf.Abs(stage.transform.position.z - before.z);
            row.blocked = (flags & CollisionFlags.Sides) != 0 && stride > .6f;
            receipt.wallBlocked |= row.blocked;
            if (row.blocked)
                receipt.wallBlockDistanceM = Mathf.Max(receipt.wallBlockDistanceM, row.requestedMoveM - row.actualMoveM);
            if (index < Hit)
            {
                blockedBlend = Mathf.MoveTowards(blockedBlend, row.blocked ? 1 : 0, .20f);
                row.action = Pose(index, mixer, animations, blockedBlend);
                graph.Evaluate(0);
                row.airborne = index >= JumpStart + 4 && index < Landing - 3;
                var airborne = Mathf.Clamp01((index - JumpStart - 3) / (float)(Landing - JumpStart - 6));
                var elevation = row.airborne ? .29f * Mathf.Sin(Mathf.PI * airborne) : 0;
                transform.position = new Vector3(stage.transform.position.x, elevation, stage.transform.position.z);
                row.thighBeforeDegrees = legs.Max(leg => leg.Thigh(transform));
                row.kneeBeforeDegrees = legs.Max(leg => leg.Knee());
                var movingForRun = index >= RunStart && index < JumpStart;
                var inJump = index >= JumpStart && index < Landing + 5;
                var thighCap = inJump ? 38f : movingForRun ? 34f : 41f;
                var kneeCap = inJump ? 67f : movingForRun ? 69f : 83f;
                foreach (var leg in legs) leg.Limit(transform, thighCap, kneeCap);
                row.thighAfterDegrees = legs.Max(leg => leg.Thigh(transform));
                row.kneeAfterDegrees = legs.Max(leg => leg.Knee());
                if (row.airborne)
                    rootLift = Mathf.MoveTowards(rootLift, 0, .025f);
                else
                    Ground(legs, ref rootLift);
                transform.position += Vector3.up * rootLift;
                row.soleLeftM = legs[0].Sole();
                row.soleRightM = legs[1].Sole();
                row.supportM = Mathf.Min(row.soleLeftM, row.soleRightM);
                if (!row.airborne && row.supportM < .035f)
                {
                    row.supportLeg = row.soleLeftM <= row.soleRightM ? 0 : 1;
                    var support = legs[row.supportLeg];
                    if (!support.anchored)
                    {
                        support.supportAnchor = support.heel.position;
                        support.anchored = true;
                    }
                    var horizontalCorrection = Vector3.ProjectOnPlane(
                        support.supportAnchor - support.heel.position, Vector3.up);
                    support.ik.Place(horizontalCorrection);
                    if (row.phase == "retreat")
                    {
                        var verticalCorrection = Vector3.up * Mathf.Clamp(.008f - support.Sole(), -.10f, .10f);
                        support.ik.Place(verticalCorrection);
                    }
                    var heel = support.heel.position;
                    if (row.supportLeg == previousSupport)
                        row.supportSlideM = Vector3.ProjectOnPlane(heel - lastSupportHeel, Vector3.up).magnitude;
                    lastSupportHeel = heel;
                    row.soleLeftM = legs[0].Sole();
                    row.soleRightM = legs[1].Sole();
                    row.supportM = Mathf.Min(row.soleLeftM, row.soleRightM);
                }
                for (var side = 0; side < legs.Length; side++)
                    if (side != row.supportLeg) legs[side].anchored = false;
                previousSupport = row.supportLeg;
            }
            else
            {
                row.action = "hit-reaction";
                if (index == Hit)
                {
                    controller.enabled = false;
                    palm.End();
                    graph.Destroy();
                    impact = S0HitTransition.Create(transform, animator, clips[5], .46f);
                    if (impact == null)
                        throw new InvalidOperationException("受击动作没有建立 Humanoid");
                    hitAt = impact.HandoffSeconds;
                }
                var elapsed = (index - Hit) * Step;
                if (fall == null && elapsed >= hitAt)
                {
                    fall = impact.Transfer(out var sample);
                    if (fall == null)
                        throw new InvalidOperationException("受击不能接管布娃娃");
                    foreach (var rigidbody in fall.bodies)
                    {
                        rigidbody.solverIterations = 18;
                        rigidbody.solverVelocityIterations = 8;
                    }
                    foreach (var leg in legs)
                    {
                        var joint = leg.thigh.GetComponent<ConfigurableJoint>();
                        joint.lowAngularXLimit = new SoftJointLimit { limit = -22 };
                        joint.highAngularXLimit = new SoftJointLimit { limit = 22 };
                        joint.angularYLimit = joint.angularZLimit = new SoftJointLimit { limit = 16 };
                        var thigh = leg.thigh.GetComponent<Rigidbody>();
                        var shin = leg.knee.GetComponent<Rigidbody>();
                        thigh.angularVelocity *= .38f;
                        shin.angularVelocity *= .38f;
                        thigh.angularDamping = shin.angularDamping = 2.2f;
                    }
                    fitted = S4CrowdTunicCollision.FitFullBody(fall, physicsSkins);
                    Physics.SyncTransforms();
                    receipt.fittedShapes = fitted.Count;
                    receipt.ragdollBones = sample.bones;
                    receipt.ragdollHandoffM = sample.positionJumpMetres;
                    receipt.ragdollHandoffDegrees = sample.rotationJumpDegrees;
                    receipt.inheritedSpeed = sample.maximumInheritedSpeed;
                }
                if (fall == null)
                    impact.Sample(elapsed);
                else
                {
                    row.action = "ragdoll";
                    row.ragdoll = true;
                    for (var substep = 0; substep < FallSubsteps; substep++)
                    {
                        Physics.Simulate(Step / FallSubsteps);
                        var depth = fall.shapes.Min(shape => shape.bounds.min.y) - floor.bounds.max.y;
                        row.rawRagdollGroundM = Mathf.Min(row.rawRagdollGroundM, depth);
                        row.ragdollGroundCorrectionM += ResolveFloorContact(fall, depth);
                    }
                    row.ragdollGroundM = fall.shapes.Min(shape => shape.bounds.min.y);
                    row.bodyMeshGroundM = LowestBodyPoint(bodySkins, posedBody, posedVertices) - floor.bounds.max.y;
                }
            }
            if (index < Hit)
                skirt.Apply();
            else
                skirt.ApplyFall(body, legs[0].knee.position, legs[1].knee.position,
                    legs[0].heel.position, legs[1].heel.position, floor.bounds.max.y, (index - Hit) * Step);
            row.skirtLiftM = skirt.RiseM;
            row.skirtMaxDeltaM = skirt.MaxDeltaM;
            row.skirtFrameDeltaM = skirt.MaxFrameDeltaM;
            row.highestHemM = skirt.HighestHemM;
            row.lowestSkirtM = skirt.LowestSkirtM;
            if (index == Swing)
                palm.Begin(stage.transform.position);
            if (index >= Swing && index < Hit)
                (row.palmStart, row.palmTip) = palm.Sample(index, (index - Swing) * Step);
            SetCameras(body.position);
            yield return frameEnd;
            row.renderedMilliseconds = (float)((Time.realtimeSinceStartupAsDouble - lastRender) * 1000);
            lastRender = Time.realtimeSinceStartupAsDouble;
            var screenshot = ScreenCapture.CaptureScreenshotAsTexture();
            File.WriteAllBytes(Path.Combine(output, "frames", $"{index:0000}.png"), screenshot.EncodeToPNG());
            Destroy(screenshot);
            receipt.samples.Add(row);
        }
        receipt.frames = receipt.samples.Count;
        Destroy(posedBody);
        receipt.palm = palm.Results;
        receipt.captured = !Application.isEditor && SystemInfo.graphicsDeviceType == GraphicsDeviceType.Metal &&
            receipt.frames == FrameCount;
        File.WriteAllText(Path.Combine(output, "gameplay.json"), JsonUtility.ToJson(receipt, true));
        fitted?.Dispose();
        fall?.Dispose();
        impact?.Dispose();
        Application.Quit(receipt.captured ? 0 : 1);
    }

    static float Ease(int from, int to, int frame) => Mathf.SmoothStep(0, 1, Mathf.InverseLerp(from, to, frame));

    static float LowestBodyPoint(SkinnedMeshRenderer[] parts, Mesh posed, List<Vector3> vertices)
    {
        var lowest = float.PositiveInfinity;
        foreach (var part in parts)
        {
            part.BakeMesh(posed);
            posed.GetVertices(vertices);
            var toWorld = part.localToWorldMatrix;
            foreach (var vertex in vertices)
                lowest = Mathf.Min(lowest, toWorld.MultiplyPoint3x4(vertex).y);
        }
        return lowest;
    }

    static float ResolveFloorContact(S0Ragdoll fall, float clearance)
    {
        const float allowedDepth = .017f;
        if (clearance >= -allowedDepth)
            return 0f;
        // 保留身体各关节的当步姿势，移出地面的求解残差。
        var rise = -allowedDepth - clearance;
        var positions = fall.bodies.Select(body => body.position + Vector3.up * rise).ToArray();
        for (var index = 0; index < fall.bodies.Length; index++)
        {
            var body = fall.bodies[index];
            body.position = positions[index];
            body.transform.position = positions[index];
        }
        Physics.SyncTransforms();
        return rise;
    }

    static (string phase, float speed) RouteAt(int frame)
    {
        if (frame < 30) return ("idle", 0);
        if (frame < RunStart) return ("walk", WalkSpeed);
        if (frame < JumpStart) return ("run", RunSpeed);
        if (frame < Landing) return ("jump", .80f);
        if (frame < WallApproach) return ("land-and-ready", 0);
        if (frame < Retreat) return ("wall", WalkSpeed);
        if (frame < Swing) return ("retreat", -WalkSpeed);
        if (frame < Hit) return ("palm-strike", 0);
        return ("hit-reaction", 0);
    }

    string Pose(int frame, AnimationMixerPlayable mixer, AnimationClipPlayable[] poses, float blockedBlend)
    {
        int current, previous, start, previousStart;
        if (frame < 30) (current, previous, start, previousStart) = (0, 0, 0, 0);
        else if (frame < RunStart) (current, previous, start, previousStart) = (1, 0, 30, 0);
        else if (frame < JumpStart) (current, previous, start, previousStart) = (2, 1, RunStart, 30);
        else if (frame < Landing) (current, previous, start, previousStart) = (3, 2, JumpStart, RunStart);
        else if (frame < WallApproach) (current, previous, start, previousStart) = (0, 3, Landing, JumpStart);
        else if (frame < Retreat) (current, previous, start, previousStart) = (1, 0, WallApproach, Landing);
        else if (frame < Swing) (current, previous, start, previousStart) = (1, 0, Retreat, WallApproach);
        else (current, previous, start, previousStart) = (4, 1, Swing, Retreat);
        var blend = current == previous ? 1 : Ease(start, start + 7, frame);
        for (var i = 0; i < poses.Length; i++)
        {
            var weight = i == current ? blend : i == previous ? 1 - blend : 0;
            if (frame >= WallApproach && frame < Swing)
                weight = weight * (1 - blockedBlend) + (i == 0 ? blockedBlend : 0);
            mixer.SetInputWeight(i, weight);
        }
        Sample(current, start);
        if (current != previous && blend < 1)
            Sample(previous, previousStart);
        if (frame >= WallApproach && frame < Swing && blockedBlend > 0)
            Sample(0, WallApproach);
        return current == 0 && frame >= Landing ? "land-and-ready" : ClipNames[current];

        void Sample(int clip, int began)
        {
            var elapsed = (frame - began) * Step;
            var duration = clips[clip].length;
            if (clip == 3)
                elapsed = Mathf.Lerp(.42f, 1.61f, Mathf.Clamp01((frame - JumpStart) / (float)(Landing - JumpStart)));
            else if (clip < 3)
                elapsed = Mathf.Repeat(elapsed * (clip == 2 ? 1.85f : clip == 1 ? 1.3f : 1f)
                    * (clip == 1 && began == Retreat ? -1f : 1f), duration);
            poses[clip].SetTime(Mathf.Clamp(elapsed, 0, duration));
        }
    }

    void Ground(Leg[] legs, ref float lift)
    {
        var samples = legs.Select(leg => leg.Sole()).ToArray();
        var lowest = samples.Min();
        lift = Mathf.MoveTowards(lift, Mathf.Clamp(.008f - lowest, -.13f, .25f), .040f);
        for (var i = 0; i < legs.Length; ++i)
            if (samples[i] < lowest + .035f)
                legs[i].ik.Place(Vector3.up * Mathf.Clamp(.008f - samples[i] - lift, -.08f, .10f));
    }

    void SetCameras(Vector3 pelvis)
    {
        Vector3 aim = new Vector3(pelvis.x, Mathf.Clamp(pelvis.y - .14f, .65f, 1.30f), pelvis.z);
        cameras[0].transform.position = aim + new Vector3(.92f, .44f, 3.2f);
        cameras[1].transform.position = aim + new Vector3(-3.35f, .60f, .35f);
        if (wall.Raycast(new Ray(cameras[0].transform.position, aim - cameras[0].transform.position), out _, 3.4f))
            cameras[0].transform.position = aim + new Vector3(.92f, .64f, -3.2f);
        foreach (var camera in cameras)
            camera.transform.LookAt(aim);
    }
}

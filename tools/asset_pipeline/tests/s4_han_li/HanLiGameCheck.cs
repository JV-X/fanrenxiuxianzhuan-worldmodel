using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.InputSystem;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public sealed class HanLiGameCheck : MonoBehaviour
{
    public static readonly string[] ClipNames = { "idle", "walk", "run", "jump", "sword-swing", "hit-reaction" };
    const float Step = 1f / 30f;
    const int FallSubsteps = 4;
    const int Frames = 360;
    const int JumpAt = 94, WallAt = 136, SwingAt = 183, HitAt = 268;
    public CharacterController controller;
    public Transform model;
    public S4LandmarkHanLiDisplay display;
    public AnimationClip[] clips;
    public Camera cameraView;
    public Collider floor, wall;
    public string sourceSha256;
    public string character;
    public string[] clipHashes;
    public Transform swordHandle, swordGrip, swordTip;
    public Transform palmHand;
    public LineRenderer palmTrail;
    public Collider attackTarget, attackMiss;
    public Vector3 swordPalmLocal;
    public string swordSha256;

    [Serializable]
    sealed class Frame
    {
        public int frame;
        public string action, clip;
        public float seconds, clipSeconds, x, y, z, requestedMoveM, actualMoveM;
        public float soleLeftM, soleRightM, meshGroundM, supportM, plantDriftM;
        public float gaitSoleLiftM;
        public float thighBefore, kneeBefore, thighAfter, kneeAfter, capsuleGroundM, ragdollGroundM;
        public float elapsedWallSeconds;
        public int plantedFeet;
        public bool floorRay, grounded, blocked, airborne, ragdoll, cameraOccluded;
        public Vector3 bladeStart, bladeTip;
        public Vector3 palmStart, palmEnd;
        public string lowestSkin;
    }

    [Serializable]
    sealed class Receipt
    {
        public string sourceSha256, graphics, unity, error;
        public string character;
        public string cameraAngle;
        public string[] clipNames, clipHashes;
        public int frames, ragdollBones, fittedShapes;
        public int fallSubsteps;
        public float handoffPositionM, handoffRotationDegrees, inheritedSpeed, fps;
        public bool captured;
        public AttackReceipt sword, palm;
        public List<Frame> samples = new();
    }

    [Serializable]
    sealed class AttackReceipt
    {
        public string sourceSha256;
        public int hits, hitFrame = -1, contactFrames, missContacts, targetHp = 100, missHp = 100;
        public int gripVertices;
        public float maximumGripErrorM, tipTravelM;
    }

    sealed class Leg
    {
        readonly Transform thigh, knee, foot;
        public Leg(Animator animator, bool left)
        {
            thigh = animator.GetBoneTransform(left ? HumanBodyBones.LeftUpperLeg : HumanBodyBones.RightUpperLeg);
            knee = animator.GetBoneTransform(left ? HumanBodyBones.LeftLowerLeg : HumanBodyBones.RightLowerLeg);
            foot = animator.GetBoneTransform(left ? HumanBodyBones.LeftFoot : HumanBodyBones.RightFoot);
        }
        public float Thigh(Vector3 up) => Vector3.Angle(-up, knee.position - thigh.position);
        public float Knee() => Vector3.Angle(knee.position - thigh.position, foot.position - knee.position);
        public void Limit(Vector3 up, float thighLimit, float kneeLimit, float amount)
        {
            var thighAxis = (knee.position - thigh.position).normalized;
            var thighTarget = Vector3.RotateTowards(-up, thighAxis, thighLimit * Mathf.Deg2Rad, 0);
            var heelRotation = foot.rotation;
            thigh.rotation = Quaternion.Slerp(Quaternion.identity, Quaternion.FromToRotation(thighAxis, thighTarget), amount) * thigh.rotation;
            var shinAxis = (foot.position - knee.position).normalized;
            var shinTarget = Vector3.RotateTowards((knee.position - thigh.position).normalized, shinAxis, kneeLimit * Mathf.Deg2Rad, 0);
            knee.rotation = Quaternion.Slerp(Quaternion.identity, Quaternion.FromToRotation(shinAxis, shinTarget), amount) * knee.rotation;
            foot.rotation = heelRotation;
        }
    }

    const float Gravity = 8.4f;
    float vertical, actionTime;
    int oneShot = -1;
    float groundLift, gaitSoleLift;
    Vector3 rigRest;
    Animator animator;
    Leg[] legs;
    SkinnedMeshRenderer skin;
    SkinnedMeshRenderer[] otherSkins;
    string lowestSkin;
    Mesh scratch;
    int[][] soles;
    readonly List<Vector3> meshPoints = new();
    PlayableGraph graph;
    AnimationClipPlayable animation;
    Vector3 handoffLook;
    S0HitTransition impact;
    S0Ragdoll ragdoll;
    S4CrowdTunicCollision fitted;
    S0HitTransition.Handoff handoff;
    readonly WaitForEndOfFrame frameEnd = new();
    readonly Collider[] contacts = new Collider[4];
    MaterialPropertyBlock hitAppearance;
    AttackReceipt strike;
    S4HanLiSwordGrip swordGripPose;
    WangChanRobeFit robeFit;
    float clothAmount;
    Vector3 previousStart, previousTip;
    bool hasPreviousStrike;
    bool frontView;

    public static string Digest(string path)
    {
        using var contents = File.OpenRead(path);
        using var hash = SHA256.Create();
        return string.Concat(hash.ComputeHash(contents).Select(value => value.ToString("x2")));
    }

    IEnumerator Start()
    {
        Application.runInBackground = true;
        animator = display.motionAnimator;
        skin = display.skin;
        otherSkins = model.GetComponentsInChildren<SkinnedMeshRenderer>().Where(part => part != skin).ToArray();
        rigRest = display.motionRig.localPosition;
        legs = new[] { new Leg(animator, true), new Leg(animator, false) };
        scratch = new Mesh();
        soles = SelectSoles();
        if (swordHandle) swordGripPose = new S4HanLiSwordGrip(skin);
        if (character == "wang-chan")
            robeFit = new WangChanRobeFit(model, animator.GetBoneTransform(HumanBodyBones.Hips),
                otherSkins.Single(part => part.name == "WangChan_00"), skin);
        var args = Environment.GetCommandLineArgs();
        frontView = args.Contains("-s4GameFrontView");
        display.ResetMotion();
        SetCamera();
        var at = Array.IndexOf(args, "-hanLiGameOutput");
        if (at < 0)
        {
            yield return Manual();
            yield break;
        }
        var path = args[at + 1];
        Directory.CreateDirectory(Path.Combine(path, "frames"));
        yield return Capture(path);
    }

    IEnumerator Capture(string path)
    {
        var receipt = new Receipt { unity = Application.unityVersion, graphics = SystemInfo.graphicsDeviceType.ToString(),
            character = character, cameraAngle = frontView ? "front-oblique" : "rear-oblique",
            sourceSha256 = sourceSha256, clipNames = ClipNames, clipHashes = clipHashes };
        Physics.simulationMode = SimulationMode.Script;
        Time.captureFramerate = 30;
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = 30;
        for (var i = 0; i < 5; i++) yield return frameEnd;
        var start = Time.realtimeSinceStartupAsDouble;
        for (var index = 0; index < Frames; index++)
        {
            var row = new Frame { frame = index, seconds = index * Step };
            Texture2D screenshot = null;
            try
            {
                var speed = index >= 22 && index < 64 ? S4LandmarkHanLiDisplay.WalkMetersPerSecond
                    : index >= 64 && index < JumpAt ? S4LandmarkHanLiDisplay.RunMetersPerSecond
                    : index >= JumpAt && index < JumpAt + 20 ? 1.55f
                    : index >= WallAt && index < WallAt + 28 || index >= SwingAt + 62 && index < HitAt - 3
                    ? S4LandmarkHanLiDisplay.WalkMetersPerSecond : 0f;
                if (index == JumpAt) Begin(3);
                if (index == SwingAt) Begin(4);
                if (index == HitAt) Begin(5);
                var requested = index >= WallAt + 28 && index < SwingAt
                    ? Vector3.back * S4LandmarkHanLiDisplay.WalkMetersPerSecond : Vector3.forward * speed;
                Tick(requested, Step, row);
                if (ragdoll != null)
                {
                    for (int substep = 0; substep < FallSubsteps; substep++)
                        Physics.Simulate(Step / FallSubsteps);
                    row.ragdollGroundM = ragdoll.shapes.Min(shape => shape.bounds.min.y);
                    row.supportM = ReadGround(out row.soleLeftM, out row.soleRightM, out row.meshGroundM, out row.floorRay);
                    row.lowestSkin = lowestSkin;
                }
                row.cameraOccluded = SetCamera();
            }
            catch (Exception error) { receipt.error = error.ToString(); }
            if (!string.IsNullOrEmpty(receipt.error)) break;
            yield return frameEnd;
            try
            {
                row.elapsedWallSeconds = (float)(Time.realtimeSinceStartupAsDouble - start);
                screenshot = ScreenCapture.CaptureScreenshotAsTexture();
                File.WriteAllBytes(Path.Combine(path, "frames", $"{index:0000}.jpg"), screenshot.EncodeToJPG(94));
                receipt.samples.Add(row);
            }
            catch (Exception error) { receipt.error = error.ToString(); }
            finally { if (screenshot) Destroy(screenshot); }
            if (!string.IsNullOrEmpty(receipt.error)) break;
        }
        receipt.frames = receipt.samples.Count;
        receipt.ragdollBones = handoff.bones;
        receipt.fittedShapes = fitted?.Count ?? 0;
        receipt.fallSubsteps = FallSubsteps;
        receipt.handoffPositionM = handoff.positionJumpMetres;
        receipt.handoffRotationDegrees = handoff.rotationJumpDegrees;
        receipt.inheritedSpeed = handoff.maximumInheritedSpeed;
        receipt.fps = 30;
        if (swordHandle) receipt.sword = strike;
        if (palmHand) receipt.palm = strike;
        receipt.captured = receipt.frames == Frames && !Application.isEditor &&
            SystemInfo.graphicsDeviceType == GraphicsDeviceType.Metal && string.IsNullOrEmpty(receipt.error);
        File.WriteAllText(Path.Combine(path, "gameplay.json"), JsonUtility.ToJson(receipt, true));
        Application.Quit(receipt.captured ? 0 : 1);
    }

    IEnumerator Manual()
    {
        while (true)
        {
            var keys = Keyboard.current;
            if (keys != null)
            {
                if (keys.escapeKey.wasPressedThisFrame) Application.Quit();
                if (keys.rKey.wasPressedThisFrame) ResetActor();
                if (oneShot < 0)
                {
                    if (keys.spaceKey.wasPressedThisFrame && controller.isGrounded) Begin(3);
                    else if (keys.jKey.wasPressedThisFrame) Begin(4);
                    else if (keys.hKey.wasPressedThisFrame) Begin(5);
                }
                var speed = keys.leftShiftKey.isPressed ? S4LandmarkHanLiDisplay.RunMetersPerSecond : S4LandmarkHanLiDisplay.WalkMetersPerSecond;
                var direction = new Vector3((keys.dKey.isPressed ? 1 : 0) - (keys.aKey.isPressed ? 1 : 0), 0,
                    (keys.wKey.isPressed ? 1 : 0) - (keys.sKey.isPressed ? 1 : 0));
                if (direction.sqrMagnitude > 0 && oneShot < 0) display.Face(direction);
                Tick(direction.normalized * speed, Time.deltaTime, null);
                SetCamera();
            }
            yield return null;
        }
    }

    void Begin(int index)
    {
        if (oneShot >= 0) return;
        ClearGaitSoleLift();
        oneShot = index;
        actionTime = 0;
        groundLift = 0;
        display.SetOnSword(true);
        if (index == 4 && attackTarget)
        {
            strike = new AttackReceipt
            {
                sourceSha256 = swordHandle ? swordSha256 : clipHashes[index],
                gripVertices = swordGripPose?.AffectedVertices ?? 0,
            };
            hasPreviousStrike = false;
            swordGripPose?.SetEnabled(true);
            if (swordHandle) swordHandle.gameObject.SetActive(true);
            var near = palmHand ? new Vector3(.42f, 1.28f, .69f) : new Vector3(.72f, 1.05f, .61f);
            attackTarget.transform.position = transform.position + model.TransformDirection(near);
            attackMiss.transform.position = transform.position + model.TransformDirection(new Vector3(-2.4f, near.y, near.z));
            attackTarget.gameObject.SetActive(true);
            attackMiss.gameObject.SetActive(true);
            attackTarget.GetComponent<Renderer>().SetPropertyBlock(null);
        }
        if (index == 5)
        {
            handoffLook = model.forward;
            impact = S0HitTransition.Create(model, animator, clips[index]);
            if (impact == null) throw new InvalidOperationException("受击动作无法接到正式韩立。");
            return;
        }
        graph = PlayableGraph.Create("Han Li one-shot");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        animation = AnimationClipPlayable.Create(graph, clips[index]);
        animation.SetSpeed(0);
        AnimationPlayableOutput.Create(graph, clips[index].name, animator).SetSourcePlayable(animation);
        graph.Play();
        if (index == 3) vertical = 2.45f;
    }

    void Tick(Vector3 requested, float dt, Frame row)
    {
        if (dt <= 0) return;
        ClearGaitSoleLift();
        var speed = requested.magnitude;
        var start = transform.position;
        var move = requested;
        var flags = CollisionFlags.None;
        var active = oneShot;
        if (active is 4 or 5) move = Vector3.zero;
        if (active == 3 && move.magnitude > 1.55f) move = move.normalized * 1.55f;
        if (ragdoll == null)
        {
            vertical = Mathf.Max(-7f, vertical - Gravity * dt);
            flags = controller.Move((move + Vector3.up * vertical) * dt);
            if ((flags & CollisionFlags.Below) != 0 && vertical < 0) vertical = -2f;
        }
        if (active < 0)
        {
            display.AdvanceMotion(((flags & CollisionFlags.Sides) == 0 ? speed : 0), dt);
            if (character == "wang-chan" && (flags & CollisionFlags.Below) != 0)
            {
                var support = ReadGround(out _, out _, out _, out _, wholeCostume: false);
                if (support < -.020f)
                {
                    gaitSoleLift = Mathf.Min(.040f, -.010f - support);
                    display.motionRig.localPosition += Vector3.up * gaitSoleLift;
                }
            }
        }
        else
        {
            actionTime += dt;
            if (active == 5)
            {
                if (ragdoll == null && actionTime < impact.HandoffSeconds) impact.Sample(actionTime);
                else if (ragdoll == null)
                {
                    controller.enabled = false;
                    ragdoll = impact.Transfer(out handoff);
                    if (ragdoll == null) throw new InvalidOperationException("受击动作未能交接到物理碰撞。");
                    fitted = S4CrowdTunicCollision.FitFullBody(ragdoll, otherSkins.Prepend(skin).ToArray());
                    Physics.SyncTransforms();
                }
            }
            else
            {
                display.motionRig.localPosition = rigRest;
                var clipTime = Mathf.Min(clips[active].length, actionTime + (active == 3 ? .42f : 0));
                animation.SetTime(clipTime);
                graph.Evaluate(0);
                if (row != null) row.clipSeconds = clipTime;
                if (active == 3)
                {
                    if (row != null)
                    {
                        row.thighBefore = legs.Max(leg => leg.Thigh(model.up));
                        row.kneeBefore = legs.Max(leg => leg.Knee());
                    }
                    foreach (var leg in legs) leg.Limit(model.up, 39, 68, 1);
                    if (row != null)
                    {
                        row.thighAfter = legs.Max(leg => leg.Thigh(model.up));
                        row.kneeAfter = legs.Max(leg => leg.Knee());
                    }
                }
                var clearance = ReadGround(out _, out _, out _, out _, wholeCostume: false);
                var liftTarget = Mathf.Clamp(.012f - clearance, 0, .24f);
                groundLift = Mathf.MoveTowards(groundLift, liftTarget, 2.4f * dt);
                display.motionRig.localPosition = rigRest + Vector3.up * groundLift;
                if (active == 4 && attackTarget) MeasureAttack(row, clipTime);
                if (active == 3 && actionTime >= 1.10f && controller.isGrounded || active == 4 && clipTime >= clips[4].length)
                    EndOneShot();
            }
        }
        if (robeFit != null)
        {
            var goal = active < 0 && speed > 3.8f ? 1f : 0f;
            clothAmount = Mathf.MoveTowards(clothAmount, goal, dt * 15);
            if (ragdoll != null) clothAmount = 0;
            robeFit.Apply(clothAmount);
        }
        if (row == null) return;
        row.x = transform.position.x;
        row.y = transform.position.y;
        row.z = transform.position.z;
        row.requestedMoveM = move.magnitude * dt;
        row.actualMoveM = Vector3.ProjectOnPlane(transform.position - start, Vector3.up).magnitude;
        row.grounded = (flags & CollisionFlags.Below) != 0;
        row.blocked = (flags & CollisionFlags.Sides) != 0 && Vector3.Dot(move, model.forward) > .5f;
        row.ragdoll = ragdoll != null;
        row.airborne = active == 3 && !row.grounded;
        row.action = row.ragdoll ? "ragdoll" : active >= 0 ? ClipNames[active] :
            row.blocked ? "wall" : speed > 3.8f ? "run" : speed > .25f ? "walk" : "idle";
        row.clip = active >= 0 ? ClipNames[active] : display.CurrentMotion;
        if (!row.ragdoll)
        {
            row.supportM = ReadGround(out row.soleLeftM, out row.soleRightM, out row.meshGroundM, out row.floorRay);
            row.lowestSkin = lowestSkin;
        }
        row.capsuleGroundM = transform.position.y - floor.bounds.max.y;
        row.plantedFeet = display.PlantedFeet;
        row.plantDriftM = display.PlantAnchorDrift;
        row.gaitSoleLiftM = gaitSoleLift;
    }

    void ClearGaitSoleLift()
    {
        if (gaitSoleLift <= 0) return;
        display.motionRig.localPosition -= Vector3.up * gaitSoleLift;
        gaitSoleLift = 0;
    }

    void MeasureAttack(Frame row, float clipTime)
    {
        Vector3 start, tip;
        float radius;
        var active = palmHand ? clipTime is >= .82f and <= 1.15f : clipTime is >= .4f and <= 1.45f;
        if (palmHand)
        {
            start = palmHand.position;
            tip = start + model.forward * .46f;
            radius = .11f;
            palmTrail.enabled = active;
            palmTrail.SetPosition(0, start);
            var visibleTip = tip;
            if (active)
            {
                Physics.SyncTransforms();
                if (attackTarget.Raycast(new Ray(start, model.forward), out var surface, .46f))
                    visibleTip = surface.point;
            }
            palmTrail.SetPosition(1, visibleTip);
            if (row != null) { row.palmStart = start; row.palmEnd = tip; }
        }
        else
        {
            var grip = swordGrip.position;
            tip = swordTip.position;
            start = Vector3.Lerp(grip, tip, .105f);
            var palm = swordHandle.parent.TransformPoint(swordPalmLocal);
            strike.maximumGripErrorM = Mathf.Max(strike.maximumGripErrorM, (palm - grip).magnitude);
            radius = .026f;
            if (row != null) { row.bladeStart = start; row.bladeTip = tip; }
        }
        if (hasPreviousStrike)
        {
            strike.tipTravelM += Vector3.Distance(previousTip, tip);
            if (active)
            {
                var travel = Mathf.Max(Vector3.Distance(previousStart, start), Vector3.Distance(previousTip, tip));
                int steps = Mathf.Max(1, Mathf.CeilToInt(travel / .025f));
                bool targetContact = false, missContact = false;
                Physics.SyncTransforms();
                for (int step = 1; step <= steps; step++)
                {
                    float fraction = step / (float)steps;
                    int count = Physics.OverlapCapsuleNonAlloc(Vector3.Lerp(previousStart, start, fraction),
                        Vector3.Lerp(previousTip, tip, fraction), radius, contacts, 1 << 10, QueryTriggerInteraction.Collide);
                    for (int i = 0; i < count; i++)
                    {
                        targetContact |= contacts[i] == attackTarget;
                        missContact |= contacts[i] == attackMiss;
                    }
                }
                if (targetContact)
                {
                    strike.contactFrames++;
                    if (strike.hits == 0)
                    {
                        strike.hits = 1;
                        strike.hitFrame = row?.frame ?? -1;
                        strike.targetHp -= 24;
                        hitAppearance ??= new MaterialPropertyBlock();
                        hitAppearance.SetColor("_BaseColor", new Color(.63f, .20f, .10f));
                        attackTarget.GetComponent<Renderer>().SetPropertyBlock(hitAppearance);
                    }
                }
                if (missContact) strike.missContacts++;
            }
        }
        previousStart = start;
        previousTip = tip;
        hasPreviousStrike = true;
    }

    int[][] SelectSoles()
    {
        var desired = new[]
        {
            new[] { HumanBodyBones.LeftFoot, HumanBodyBones.LeftToes },
            new[] { HumanBodyBones.RightFoot, HumanBodyBones.RightToes },
        }.Select(side => side.Select(bone => Array.IndexOf(skin.bones, animator.GetBoneTransform(bone))).ToHashSet()).ToArray();
        skin.BakeMesh(scratch);
        var positions = scratch.vertices;
        var counts = skin.sharedMesh.GetBonesPerVertex();
        var weights = skin.sharedMesh.GetAllBoneWeights();
        var samples = new[] { new List<int>(), new List<int>() };
        var cursor = 0;
        for (var index = 0; index < counts.Length; index++)
        {
            var footWeight = Vector2.zero;
            for (var influence = 0; influence < counts[index]; influence++, cursor++)
            {
                var entry = weights[cursor];
                for (var side = 0; side < samples.Length; side++)
                    if (desired[side].Contains(entry.boneIndex)) footWeight[side] += entry.weight;
            }
            if (skin.transform.TransformPoint(positions[index]).y > .052f) continue;
            for (var side = 0; side < samples.Length; side++)
                if (footWeight[side] > .65f) samples[side].Add(index);
        }
        if (samples.Any(group => group.Count < 20)) throw new InvalidOperationException("双鞋底采样不足。");
        return samples.Select(group => group.ToArray()).ToArray();
    }

    float ReadGround(out float left, out float right, out float mesh, out bool found, bool wholeCostume = true)
    {
        found = floor.Raycast(new Ray(transform.position + Vector3.up, Vector3.down), out var contact, 2.6f);
        var floorY = found ? contact.point.y : floor.bounds.max.y;
        skin.BakeMesh(scratch);
        scratch.GetVertices(meshPoints);
        var toWorld = skin.localToWorldMatrix;
        left = right = mesh = float.PositiveInfinity;
        for (var index = 0; index < meshPoints.Count; index++)
            mesh = Mathf.Min(mesh, toWorld.MultiplyPoint3x4(meshPoints[index]).y - floorY);
        foreach (var index in soles[0]) left = Mathf.Min(left, toWorld.MultiplyPoint3x4(meshPoints[index]).y - floorY);
        foreach (var index in soles[1]) right = Mathf.Min(right, toWorld.MultiplyPoint3x4(meshPoints[index]).y - floorY);
        lowestSkin = skin.name;
        if (wholeCostume)
        {
            foreach (var part in otherSkins)
            {
                if (robeFit != null && clothAmount > 0 && part == robeFit.Source)
                    robeFit.Current.GetVertices(meshPoints);
                else
                {
                    part.BakeMesh(scratch);
                    scratch.GetVertices(meshPoints);
                }
                var matrix = part.localToWorldMatrix;
                foreach (var point in meshPoints)
                {
                    float height = matrix.MultiplyPoint3x4(point).y - floorY;
                    if (height >= mesh) continue;
                    mesh = height;
                    lowestSkin = part.name;
                }
            }
        }
        return Mathf.Min(left, right);
    }

    bool SetCamera()
    {
        var direction = ragdoll == null ? model.forward : handoffLook;
        var place = transform.position + Vector3.up * .85f;
        float depth = frontView ? 2.35f : -2.35f;
        var offset = Quaternion.LookRotation(direction) * new Vector3(3.85f, 1.16f, depth);
        if (Physics.Linecast(place, place + offset, 1 << 8, QueryTriggerInteraction.Ignore))
            offset = Quaternion.LookRotation(direction) * new Vector3(-3.85f, 1.16f, depth);
        if (frontView && Physics.Linecast(place, place + offset, 1 << 8, QueryTriggerInteraction.Ignore))
            offset = Quaternion.LookRotation(direction) * new Vector3(3.85f, 1.16f, -2.35f);
        cameraView.transform.position = place + offset;
        cameraView.transform.LookAt(place, Vector3.up);
        return Physics.Linecast(place, cameraView.transform.position, 1 << 8, QueryTriggerInteraction.Ignore);
    }

    void EndOneShot()
    {
        if (graph.IsValid()) graph.Destroy();
        display.motionRig.localPosition = rigRest;
        display.SetOnSword(false);
        swordGripPose?.SetEnabled(false);
        if (swordHandle) swordHandle.gameObject.SetActive(false);
        if (palmTrail) palmTrail.enabled = false;
        if (attackTarget)
        {
            attackTarget.gameObject.SetActive(false);
            attackMiss.gameObject.SetActive(false);
        }
        oneShot = -1;
    }

    void ResetActor()
    {
        clothAmount = 0;
        robeFit?.Apply(0);
        ClearGaitSoleLift();
        fitted?.Dispose();
        fitted = null;
        ragdoll?.Dispose();
        ragdoll = null;
        impact?.Dispose();
        impact = null;
        controller.enabled = false;
        transform.position = Vector3.zero;
        controller.enabled = true;
        vertical = 0;
        EndOneShot();
    }

    void OnDestroy()
    {
        swordGripPose?.Dispose();
        robeFit?.Dispose();
        fitted?.Dispose();
        fitted = null;
        ragdoll?.Dispose();
        impact?.Dispose();
        if (graph.IsValid()) graph.Destroy();
        if (scratch) Destroy(scratch);
    }
}

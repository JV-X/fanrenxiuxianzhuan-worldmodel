using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;

public sealed class S4LandmarkHuanglong : MonoBehaviour
{
    public Camera cameraView;
    public S4LandmarkCamera followCamera;
    public CharacterController actor;
    public Transform map, discFocus, discGrip;
    public Transform[] towerEmitters;
    public Collider stoneWall;
    public BoxCollider shield;
    public MeshRenderer shieldVisual;
    public Light shieldLight, discLight;
    public S4LandmarkHuangling huangling;
    public S4LandmarkTianlan tianlan;
    public S4LandmarkHanLiDisplay hanLiDisplay;
    public Material beamMaterial;
    public Vector3[] route;
    public TextAsset inputsSha;
    public int solidNodes;
    public bool embedded;

    [Serializable]
    sealed class Report
    {
        public string mode = "huanglong-defense";
        public string status = "FAIL";
        public string error, unityVersion, graphicsDevice, inputsSha256;
        public bool standalonePlayer, seamPass, farDiscRejected, nearOpens, nearCloses, routePass, shieldPass, stoneOcclusionPass;
        public bool actorBlocked, actorPassedOpenGate, closedBeamSync, openBeamSync, recloseRayBlocked;
        public int width, height, solidNodes, towerCount, shieldChangedPixels, cameraOverlaps, cameraCorrections, groundMisses;
        public int waypointsReached, walkingFrames;
        public float metersWalked, maxGroundGapMeters, averageFps, p95Milliseconds, p99Milliseconds;
        public float closedActorStopMeters, openRayTravelMeters, blockedRayMeters, stoneCameraDesired, stoneCameraActual;
        public float discAnchorSpacingMeters, maxTowerBeamOriginError;
        public string[] support;
        public List<string> screenshots = new();
        public S4LandmarkHuangling.Audit huanglingDing;
        public S4LandmarkTianlan.Audit tianlanAvatar;
        public HanLiDisplayAudit hanLiDisplay;
        public HanLiMotionAudit hanLiMotion;
    }

    [Serializable]
    sealed class HanLiDisplayAudit
    {
        public string sha256, screenshot;
        public bool pass, originalController, onlyFormalSkin;
        public int triangles, bones, visiblePixels;
    }

    [Serializable]
    sealed class HanLiMotionAudit
    {
        public S4LandmarkHanLiDisplay.MotionSource[] clips;
        public bool pass, humanoid, rootMotionDisabled;
        public string settledState;
        public List<HanLiMotionPhase> phases = new();
    }

    [Serializable]
    sealed class HanLiMotionPhase
    {
        public string state, screenshot;
        public float meters, stateTime, footTravel;
    }

    const float InteractionRadius = 2.2f;
    const float WalkSpeed = 6.3f;
    static readonly Vector3 ShieldEye = new(-.58f, 2.83f, 6.66f);
    static readonly Vector3 ShieldTarget = new(0, 2.49f, -5.82f);
    readonly List<LineRenderer> towerBeams = new();
    bool testing;
    Vector3 facing = Vector3.back;

    void Start()
    {
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        Application.runInBackground = true;
        foreach (var emitter in towerEmitters)
        {
            AddBeam(emitter, 18.2f, .59f, new Color(.33f, .75f, 1f, .79f));
            AddBeam(emitter, 17.6f, .16f, new Color(.76f, .96f, 1f, .98f));
        }
        SetWard(true);
        if (embedded)
            return;
        Physics.SyncTransforms();
        Place(route[0]);
        Follow();
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4LandmarkOutput");
        testing = index >= 0 && index + 1 < args.Length;
        if (testing)
            StartCoroutine(Accept(args[index + 1]));
    }

    void Update()
    {
        if (embedded || testing || Keyboard.current == null)
            return;
        var keyboard = Keyboard.current;
        if (keyboard.rKey.wasPressedThisFrame)
        {
            Place(route[0]);
            facing = Vector3.back;
            SetWard(true);
            if (huangling)
                huangling.ResetEffect();
            if (tianlan)
                tianlan.ResetEncounter();
        }
        if (tianlan)
        {
            tianlan.Advance(Mathf.Min(Time.unscaledDeltaTime, .05f));
            HandleTianlan(keyboard);
        }
        if (keyboard.eKey.wasPressedThisFrame)
            ToggleNearby();
        if (huangling && keyboard.tKey.wasPressedThisFrame)
            huangling.TryPlay(actor.transform.position);
        var direction = new Vector3((keyboard.dKey.isPressed ? 1 : 0) - (keyboard.aKey.isPressed ? 1 : 0),
            0, (keyboard.wKey.isPressed ? 1 : 0) - (keyboard.sKey.isPressed ? 1 : 0)).normalized;
        if (direction.sqrMagnitude > .01f)
            facing = direction;
        MoveWithInput(direction, keyboard.leftShiftKey.isPressed, Mathf.Min(Time.deltaTime, .052f));
        if (actor.transform.position.y < -2.2f)
            Place(route[0]);
        Follow();
    }

    void OnGUI()
    {
        if (!embedded && !testing)
        {
            var action = InReach() ? "    E" : huangling && huangling.InReach(actor.transform.position) ? "    T" : "";
            GUI.Box(new Rect(14, 14, 237, 32), "W A S D" + action + "    R");
            if (tianlan)
                tianlan.DrawPrompt(actor.transform.position);
        }
    }

    internal void HandleTianlan(Keyboard keyboard)
    {
        var feet = actor.transform.position;
        if (keyboard.digit1Key.wasPressedThisFrame) tianlan.Select(0, feet);
        if (keyboard.digit2Key.wasPressedThisFrame) tianlan.Select(1, feet);
        if (keyboard.digit3Key.wasPressedThisFrame) tianlan.Select(2, feet);
        if (keyboard.uKey.wasPressedThisFrame) tianlan.TryBegin(feet);
    }

    bool InReach()
    {
        var spacing = actor.transform.position - discFocus.position;
        return Flat(spacing).sqrMagnitude <= InteractionRadius * InteractionRadius && Mathf.Abs(spacing.y) < 1.52f;
    }

    internal bool ToggleNearby()
    {
        if (!InReach())
            return false;
        SetWard(!shield.enabled);
        Physics.SyncTransforms();
        return true;
    }

    internal bool WardInSync => shieldVisual.enabled == shield.enabled && towerBeams.Count == 6
        && towerBeams.All(beam => beam.enabled == shield.enabled) && shieldLight.enabled == shield.enabled;

    internal void ResetWard() => SetWard(true);

    internal IEnumerable<YieldInstruction> CheckHuangling(S4LandmarkHuangling.Audit audit, string output) =>
        huangling.Measure(audit, cameraView, actor, followCamera.blockingLayers, this, output);

    void SetWard(bool closed)
    {
        shield.enabled = closed;
        shieldVisual.enabled = closed;
        foreach (var beam in towerBeams)
            beam.enabled = closed;
        shieldLight.enabled = closed;
        discLight.intensity = closed ? 5.4f : 2.1f;
    }

    void AddBeam(Transform anchor, float length, float width, Color color)
    {
        var beam = new GameObject("Formation tower beam").AddComponent<LineRenderer>();
        beam.transform.SetParent(anchor, false);
        beam.sharedMaterial = beamMaterial;
        beam.useWorldSpace = false;
        beam.positionCount = 2;
        beam.SetPosition(0, Vector3.zero);
        beam.SetPosition(1, Vector3.up * length);
        beam.widthMultiplier = width;
        beam.widthCurve = new AnimationCurve(new Keyframe(0, 1), new Keyframe(.69f, .92f), new Keyframe(1, .04f));
        beam.colorGradient = new Gradient
        {
            colorKeys = new[] { new GradientColorKey(color, 0), new GradientColorKey(color, 1) },
            alphaKeys = new[] { new GradientAlphaKey(color.a, 0), new GradientAlphaKey(.84f * color.a, .65f),
                new GradientAlphaKey(0, 1) }
        };
        beam.shadowCastingMode = ShadowCastingMode.Off;
        beam.receiveShadows = false;
        towerBeams.Add(beam);
    }

    IEnumerator Accept(string output)
    {
        Directory.CreateDirectory(output);
        var report = new Report
        {
            standalonePlayer = !Application.isEditor, unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(), width = Screen.width, height = Screen.height,
            inputsSha256 = inputsSha.text.Trim(), towerCount = towerEmitters.Length, solidNodes = solidNodes
        };
        using var test = Measure(output, report).GetEnumerator();
        for (;;)
        {
            YieldInstruction wait;
            try
            {
                if (!test.MoveNext())
                    break;
                wait = test.Current;
            }
            catch (Exception error)
            {
                report.error = error.ToString();
                break;
            }
            yield return wait;
        }
        if (report.standalonePlayer && report.graphicsDevice == "Metal" && report.seamPass && report.routePass
            && report.shieldPass && report.stoneOcclusionPass && report.towerCount == 3
            && (!huangling || report.huanglingDing is { pass: true })
            && (!tianlan || report.tianlanAvatar is { pass: true })
            && (!hanLiDisplay || (report.hanLiDisplay is { pass: true } && report.hanLiMotion is { pass: true }))
            && string.IsNullOrEmpty(report.error))
            report.status = "PASS";
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true));
        Debug.Log($"S4 黄龙山边关阵区验收 {report.status}。");
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    IEnumerable<YieldInstruction> Measure(string output, Report report)
    {
        report.farDiscRejected = !ToggleNearby() && shield.enabled;
        report.discAnchorSpacingMeters = Vector3.Distance(discGrip.position, discFocus.position);
        report.maxTowerBeamOriginError = towerBeams.Max(beam =>
            Vector3.Distance(beam.transform.TransformPoint(beam.GetPosition(0)), beam.transform.parent.position));
        report.closedBeamSync = shieldVisual.enabled && towerBeams.Count == 6 && towerBeams.All(beam => beam.enabled)
            && report.discAnchorSpacingMeters > .01f && report.maxTowerBeamOriginError < .002f;
        report.seamPass = Ground(Vector3.forward * 33.2f, out var before) && Ground(Vector3.forward * 30.8f, out var after)
            && !before.collider.transform.IsChildOf(map) && after.collider.transform.IsChildOf(map)
            && Mathf.Abs(before.point.y - after.point.y) < .03f;
        CheckStoneOcclusion(report);
        Show(new Vector3(-11.5f, 17.7f, 19.7f), new Vector3(-.55f, 3.15f, -4.2f));
        yield return new WaitForEndOfFrame();
        Capture(output, report, "01-bridge-and-frontline");
        var actorMeshes = actor.GetComponentsInChildren<Renderer>();
        foreach (var mesh in actorMeshes)
            mesh.enabled = false;
        Show(ShieldEye, ShieldTarget);
        yield return null;
        yield return new WaitForEndOfFrame();
        var closedImage = Capture(output, report, "02-shield-closed");
        foreach (var mesh in actorMeshes)
            mesh.enabled = true;

        var path = route.Concat(route.Reverse().Skip(1).Take(4)).ToList();
        var support = new HashSet<string>();
        var samples = new List<float>();
        var goal = 1;
        var elapsed = 0f;
        var start = Time.realtimeSinceStartupAsDouble;
        var lastFrame = start;
        var opened = false;
        var cameraStart = followCamera.ObstructionCorrections;
        var shieldFront = shield.bounds.max.z;
        var shieldBack = shield.bounds.min.z;
        while (goal < path.Count && Time.realtimeSinceStartupAsDouble - start < 23f)
        {
            yield return null;
            var now = Time.realtimeSinceStartupAsDouble;
            samples.Add((float)(now - lastFrame) * 1000);
            lastFrame = now;
            elapsed += Mathf.Min(Time.unscaledDeltaTime, .055f);
            while (elapsed >= .018f && goal < path.Count)
            {
                elapsed -= .018f;
                var at = actor.transform.position;
                var delta = Flat(path[goal] - at);
                if (delta.magnitude < .095f)
                {
                    goal++;
                    continue;
                }
                facing = delta.normalized;
                MoveActor(facing * Mathf.Min(WalkSpeed * .018f, delta.magnitude) + Vector3.down * .135f, .018f);
                var next = actor.transform.position;
                report.metersWalked += Flat(next - at).magnitude;
                if (opened && next.z < shieldBack - .8f)
                    report.actorPassedOpenGate = true;
                if (Ground(next, out var hit))
                {
                    support.Add(hit.collider.name);
                    report.maxGroundGapMeters = Mathf.Max(report.maxGroundGapMeters, next.y - hit.point.y);
                }
                else
                    report.groundMisses++;
            }

            Follow();
            if (Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius - .022f,
                    followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
                report.cameraOverlaps++;
            if (!opened && InReach())
            {
                CheckClosedShield(report, shieldFront);
                report.nearOpens = ToggleNearby() && !shield.enabled;
                report.openBeamSync = !shieldVisual.enabled && towerBeams.All(beam => !beam.enabled);
                var blocked = Physics.Raycast(new Vector3(0, 1.73f, shieldFront + 2.4f), Vector3.back,
                    out var hit, 5f, followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
                report.openRayTravelMeters = blocked ? hit.distance : 5f;
                opened = report.nearOpens;
                foreach (var mesh in actorMeshes)
                    mesh.enabled = false;
                Show(ShieldEye, ShieldTarget);
                yield return null;
                yield return new WaitForEndOfFrame();
                var openImage = Capture(output, report, "03-shield-open");
                report.shieldChangedPixels = Difference(closedImage, openImage);
                var focus = discFocus.position;
                Show(focus + new Vector3(-.76f, .94f, 1.20f), focus);
                yield return null;
                yield return new WaitForEndOfFrame();
                Capture(output, report, "04-qianyin-disc");
                foreach (var mesh in actorMeshes)
                    mesh.enabled = true;
                lastFrame = Time.realtimeSinceStartupAsDouble;
            }
        }

        report.waypointsReached = goal;
        report.cameraCorrections = followCamera.ObstructionCorrections - cameraStart;
        report.support = support.OrderBy(x => x).ToArray();
        report.walkingFrames = samples.Count;
        if (samples.Count != 0)
        {
            samples.Sort();
            report.averageFps = 1000 / samples.Average();
            report.p95Milliseconds = samples[Mathf.CeilToInt(samples.Count * .95f) - 1];
            report.p99Milliseconds = samples[Mathf.CeilToInt(samples.Count * .99f) - 1];
        }
        report.routePass = goal == path.Count && support.Contains("Solid_HuanglongBridge") && support.Contains("Solid_HuanglongCourt")
            && support.Contains("Solid_HuanglongApproach") && report.groundMisses == 0 && report.cameraOverlaps == 0
            && report.maxGroundGapMeters < .34f && report.averageFps >= 60;
        report.nearCloses = InReach() && ToggleNearby() && shield.enabled;
        report.recloseRayBlocked = Physics.Raycast(new Vector3(0, 1.73f, shieldFront + 2.4f), Vector3.back,
            out var closedHit, 5f, followCamera.blockingLayers, QueryTriggerInteraction.Ignore) && closedHit.collider == shield;
        report.shieldPass = report.actorBlocked && report.actorPassedOpenGate && report.blockedRayMeters > 2
            && report.openRayTravelMeters >= 4.95f && report.farDiscRejected && report.nearOpens && report.nearCloses
            && report.recloseRayBlocked && report.closedBeamSync && report.openBeamSync && report.shieldChangedPixels >= 1500;
        Show(new Vector3(9.7f, 12.6f, -20.3f), new Vector3(0, 2.9f, -8.7f));
        yield return null;
        yield return new WaitForEndOfFrame();
        Capture(output, report, "05-towers-and-formation-nodes");
        if (huangling)
        {
            report.huanglingDing = new S4LandmarkHuangling.Audit();
            foreach (var wait in CheckHuangling(report.huanglingDing, output))
                yield return wait;
        }
        if (tianlan)
        {
            report.tianlanAvatar = new S4LandmarkTianlan.Audit();
            foreach (var wait in tianlan.Measure(report.tianlanAvatar, this, cameraView, actor, output))
                yield return wait;
        }
        if (hanLiDisplay)
            foreach (var wait in CheckHanLi(output, report))
                yield return wait;
    }

    void CheckClosedShield(Report report, float front)
    {
        if (Physics.Raycast(new Vector3(0, 1.73f, front + 2.4f), Vector3.back, out var hit, 5f,
                followCamera.blockingLayers, QueryTriggerInteraction.Ignore) && hit.collider == shield)
            report.blockedRayMeters = hit.distance;
        var restore = actor.transform.position;
        Place(new Vector3(0, .65f, front + 1.88f));
        var sides = false;
        for (var index = 0; index < 19; index++)
            sides |= (actor.Move(Vector3.back * .21f + Vector3.down * .105f) & CollisionFlags.Sides) != 0;
        report.closedActorStopMeters = actor.transform.position.z - front;
        report.actorBlocked = sides && report.closedActorStopMeters is >= .14f and <= .42f;
        Place(restore);
    }

    IEnumerable<YieldInstruction> CheckHanLi(string output, Report report)
    {
        var skin = hanLiDisplay.skin;
        var display = new HanLiDisplayAudit
        {
            sha256 = hanLiDisplay.sha256,
            bones = skin.bones.Length,
            triangles = Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                .Sum(index => (int)skin.sharedMesh.GetIndexCount(index) / 3),
            originalController = actor.gameObject.layer == 2 && actor.center == Vector3.up * .92f
                && Mathf.Approximately(actor.height, 1.84f) && Mathf.Approximately(actor.radius, .34f)
                && Mathf.Approximately(actor.stepOffset, .34f) && Mathf.Approximately(actor.slopeLimit, 50f)
                && Mathf.Approximately(actor.skinWidth, .045f) && actor.minMoveDistance == 0f,
            onlyFormalSkin = hanLiDisplay.transform.parent == actor.transform
                && actor.GetComponentsInChildren<Renderer>(true).SequenceEqual(new Renderer[] { skin })
                && actor.GetComponentsInChildren<Collider>(true).SequenceEqual(new Collider[] { actor }),
            screenshot = "han-li-formal.png"
        };
        report.hanLiDisplay = display;
        Place(route[0]);
        facing = Flat(route[1] - route[0]).normalized;
        hanLiDisplay.Face(facing);
        ShowHanLi();
        yield return new WaitForEndOfFrame();
        var shown = Capture(output, report, "han-li-formal");
        var forceRenderingOff = skin.forceRenderingOff;
        try
        {
            skin.forceRenderingOff = true;
            yield return null;
            yield return new WaitForEndOfFrame();
            var hidden = Capture(output, report, "han-li-hidden");
            display.visiblePixels = Difference(shown, hidden);
        }
        finally { skin.forceRenderingOff = forceRenderingOff; }
        display.pass = display.originalController && display.onlyFormalSkin && display.visiblePixels > 6000;

        if (!hanLiDisplay.HasMotion)
            yield break;
        var animator = hanLiDisplay.motionAnimator;
        var motion = new HanLiMotionAudit
        {
            clips = hanLiDisplay.motionSources, humanoid = animator.isHuman,
            rootMotionDisabled = !animator.applyRootMotion
        };
        report.hanLiMotion = motion;
        var foot = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        if (!foot)
            yield break;
        const float frameStep = 1f / 60f;
        foreach (var (state, run, speed) in new[] { ("walk", false, S4LandmarkHanLiDisplay.WalkMetersPerSecond),
                     ("run", true, S4LandmarkHanLiDisplay.RunMetersPerSecond) })
        {
            Place(route[0]);
            var start = actor.transform.position;
            var phase = new HanLiMotionPhase { screenshot = $"han-li-{state}.png" };
            motion.phases.Add(phase);
            var firstFoot = Vector3.zero;
            for (var frame = 0; frame < 40; frame++)
            {
                yield return null;
                MoveWithInput(facing, run, frameStep);
                var footInActor = actor.transform.InverseTransformPoint(foot.position);
                if (frame == 15)
                    firstFoot = footInActor;
                if (frame > 15)
                    phase.footTravel = Mathf.Max(phase.footTravel, Vector3.Distance(footInActor, firstFoot));
            }
            phase.meters = Flat(actor.transform.position - start).magnitude;
            phase.state = hanLiDisplay.CurrentMotion;
            phase.stateTime = hanLiDisplay.MotionTime;
            ShowHanLi();
            yield return new WaitForEndOfFrame();
            Capture(output, report, $"han-li-{state}");
            if (phase.state != state || phase.footTravel <= .06f || phase.stateTime <= 0f
                || Mathf.Abs(phase.meters - speed * 40 * frameStep) > .06f)
                yield break;
        }
        for (var frame = 0; frame < 18; frame++)
        {
            yield return null;
            MoveWithInput(Vector3.zero, false, frameStep);
        }
        motion.settledState = hanLiDisplay.CurrentMotion;
        motion.pass = motion.humanoid && motion.rootMotionDisabled && motion.settledState == "idle";
    }

    void ShowHanLi()
    {
        var presentation = hanLiDisplay.transform;
        var aim = actor.transform.position + Vector3.up * .86f;
        Show(aim + presentation.forward * 1.45f + presentation.right * 2.35f + Vector3.up * .72f, aim);
    }

    void CheckStoneOcclusion(Report report)
    {
        var pivot = new Vector3(-5.0f, 2.07f, -.86f);
        var desired = pivot + Vector3.back * 6.5f;
        var solved = followCamera.Resolve(pivot, desired);
        report.stoneCameraDesired = Vector3.Distance(pivot, desired);
        report.stoneCameraActual = Vector3.Distance(pivot, solved);
        report.stoneOcclusionPass = Physics.Raycast(pivot, Vector3.back, out var hit, 6.5f, followCamera.blockingLayers,
            QueryTriggerInteraction.Ignore) && hit.collider == stoneWall && report.stoneCameraActual < hit.distance
            && !Physics.CheckSphere(solved, S4LandmarkCamera.Radius, followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
    }

    static int Difference(Color32[] first, Color32[] second)
    {
        var changed = 0;
        for (var index = 0; index < first.Length; index++)
        {
            var a = first[index];
            var b = second[index];
            if (Mathf.Abs(a.r - b.r) + Mathf.Abs(a.g - b.g) + Mathf.Abs(a.b - b.b) >= 47)
                changed++;
        }
        return changed;
    }

    static Color32[] Capture(string output, Report report, string name)
    {
        var frame = ScreenCapture.CaptureScreenshotAsTexture();
        try
        {
            var file = name + ".png";
            report.screenshots.Add(file);
            File.WriteAllBytes(Path.Combine(output, file), frame.EncodeToPNG());
            return frame.GetPixels32();
        }
        finally
        {
            Destroy(frame);
        }
    }

    bool Ground(Vector3 at, out RaycastHit hit) =>
        Physics.Raycast(at + Vector3.up * .61f, Vector3.down, out hit, 1.40f, followCamera.blockingLayers,
            QueryTriggerInteraction.Ignore);

    void Place(Vector3 position)
    {
        if (Ground(position, out var ground))
            position.y = ground.point.y + .053f;
        actor.enabled = false;
        actor.transform.position = position;
        actor.enabled = true;
        if (hanLiDisplay)
            hanLiDisplay.ResetMotion();
        Physics.SyncTransforms();
    }

    void MoveWithInput(Vector3 direction, bool running, float dt)
    {
        var speed = hanLiDisplay && hanLiDisplay.HasMotion
            ? (running ? S4LandmarkHanLiDisplay.RunMetersPerSecond : S4LandmarkHanLiDisplay.WalkMetersPerSecond)
            : WalkSpeed;
        MoveActor(direction * (speed * dt) + Vector3.down * .15f, dt);
    }

    void MoveActor(Vector3 displacement, float dt)
    {
        var start = actor.transform.position;
        actor.Move(displacement);
        if (hanLiDisplay && dt > 0f)
        {
            hanLiDisplay.Face(facing);
            hanLiDisplay.AdvanceMotion(Flat(actor.transform.position - start).magnitude / dt, dt);
        }
    }

    void Follow()
    {
        var target = actor.transform.position + Vector3.up * 1.27f;
        followCamera.Follow(target, target - facing * 3.29f + Vector3.up * 1.19f);
    }

    void Show(Vector3 eye, Vector3 aim) =>
        cameraView.transform.SetPositionAndRotation(eye, Quaternion.LookRotation(aim - eye, Vector3.up));

    static Vector3 Flat(Vector3 vector) => new(vector.x, 0, vector.z);
}

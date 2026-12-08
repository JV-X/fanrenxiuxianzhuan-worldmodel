using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;

public sealed class S4LandmarkLuoyun : MonoBehaviour
{
    public Camera cameraView;
    public S4LandmarkCamera followCamera;
    public CharacterController actor;
    public Transform model, dais, soulPoint, skyOrigin;
    public GameObject meditator, soul, skyClouds;
    public Light omenLight;
    public Vector3[] route;
    public TextAsset inputsSha;
    public S4LandmarkLuoyunEffects effects;
    public int importedSolids;
    public bool embedded;
    public string nascentSoulSha;
    public int nascentSoulTriangles;
    public SkinnedMeshRenderer[] claspedParts;

    [Serializable] internal sealed class NascentSoulAudit
    {
        public string sha256;
        public int triangles, poseParts, movedPoseParts, changedPosePixels, visiblePixels;
        public float scale, rise, maxPoseMovementMeters;
        public bool hiddenAfterReset, pass;
    }

    [Serializable]
    sealed class Report
    {
        public string mode = "luoyun-breakthrough";
        public string status = "FAIL";
        public string unityVersion, graphicsDevice, inputsSha256, error;
        public bool standalonePlayer, seamPass, routePass, triggerPass, replayPass, waterPass, pillarPass, soulPass;
        public int width, height, importedSolidColliders, waypointsReached, groundMisses, cameraOverlaps;
        public int walkingFrames, waterStrands, openSkyBranches, openSkyRings, changedSkyPixels, changedSoulPixels;
        public float walkedMeters, averageFps, p95Milliseconds, p99Milliseconds, maxGroundGapMeters;
        public float waterMotionMeters, pillarHeightMeters, spreadMeters, soulScale, soulHoverMeters;
        public string[] contactedMeshes;
        public NascentSoulAudit nascentSoul;
        public List<string> screenshots = new();
    }

    const float Duration = 8.2f;
    const float SkyStart = 1.35f;
    const float SoulStart = 5.65f;
    const float WalkSpeed = 6.8f;
    static readonly Vector3 SkyEye = new(-28f, 29.4f, 48f);
    static readonly Vector3 SkyAim = new(0, 28.2f, -10.4f);
    static readonly Vector3 CourtEye = new(-.90f, 3.20f, -1.35f);
    static readonly Vector3 CourtAim = new(0f, 1.35f, -10.35f);
    static readonly Vector3 SoulEye = new(.44f, 2.00f, -6.77f);
    static readonly Vector3 SoulAim = new(0f, 1.3f, -10.2f);
    float started = -1f;
    bool testing, auditingSoul;
    Vector3 facing = Vector3.back;
    Renderer[] actorMeshes;

    float Age => started < 0 ? -1f : Mathf.Min(Duration, Time.unscaledTime - started);
    bool Playing => started >= 0 && Age < Duration;
    bool CanStart => started < 0 && Flat(actor.transform.position - dais.position).sqrMagnitude < 2.05f
        && Mathf.Abs(actor.transform.position.y - dais.position.y) < .36f;

    void Start()
    {
        Application.targetFrameRate = -1;
        Application.runInBackground = true;
        QualitySettings.vSyncCount = 0;
        actorMeshes = actor.GetComponentsInChildren<Renderer>();
        effects.Prepare();
        Physics.SyncTransforms();
        ResetDisplay();
        if (embedded)
            return;
        Place(route[0]);
        Follow();
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4LandmarkOutput");
        testing = index >= 0 && index + 1 < args.Length;
        if (testing)
            StartCoroutine(Acceptance(args[index + 1]));
    }

    void Update()
    {
        if (auditingSoul)
            return;
        if (embedded)
        {
            Draw(Age);
            return;
        }
        if (testing)
            return;
        var keyboard = Keyboard.current;
        if (keyboard != null && keyboard.rKey.wasPressedThisFrame)
        {
            ResetDisplay();
            Place(route[0]);
        }
        if (keyboard != null && keyboard.eKey.wasPressedThisFrame)
            BeginDisplay();
        Draw(Age);
        if (Playing)
        {
            SetDisplayView(Age);
            return;
        }

        if (keyboard != null)
        {
            var direction = new Vector3((keyboard.dKey.isPressed ? 1 : 0) - (keyboard.aKey.isPressed ? 1 : 0), 0,
                (keyboard.wKey.isPressed ? 1 : 0) - (keyboard.sKey.isPressed ? 1 : 0)).normalized;
            if (direction.sqrMagnitude > .01f)
                facing = direction;
            actor.Move(direction * WalkSpeed * Mathf.Min(Time.unscaledDeltaTime, .055f) + Vector3.down * .13f);
            if (actor.transform.position.y < -1.2f)
                Place(route[0]);
        }
        Follow();
    }

    void OnGUI()
    {
        if (!embedded && !testing)
            GUI.Box(new Rect(14, 14, 245, 32), CanStart ? "W A S D   E   R" : "W A S D   R");
    }

    internal bool BeginDisplay()
    {
        if (!CanStart)
            return false;
        started = Time.unscaledTime;
        SetActorVisible(false);
        Draw(0);
        return true;
    }

    internal void ResetDisplay()
    {
        started = -1f;
        facing = Vector3.back;
        SetActorVisible(true);
        Draw(-1);
    }

    void SetActorVisible(bool value)
    {
        foreach (var visual in actorMeshes)
            visual.enabled = value;
    }

    void Draw(float age)
    {
        var now = Time.unscaledTime;
        effects.Water(now);
        var zen = Mathf.SmoothStep(0, 1, age / .74f) * Mathf.SmoothStep(1, 0, (age - 6.4f) / 1.2f);
        var climb = Mathf.SmoothStep(0, 1, (age - SkyStart) / 1.46f);
        var spreading = Mathf.SmoothStep(0, 1, (age - 2.64f) / 1.5f);
        var fade = Mathf.SmoothStep(1, 0, (age - 5.14f) / .43f);
        skyClouds.SetActive(age >= SkyStart && age < SoulStart);
        effects.Omen(skyOrigin.position, dais.position, now, climb * fade, spreading * fade, zen);
        omenLight.intensity = 12.5f * zen;
        meditator.SetActive(age >= 0 && age < Duration);
        soul.SetActive(age >= SoulStart && age < Duration);
        var rise = Mathf.SmoothStep(0, 1, (age - SoulStart) / .71f);
        soul.transform.localScale = Vector3.one * Mathf.Lerp(.14f, .34f, rise);
        soul.transform.position = soulPoint.position + Vector3.up * (.38f * rise + .055f * rise * Mathf.Sin(now * 4.7f));
        if (!string.IsNullOrEmpty(nascentSoulSha))
            SetClasp(Mathf.SmoothStep(1, 0, (age - SoulStart - .38f) / .51f));
        if (age >= Duration)
            SetActorVisible(true);
    }

    internal bool ShowDisplay()
    {
        if (!Playing)
            return false;
        SetDisplayView(Age);
        return true;
    }

    void SetClasp(float amount)
    {
        foreach (var skin in claspedParts)
        {
            var mesh = skin.sharedMesh;
            var index = mesh.GetBlendShapeIndex("Clasped");
            var full = mesh.GetBlendShapeFrameWeight(index, mesh.GetBlendShapeFrameCount(index) - 1);
            skin.SetBlendShapeWeight(index, full * amount);
        }
    }

    internal bool CanCaptureNascentSoul => !string.IsNullOrEmpty(nascentSoulSha) && soul.activeInHierarchy;

    internal IEnumerable<YieldInstruction> CaptureNascentSoul(string output, NascentSoulAudit row)
    {
        row.sha256 = nascentSoulSha;
        row.triangles = nascentSoulTriangles;
        row.poseParts = claspedParts.Length;
        row.scale = soul.transform.localScale.x;
        row.rise = soul.transform.position.y - soulPoint.position.y;
        var lens = cameraView.fieldOfView;
        var rotation = cameraView.transform.rotation;
        var baked = new Mesh();
        auditingSoul = true;

        Vector3[] Vertices(SkinnedMeshRenderer skin)
        {
            skin.BakeMesh(baked);
            return baked.vertices;
        }
        Color32[] CapturePose(string label) => S4LandmarkTour.CaptureFrame(cameraView, output, label + ".png", Screen.width, Screen.height);
        try
        {
            cameraView.fieldOfView = lens * .65f;
            cameraView.transform.LookAt(soul.transform.position + Vector3.up * .34f);
            SetClasp(0);
            yield return null;
            yield return new WaitForEndOfFrame();
            var openVertices = claspedParts.Select(Vertices).ToArray();
            var open = CapturePose("luoyun-nascent-soul-open");
            SetClasp(1);
            yield return null;
            yield return new WaitForEndOfFrame();
            for (var part = 0; part < claspedParts.Length; part++)
            {
                var skin = claspedParts[part];
                var closedVertices = Vertices(skin);
                var moved = closedVertices.Select((vertex, index) =>
                    skin.transform.TransformVector(vertex - openVertices[part][index]).magnitude).Max();
                row.maxPoseMovementMeters = Mathf.Max(row.maxPoseMovementMeters, moved);
                if (moved > .05f)
                    row.movedPoseParts++;
            }
            var clasped = CapturePose("luoyun-nascent-soul-clasped");
            soul.SetActive(false);
            yield return null;
            yield return new WaitForEndOfFrame();
            var hidden = CapturePose("luoyun-nascent-soul-hidden");
            row.changedPosePixels = ChangedPixels(open, clasped);
            row.visiblePixels = ChangedPixels(open, hidden);
        }
        finally
        {
            cameraView.fieldOfView = lens;
            cameraView.transform.rotation = rotation;
            auditingSoul = false;
            Destroy(baked);
            Draw(Age);
        }
        row.pass = row.poseParts == 3 && row.movedPoseParts == 3 && row.changedPosePixels > 450 && row.visiblePixels > 1000
            && row.scale is >= .30f and <= .35f && row.rise > .29f && meditator.activeInHierarchy;
    }

    internal void VerifyNascentSoulReset(NascentSoulAudit row)
    {
        if (row == null)
            return;
        row.hiddenAfterReset = !soul.activeInHierarchy && !meditator.activeInHierarchy;
        row.pass &= row.hiddenAfterReset;
    }

    void SetDisplayView(float age)
    {
        if (age < SkyStart)
            Show(transform.TransformPoint(CourtEye), transform.TransformPoint(CourtAim));
        else if (age < SoulStart)
            Show(transform.TransformPoint(SkyEye), transform.TransformPoint(SkyAim));
        else
            Show(transform.TransformPoint(SoulEye), transform.TransformPoint(SoulAim));
    }

    IEnumerator Acceptance(string folder)
    {
        Directory.CreateDirectory(folder);
        var report = new Report
        {
            unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(),
            standalonePlayer = !Application.isEditor,
            width = Screen.width, height = Screen.height,
            inputsSha256 = inputsSha.text.Trim(), importedSolidColliders = importedSolids
        };
        using var test = Measure(folder, report).GetEnumerator();
        for (;;)
        {
            YieldInstruction wait;
            try
            {
                if (!test.MoveNext())
                    break;
                wait = test.Current;
            }
            catch (Exception caught)
            {
                report.error = caught.ToString();
                break;
            }
            yield return wait;
        }
        if (report.standalonePlayer && report.graphicsDevice == "Metal" && report.seamPass && report.routePass
            && report.triggerPass && report.replayPass && report.waterPass && report.pillarPass && report.soulPass
            && (string.IsNullOrEmpty(nascentSoulSha) || report.nascentSoul is { pass: true })
            && string.IsNullOrEmpty(report.error))
            report.status = "PASS";

        File.WriteAllText(Path.Combine(folder, "unity-report.json"), JsonUtility.ToJson(report, true));
        Debug.Log($"S4 落云宗结婴洞府验收 {report.status}。");
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    IEnumerable<YieldInstruction> Measure(string folder, Report report)
    {
        var earlyRejected = !BeginDisplay();
        report.seamPass = Ground(Vector3.forward * 33.2f, out var before)
            && Ground(Vector3.forward * 30.8f, out var after)
            && !before.collider.transform.IsChildOf(model) && after.collider.transform.IsChildOf(model)
            && Mathf.Abs(before.point.y - after.point.y) <= .03f;

        Show(new Vector3(-5.45f, 7.45f, 29.8f), new Vector3(4.85f, 1.83f, 18.1f));
        yield return new WaitForEndOfFrame();
        Capture(folder, report, "01-herb-garden");

        var samples = new List<float>();
        var touched = new HashSet<string>();
        var goal = 1;
        var start = Time.realtimeSinceStartupAsDouble;
        var frameTime = start;
        var carry = 0f;
        while (goal < route.Length && Time.realtimeSinceStartupAsDouble - start < 20f)
        {
            yield return null;
            var now = Time.realtimeSinceStartupAsDouble;
            samples.Add((float)(now - frameTime) * 1000);
            frameTime = now;
            effects.Water(Time.unscaledTime);
            carry += Mathf.Min(Time.unscaledDeltaTime, .055f);
            while (carry >= .018f && goal < route.Length)
            {
                carry -= .018f;
                var at = actor.transform.position;
                var delta = Flat(route[goal] - at);
                if (delta.magnitude < .095f)
                {
                    goal++;
                    continue;
                }
                facing = delta.normalized;
                actor.Move(facing * Mathf.Min(WalkSpeed * .018f, delta.magnitude) + Vector3.down * .13f);
                var next = actor.transform.position;
                report.walkedMeters += Flat(next - at).magnitude;
                if (Ground(next, out var ground))
                {
                    touched.Add(ground.collider.name);
                    report.maxGroundGapMeters = Mathf.Max(report.maxGroundGapMeters, next.y - ground.point.y);
                }
                else
                    report.groundMisses++;
            }
            Follow();
            if (Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius - .025f,
                    followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
                report.cameraOverlaps++;
        }

        report.waypointsReached = goal;
        report.contactedMeshes = touched.OrderBy(name => name).ToArray();
        report.walkingFrames = samples.Count;
        if (samples.Count > 0)
        {
            samples.Sort();
            report.averageFps = 1000 / samples.Average();
            report.p95Milliseconds = samples[Mathf.CeilToInt(samples.Count * .95f) - 1];
            report.p99Milliseconds = samples[Mathf.CeilToInt(samples.Count * .99f) - 1];
        }
        report.routePass = goal == route.Length && report.groundMisses == 0 && report.cameraOverlaps == 0
            && report.maxGroundGapMeters <= .32f && report.averageFps >= 60
            && new[] { "Solid_LuoyunGardenPath", "Solid_CaveAccessSteppingStones", "Solid_MeditationDais" }.All(touched.Contains);

        effects.Water(0);
        var firstWater = effects.FirstWaterPoint;
        effects.Water(.13f);
        report.waterStrands = effects.FlowCount;
        report.waterMotionMeters = Vector3.Distance(firstWater, effects.FirstWaterPoint);
        report.waterPass = report.waterStrands == 36 && report.waterMotionMeters > .01f;
        effects.Water(Time.unscaledTime);

        Show(CourtEye, CourtAim);
        yield return new WaitForEndOfFrame();
        Capture(folder, report, "02-watercourt");

        report.triggerPass = earlyRejected && BeginDisplay() && !BeginDisplay();
        if (!report.triggerPass)
            yield break;
        while (Age < .90f)
        {
            Draw(Age);
            SetDisplayView(Age);
            yield return null;
        }
        yield return new WaitForEndOfFrame();
        Capture(folder, report, "03-meditation");

        const float skySample = 4.53f;
        while (Age < skySample)
        {
            Draw(Age);
            SetDisplayView(Age);
            yield return null;
        }
        Draw(skySample);
        SetDisplayView(skySample);
        yield return new WaitForEndOfFrame();
        var skyOn = Capture(folder, report, "04-sky-omen");
        report.openSkyBranches = effects.BranchCount;
        report.openSkyRings = effects.SkyRingCount;
        report.pillarHeightMeters = effects.ActiveHeight;
        report.spreadMeters = effects.ActiveSpread;
        var visiblePillarCount = effects.PillarCount;
        effects.Omen(skyOrigin.position, dais.position, Time.unscaledTime, 0, 0, 0);
        yield return null;
        yield return new WaitForEndOfFrame();
        var skyOff = Capture(folder, report, null);
        report.changedSkyPixels = ChangedPixels(skyOff, skyOn);
        report.pillarPass = visiblePillarCount > 12 && report.openSkyBranches >= 50 && report.openSkyRings >= 6
            && report.pillarHeightMeters >= 27f && report.spreadMeters >= 26f && report.changedSkyPixels > 2500;

        while (Age < 6.67f)
        {
            Draw(Age);
            SetDisplayView(Age);
            yield return null;
        }
        if (Age >= Duration)
            yield break;
        soul.SetActive(false);
        yield return null;
        yield return new WaitForEndOfFrame();
        var soulOff = Capture(folder, report, null);
        Draw(Age);
        yield return null;
        yield return new WaitForEndOfFrame();
        var soulOn = Capture(folder, report, "05-nascent-soul");
        report.soulScale = soul.transform.localScale.x;
        report.soulHoverMeters = soul.transform.position.y - soulPoint.position.y;
        report.changedSoulPixels = ChangedPixels(soulOff, soulOn);
        report.soulPass = soul.activeInHierarchy && meditator.activeInHierarchy && report.soulScale <= .35f
            && report.soulHoverMeters > .29f && report.changedSoulPixels > 70;

        if (CanCaptureNascentSoul)
        {
            report.nascentSoul = new NascentSoulAudit();
            foreach (var instruction in CaptureNascentSoul(folder, report.nascentSoul))
                yield return instruction;
        }
        ResetDisplay();
        VerifyNascentSoulReset(report.nascentSoul);
        report.replayPass = !soul.activeInHierarchy && !meditator.activeInHierarchy && effects.PillarCount == 0
            && effects.BranchCount == 0 && effects.DaisRingCount == 0 && BeginDisplay();
        ResetDisplay();
    }

    static int ChangedPixels(Color32[] first, Color32[] second)
    {
        var count = 0;
        for (var index = 0; index < first.Length; index++)
        {
            var a = first[index];
            var b = second[index];
            if (Mathf.Abs(a.r - b.r) + Mathf.Abs(a.g - b.g) + Mathf.Abs(a.b - b.b) >= 44)
                count++;
        }
        return count;
    }

    static Color32[] Capture(string folder, Report report, string name)
    {
        var frame = ScreenCapture.CaptureScreenshotAsTexture();
        try
        {
            if (!string.IsNullOrEmpty(name))
            {
                var filename = name + ".png";
                File.WriteAllBytes(Path.Combine(folder, filename), frame.EncodeToPNG());
                report.screenshots.Add(filename);
            }
            return frame.GetPixels32();
        }
        finally
        {
            Destroy(frame);
        }
    }

    bool Ground(Vector3 at, out RaycastHit hit) =>
        Physics.Raycast(at + Vector3.up * .60f, Vector3.down, out hit, 1.40f, followCamera.blockingLayers,
            QueryTriggerInteraction.Ignore);

    void Place(Vector3 position)
    {
        if (Ground(position, out var ground))
            position.y = ground.point.y + .055f;
        actor.enabled = false;
        actor.transform.position = position;
        actor.enabled = true;
        Physics.SyncTransforms();
    }

    void Follow()
    {
        var pivot = actor.transform.position + Vector3.up * 1.25f;
        followCamera.Follow(pivot, pivot - 3.82f * facing + Vector3.up * .94f);
    }

    void Show(Vector3 eye, Vector3 target) =>
        cameraView.transform.SetPositionAndRotation(eye, Quaternion.LookRotation(target - eye, Vector3.up));

    static Vector3 Flat(Vector3 value) => new(value.x, 0, value.z);
}

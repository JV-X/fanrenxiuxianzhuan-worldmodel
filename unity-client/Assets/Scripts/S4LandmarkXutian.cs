using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;

public sealed class S4LandmarkXutian : MonoBehaviour
{
    public Camera cameraView;
    public S4LandmarkCamera followCamera;
    public CharacterController actor;
    public Transform modelRoot, flamePoint, dingRest, dingRaised, dingHeld, flame, tripod, flameCore, flameCrown;
    public Transform receivingPalm;
    public S4IceFlameMotion flameMotion;
    public Material iceMaterial;
    public S4LandmarkXutianIce iceEffect;
    public Light coldLight, tripodLight;
    public Vector3[] route;
    public TextAsset inputsSha;
    public int importedSolids;
    public bool embedded;

    [Serializable]
    sealed class Stage
    {
        public string name, screenshot;
        public float seconds, dingScale, flameScale;
        public Vector3 dingPosition;
        public bool bindingVisible, dingVisible;
        public int iceShards;
    }

    [Serializable]
    sealed class Report
    {
        public string mode = "xutian-palace";
        public string status = "FAIL";
        public string unityVersion, graphicsDevice, inputsSha256, error;
        public bool standalonePlayer, rejectsRemoteTrigger, seamPass, routePass, mechanismPass, resetPass, effectArtPass;
        public bool clockPass;
        public int width, height, importedSolidColliders, waypointsReached, cameraOverlaps, cameraCorrections, groundMisses, frames;
        public int restrainingLineRenderers, coldFxPixels, movingFxPixels;
        public float walkedMeters, averageFps, p95Milliseconds, p99Milliseconds;
        public float dingRiseMeters, liveDingRiseMeters, dingScaleRatio, heldPalmErrorMeters, maxGroundGapMeters;
        public float stallWallSeconds, stallAdvanceSeconds, pausedAdvanceSeconds, replayHeldPalmErrorMeters;
        public string[] walkedMeshNodes;
        public Stage[] stages;
    }

    const float FlameFullScale = 3.25f;
    const float TripodFullScale = 10.25f;
    const float TripodHeldScale = .82f;
    const float WalkSpeed = 5.4f;
    const float TestSpeed = 9f;
    const float BindingDuration = 1.22f;
    const float RiseEnd = 3.26f;
    const float HeldStart = 4.03f;
    const float SequenceEnd = 5.58f;
    float sequenceTime = -1f;
    double sequenceTick;
    bool automated, captureLocked;
    Vector3 facing = Vector3.back;

    void Start()
    {
        flameMotion.Bind(flameCore, flameCrown);
        iceEffect.Initialize(iceMaterial);
        ResetSequence();
        if (embedded)
            return;
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        Application.runInBackground = true;
        Place(route[0]);
        Follow(facing);
        var args = Environment.GetCommandLineArgs();
        var at = Array.IndexOf(args, "-s4LandmarkOutput");
        automated = at >= 0 && at + 1 < args.Length;
        if (automated)
            StartCoroutine(Accept(args[at + 1]));
    }

    void Update()
    {
        if (captureLocked)
            return;
        if (sequenceTime >= 0 && sequenceTime < SequenceEnd)
        {
            var now = Time.realtimeSinceStartupAsDouble;
            var advance = (float)(now - sequenceTick) * Time.timeScale;
            sequenceTick = now;
            sequenceTime = Mathf.Min(SequenceEnd, sequenceTime + advance);
            DrawSequence(sequenceTime);
        }
        else if (sequenceTime >= SequenceEnd)
        {
            tripod.position = receivingPalm.position + Vector3.up * .08f;
            tripodLight.transform.position = tripod.position + new Vector3(.17f, .48f, -.38f);
        }
        if (embedded || automated || Keyboard.current == null)
            return;

        var keyboard = Keyboard.current;
        if (keyboard.rKey.wasPressedThisFrame)
        {
            ResetSequence();
            Place(route[0]);
            facing = Vector3.back;
        }
        if (keyboard.eKey.wasPressedThisFrame)
            BeginSequence();
        if (ShowSequence())
            return;

        var direction = new Vector3((keyboard.dKey.isPressed ? 1 : 0) - (keyboard.aKey.isPressed ? 1 : 0),
            0, (keyboard.wKey.isPressed ? 1 : 0) - (keyboard.sKey.isPressed ? 1 : 0)).normalized;
        if (direction.sqrMagnitude > .01f)
            facing = direction;
        actor.Move(direction * (WalkSpeed * Mathf.Min(Time.deltaTime, .05f)) + Vector3.down * .12f);
        if (actor.transform.position.y < -2.35f)
            Place(route[0]);
        Follow(facing);
    }

    void OnGUI()
    {
        if (embedded || automated)
            return;
        const string controls = "W A S D  移动    R  复位";
        GUI.Box(new Rect(14, 14, 268, 32), CanStart() ? controls + "    E  取鼎" : controls);
    }

    bool CanStart() => sequenceTime < 0 && Flat(receivingPalm.position - dingHeld.position).sqrMagnitude < .45f;

    internal bool ShowSequence()
    {
        if (sequenceTime is < 0 or >= SequenceEnd)
            return false;
        Show(transform.TransformPoint(new Vector3(-4.1f, 4.3f, 12.15f)),
            Vector3.Lerp(flamePoint.position + Vector3.up * 2.5f, tripod.position + Vector3.up * .85f, .48f));
        return true;
    }

    internal bool BeginSequence()
    {
        if (!CanStart())
            return false;
        sequenceTime = 0f;
        sequenceTick = Time.realtimeSinceStartupAsDouble;
        DrawSequence(sequenceTime);
        return true;
    }

    internal void ResetSequence()
    {
        sequenceTime = -1f;
        DrawSequence(sequenceTime);
    }

    void DrawSequence(float seconds)
    {
        var confinement = Smooth(seconds / BindingDuration);
        var rise = Smooth((seconds - BindingDuration) / (RiseEnd - BindingDuration));
        var pull = Smooth((seconds - HeldStart) / (SequenceEnd - HeldStart));
        var burningScale = FlameFullScale * (1 - .62f * confinement);
        flame.localScale = Vector3.one * burningScale;
        flame.position = flamePoint.position;
        coldLight.intensity = 3.9f - 2.65f * confinement;
        receivingPalm.gameObject.SetActive(seconds >= HeldStart);
        tripod.gameObject.SetActive(seconds >= BindingDuration);
        var hovering = Vector3.Lerp(dingRest.position, dingRaised.position, rise);
        tripod.position = Vector3.Lerp(hovering, receivingPalm.position + Vector3.up * .08f, pull);
        tripod.localScale = Vector3.one * Mathf.Lerp(TripodFullScale, TripodHeldScale, pull);
        tripod.rotation = Quaternion.Euler(0, 34f + rise * 63f + pull * 35f, 0);
        tripodLight.enabled = tripod.gameObject.activeSelf;
        tripodLight.intensity = Mathf.Lerp(0, 5.4f, rise) * (1 - .51f * pull);
        tripodLight.transform.position = tripod.position + Vector3.Lerp(new Vector3(1.8f, 2.5f, -2.4f),
            new Vector3(.17f, .48f, -.38f), pull);
        iceEffect.Draw(seconds >= 0 && seconds < HeldStart, seconds, confinement, rise,
            Smooth((seconds - RiseEnd) / (HeldStart - RiseEnd)), tripod.position);
    }

    IEnumerator Accept(string output)
    {
        Directory.CreateDirectory(output);
        var result = new Report
        {
            unityVersion = Application.unityVersion, graphicsDevice = SystemInfo.graphicsDeviceType.ToString(),
            standalonePlayer = !Application.isEditor, inputsSha256 = inputsSha.text.Trim(),
            width = Screen.width, height = Screen.height, importedSolidColliders = importedSolids
        };
        using var test = CheckPlay(output, result).GetEnumerator();
        for (;;)
        {
            object wait;
            try
            {
                if (!test.MoveNext())
                    break;
                wait = test.Current;
            }
            catch (Exception error)
            {
                result.error = error.ToString();
                break;
            }
            yield return wait;
        }
        if (result.standalonePlayer && result.graphicsDevice == "Metal" && result.seamPass && result.routePass
            && result.mechanismPass && result.resetPass && result.rejectsRemoteTrigger && result.effectArtPass && result.clockPass
            && string.IsNullOrEmpty(result.error))
            result.status = "PASS";
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(result, true));
        Debug.Log($"S4 虚天殿取鼎台验收 {result.status}。");
        Application.Quit(result.status == "PASS" ? 0 : 1);
    }

    IEnumerable<YieldInstruction> CheckPlay(string output, Report result)
    {
        result.rejectsRemoteTrigger = !BeginSequence();
        result.seamPass = Ground(Vector3.forward * 33.2f, out var before)
            && Ground(Vector3.forward * 30.8f, out var after)
            && !before.collider.transform.IsChildOf(modelRoot) && after.collider.transform.IsChildOf(modelRoot)
            && Mathf.Abs(before.point.y - after.point.y) <= .03f;
        var samples = new List<float>();
        var contacted = new HashSet<string>();
        var cameraStart = followCamera.ObstructionCorrections;
        var started = Time.realtimeSinceStartupAsDouble;
        var time = started;
        var carry = 0f;
        var goal = 1;
        var triedNear = false;
        var triggerPosition = Vector3.zero;
        var naturalBinding = false;
        var stages = new List<Stage>();
        result.stages = Array.Empty<Stage>();
        while (goal < route.Length && Time.realtimeSinceStartupAsDouble - started < 35)
        {
            yield return null;
            var now = Time.realtimeSinceStartupAsDouble;
            samples.Add((float)((now - time) * 1000));
            time = now;
            carry += Mathf.Min(Time.unscaledDeltaTime, .065f);
            while (carry >= .018f && goal < route.Length)
            {
                carry -= .018f;
                var at = actor.transform.position;
                var delta = Flat(route[goal] - at);
                if (delta.magnitude < .12f)
                {
                    goal++;
                    continue;
                }

                facing = delta.normalized;
                actor.Move(facing * Mathf.Min(TestSpeed * .018f, delta.magnitude) + Vector3.down * .16f);
                var to = actor.transform.position;
                result.walkedMeters += Flat(to - at).magnitude;
                if (Ground(to, out var ground))
                {
                    contacted.Add(ground.collider.gameObject.name);
                    result.maxGroundGapMeters = Mathf.Max(result.maxGroundGapMeters, to.y - ground.point.y);
                }
                else
                    result.groundMisses++;
            }
            Follow(facing);
            if (Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius - .025f,
                    followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
                result.cameraOverlaps++;
            if (!triedNear && CanStart())
            {
                triedNear = true;
                triggerPosition = actor.transform.position;
                Show(new Vector3(-7.2f, 7.8f, 10.6f), new Vector3(0, 1.5f, -1.6f));
                yield return new WaitForEndOfFrame();
                stages.Add(Capture(output, "01-ice-flame", -1f));
                if (!BeginSequence())
                    throw new InvalidOperationException("角色抵达取鼎位但未能触发取鼎。");
                while (sequenceTime < SequenceEnd)
                {
                    naturalBinding |= iceEffect.Visible && !tripod.gameObject.activeSelf;
                    result.liveDingRiseMeters = Mathf.Max(result.liveDingRiseMeters, tripod.position.y - dingRest.position.y);
                    yield return null;
                }
                result.heldPalmErrorMeters = Vector3.Distance(tripod.position, receivingPalm.position + Vector3.up * .08f);
                foreach (var delay in CaptureSequence(output, stages, result))
                    yield return delay;
                time = Time.realtimeSinceStartupAsDouble;
            }
        }

        result.waypointsReached = goal;
        result.cameraCorrections = followCamera.ObstructionCorrections - cameraStart;
        result.walkedMeshNodes = contacted.OrderBy(name => name).ToArray();
        result.frames = samples.Count;
        samples.Sort();
        if (samples.Count != 0)
        {
            result.averageFps = 1000 / samples.Average();
            result.p95Milliseconds = samples[Mathf.CeilToInt(samples.Count * .95f) - 1];
            result.p99Milliseconds = samples[Mathf.CeilToInt(samples.Count * .99f) - 1];
        }
        result.routePass = goal == route.Length && result.groundMisses == 0 && result.cameraOverlaps == 0
            && result.maxGroundGapMeters < .34f && result.averageFps >= 60
            && new[] { "Solid_XutianApproach", "Solid_XutianIceStairs", "Solid_XutianRingWalk" }.All(contacted.Contains);
        result.stages = stages.ToArray();
        if (stages.Count == 4)
        {
            result.dingRiseMeters = stages[2].dingPosition.y - dingRest.position.y;
            result.dingScaleRatio = stages[3].dingScale / stages[2].dingScale;
            result.mechanismPass = !stages[0].dingVisible && !stages[0].bindingVisible && stages[1].bindingVisible
                && !stages[1].dingVisible && stages[2].bindingVisible && naturalBinding && result.liveDingRiseMeters >= 8f
                && stages[1].flameScale < .68f * stages[0].flameScale && stages[2].dingVisible && stages[3].dingVisible
                && !stages[3].bindingVisible && result.dingRiseMeters >= 8f && result.dingScaleRatio < .20f
                && result.heldPalmErrorMeters < .005f;
            ResetSequence();
            result.resetPass = !tripod.gameObject.activeSelf && !iceEffect.Visible
                && Mathf.Abs(flame.localScale.x - FlameFullScale) < .001f
                && Vector3.Distance(tripod.position, dingRest.position) < .001f;
            foreach (var delay in CheckSequenceClock(triggerPosition, result))
                yield return delay;
        }
    }

    Stage Capture(string folder, string name, float seconds)
    {
        var path = name + ".png";
        ReadFrame(folder, path, false);
        return new Stage
        {
            name = name, screenshot = path, seconds = seconds, dingPosition = tripod.position,
            dingScale = tripod.localScale.x, flameScale = flame.localScale.x,
            dingVisible = tripod.gameObject.activeInHierarchy, bindingVisible = iceEffect.Visible,
            iceShards = iceEffect.VisibleShards
        };
    }

    IEnumerable<YieldInstruction> CaptureSequence(string output, List<Stage> stages, Report result)
    {
        captureLocked = true;
        flameMotion.enabled = false;
        const float confinementSample = 1.04f;
        DrawSequence(confinementSample);
        flameMotion.Sample(confinementSample);
        yield return new WaitForEndOfFrame();
        stages.Add(Capture(output, "02-ice-flame-restrained", confinementSample));
        foreach (var delay in CheckVisibleEffects(output, result, confinementSample))
            yield return delay;
        const float risingSample = RiseEnd + .12f;
        DrawSequence(risingSample);
        flameMotion.Sample(risingSample);
        Show(new Vector3(-6.7f, 7.5f, 10.8f), new Vector3(0, 4.4f, -2f));
        yield return new WaitForEndOfFrame();
        stages.Add(Capture(output, "03-tripod-raised", risingSample));
        DrawSequence(SequenceEnd);
        var palm = receivingPalm.position;
        Show(palm + new Vector3(-2.42f, .94f, -3.07f),
            Vector3.Lerp(palm, actor.transform.position + Vector3.up * 1.18f, .47f));
        yield return new WaitForEndOfFrame();
        stages.Add(Capture(output, "04-tripod-held", SequenceEnd));
        flameMotion.enabled = true;
        sequenceTick = Time.realtimeSinceStartupAsDouble;
        captureLocked = false;
    }

    IEnumerable<YieldInstruction> CheckVisibleEffects(string output, Report result, float sample)
    {
        var lit = ReadFrame(output, "05-ice-effects-on.png");
        iceEffect.gameObject.SetActive(false);
        yield return new WaitForEndOfFrame();
        var clear = ReadFrame(output, "06-ice-effects-off.png");
        iceEffect.gameObject.SetActive(true);
        iceEffect.Draw(true, sample + .34f, Smooth(sample / BindingDuration), 0, 0, tripod.position);
        yield return new WaitForEndOfFrame();
        var shifted = ReadFrame(output, "07-ice-effects-moving.png");
        result.restrainingLineRenderers = GetComponentsInChildren<LineRenderer>(true).Length;
        for (var i = 0; i < lit.Length; i++)
        {
            var a = lit[i];
            var b = clear[i];
            var c = shifted[i];
            if (a.b > b.b + 14 && a.g > b.g + 10 && a.g > a.r + 18 && a.b > a.r + 32)
                result.coldFxPixels++;
            if (Mathf.Abs(a.r - c.r) + Mathf.Abs(a.g - c.g) + Mathf.Abs(a.b - c.b) >= 37)
                result.movingFxPixels++;
        }
        result.effectArtPass = result.coldFxPixels > 250 && result.movingFxPixels > 180
            && result.restrainingLineRenderers == 0 && iceEffect.VisibleShards >= 100;
    }

    IEnumerable<YieldInstruction> CheckSequenceClock(Vector3 triggerPosition, Report result)
    {
        Place(triggerPosition);
        var previousScale = Time.timeScale;
        Time.timeScale = 0;
        try
        {
            if (!BeginSequence())
                throw new InvalidOperationException("虚天殿无法在同一落点重播取鼎。");
            var pauseEnd = Time.realtimeSinceStartupAsDouble + .18;
            while (Time.realtimeSinceStartupAsDouble < pauseEnd)
                yield return null;
            result.pausedAdvanceSeconds = sequenceTime;

            Time.timeScale = 1;
            var before = Time.realtimeSinceStartupAsDouble;
            // 故意阻塞一帧，复现合体截图期间的长帧。
            System.Threading.Thread.Sleep(640);
            yield return null;
            result.stallWallSeconds = (float)(Time.realtimeSinceStartupAsDouble - before);
            result.stallAdvanceSeconds = sequenceTime - result.pausedAdvanceSeconds;
            while (sequenceTime < SequenceEnd && Time.realtimeSinceStartupAsDouble - before < 8f)
                yield return null;
            result.replayHeldPalmErrorMeters = Vector3.Distance(tripod.position, receivingPalm.position + Vector3.up * .08f);
            result.clockPass = result.pausedAdvanceSeconds < .001f && result.stallAdvanceSeconds > Time.maximumDeltaTime
                && Mathf.Abs(result.stallAdvanceSeconds - result.stallWallSeconds) < .12f
                && sequenceTime >= SequenceEnd && receivingPalm.gameObject.activeSelf && result.replayHeldPalmErrorMeters < .005f;
        }
        finally
        {
            Time.timeScale = previousScale;
            ResetSequence();
        }
    }

    static Color32[] ReadFrame(string folder, string path, bool sample = true)
    {
        var image = ScreenCapture.CaptureScreenshotAsTexture();
        try
        {
            File.WriteAllBytes(Path.Combine(folder, path), image.EncodeToPNG());
            return sample ? image.GetPixels32() : null;
        }
        finally
        {
            Destroy(image);
        }
    }

    bool Ground(Vector3 at, out RaycastHit hit) =>
        Physics.Raycast(at + Vector3.up * .65f, Vector3.down, out hit, 1.26f, followCamera.blockingLayers,
            QueryTriggerInteraction.Ignore);

    void Place(Vector3 position)
    {
        if (Ground(position, out var ground))
            position.y = ground.point.y + .06f;
        actor.enabled = false;
        actor.transform.position = position;
        actor.enabled = true;
        Physics.SyncTransforms();
    }

    void Follow(Vector3 direction)
    {
        var pivot = actor.transform.position + Vector3.up * 1.35f;
        followCamera.Follow(pivot, pivot - 4.3f * direction + Vector3.up * 1.56f);
    }

    void Show(Vector3 eye, Vector3 target) =>
        cameraView.transform.SetPositionAndRotation(eye, Quaternion.LookRotation(target - eye, Vector3.up));

    static float Smooth(float value) => Mathf.SmoothStep(0, 1, value);

    static Vector3 Flat(Vector3 value) => new Vector3(value.x, 0, value.z);
}

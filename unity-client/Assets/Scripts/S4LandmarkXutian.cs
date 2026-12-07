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
    public Material bindingMaterial;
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
    }

    [Serializable]
    sealed class Report
    {
        public string mode = "xutian-palace";
        public string status = "FAIL";
        public string unityVersion, graphicsDevice, inputsSha256, error;
        public bool standalonePlayer, rejectsRemoteTrigger, seamPass, routePass, mechanismPass, resetPass;
        public int width, height, importedSolidColliders, waypointsReached, cameraOverlaps, cameraCorrections, groundMisses, frames;
        public float walkedMeters, averageFps, p95Milliseconds, p99Milliseconds;
        public float dingRiseMeters, dingScaleRatio, heldPalmErrorMeters, maxGroundGapMeters;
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
    const int BindingSegments = 60;
    readonly Vector3[] bindingPoints = new Vector3[BindingSegments + 1];
    LineRenderer[] binding;
    float sequenceTime = -1f;
    bool automated;
    Vector3 facing = Vector3.back;

    void Start()
    {
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        Application.runInBackground = true;
        flameMotion.Bind(flameCore, flameCrown);
        binding = Enumerable.Range(0, 3).Select(index =>
        {
            var band = new GameObject($"Restraining arc {index + 1}").AddComponent<LineRenderer>();
            band.transform.SetParent(transform, false);
            band.sharedMaterial = bindingMaterial;
            band.useWorldSpace = true;
            band.positionCount = bindingPoints.Length;
            band.widthMultiplier = .05f;
            band.widthCurve = new AnimationCurve(new Keyframe(0, .68f), new Keyframe(.33f, 1.0f),
                new Keyframe(.61f, .53f), new Keyframe(1, .68f));
            band.numCornerVertices = 2;
            band.generateLightingData = true;
            return band;
        }).ToArray();
        ResetSequence();
        if (embedded)
            return;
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
        if (sequenceTime >= 0 && sequenceTime < SequenceEnd)
        {
            sequenceTime = Mathf.Min(SequenceEnd, sequenceTime + Time.deltaTime);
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
        var release = Smooth((seconds - RiseEnd) / (HeldStart - RiseEnd));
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
        for (var index = 0; index < binding.Length; index++)
        {
            var band = binding[index];
            band.enabled = seconds >= 0 && seconds < HeldStart;
            if (!band.enabled)
                continue;
            band.widthMultiplier = Mathf.Lerp(.03f, .12f, confinement) * (1f - .90f * release);
            var radius = Mathf.Lerp(3.64f, 1.36f, confinement) - .28f * index;
            var height = Mathf.Lerp(.57f, .83f, confinement) + index * .39f;
            for (var part = 0; part < bindingPoints.Length; part++)
            {
                var angle = (part / (float)BindingSegments) * Mathf.PI * 2f + seconds * (.6f + index * .16f);
                var radial = radius + .11f * Mathf.Sin(angle * 5 + seconds * 8);
                bindingPoints[part] = flamePoint.position + new Vector3(Mathf.Cos(angle) * radial,
                    height + .18f * Mathf.Sin(angle * 3 + seconds * 6 - index), Mathf.Sin(angle) * radial);
            }
            band.SetPositions(bindingPoints);
        }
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
            && result.mechanismPass && result.resetPass && result.rejectsRemoteTrigger && string.IsNullOrEmpty(result.error))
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
        var palmAtRelease = Vector3.zero;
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
                Show(new Vector3(-7.2f, 7.8f, 10.6f), new Vector3(0, 1.5f, -1.6f));
                yield return new WaitForEndOfFrame();
                stages.Add(Capture(output, "01-ice-flame"));
                if (!BeginSequence())
                    throw new InvalidOperationException("角色抵达取鼎位但未能触发取鼎。");
                while (sequenceTime < 1.04f)
                    yield return null;
                yield return new WaitForEndOfFrame();
                stages.Add(Capture(output, "02-ice-flame-restrained"));
                while (sequenceTime < RiseEnd + .12f)
                    yield return null;
                Show(new Vector3(-6.7f, 7.5f, 10.8f), new Vector3(0, 4.4f, -2f));
                yield return new WaitForEndOfFrame();
                stages.Add(Capture(output, "03-tripod-raised"));
                while (sequenceTime < SequenceEnd)
                    yield return null;
                palmAtRelease = receivingPalm.position;
                Show(palmAtRelease + new Vector3(-2.42f, .94f, -3.07f),
                    Vector3.Lerp(palmAtRelease, actor.transform.position + Vector3.up * 1.18f, .47f));
                yield return new WaitForEndOfFrame();
                stages.Add(Capture(output, "04-tripod-held"));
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
            result.heldPalmErrorMeters = Vector3.Distance(stages[3].dingPosition, palmAtRelease + Vector3.up * .08f);
            result.mechanismPass = !stages[0].dingVisible && !stages[0].bindingVisible && stages[1].bindingVisible
                && stages[1].flameScale < .68f * stages[0].flameScale && stages[2].dingVisible && stages[3].dingVisible
                && !stages[3].bindingVisible && result.dingRiseMeters >= 8f && result.dingScaleRatio < .20f
                && result.heldPalmErrorMeters < .005f;
            ResetSequence();
            result.resetPass = !tripod.gameObject.activeSelf && binding.All(band => !band.enabled)
                && Mathf.Abs(flame.localScale.x - FlameFullScale) < .001f
                && Vector3.Distance(tripod.position, dingRest.position) < .001f;
        }
    }

    Stage Capture(string folder, string name)
    {
        var path = name + ".png";
        var image = ScreenCapture.CaptureScreenshotAsTexture();
        try
        {
            File.WriteAllBytes(Path.Combine(folder, path), image.EncodeToPNG());
        }
        finally
        {
            Destroy(image);
        }
        return new Stage
        {
            name = name, screenshot = path, seconds = sequenceTime, dingPosition = tripod.position,
            dingScale = tripod.localScale.x, flameScale = flame.localScale.x,
            dingVisible = tripod.gameObject.activeInHierarchy, bindingVisible = binding.Any(band => band.enabled)
        };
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

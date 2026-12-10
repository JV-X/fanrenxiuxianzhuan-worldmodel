using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;

public sealed class S4LandmarkYan : MonoBehaviour
{
    public Camera cameraView;
    public S4LandmarkCamera followCamera;
    public CharacterController actor;
    public Light sun;
    public Light[] lanterns;
    public Light[] architectureLights = Array.Empty<Light>();
    public Material dayPaper, nightPaper, river;
    public MeshRenderer[] paper;
    public MeshRenderer[] mist = Array.Empty<MeshRenderer>();
    public GameObject nightGlow;
    public Transform map, gate, bridge, market;
    public Collider wall, railing;
    public Vector3[] route;
    public TextAsset inputsSha;
    public int solidNodes;
    public bool embedded, artwork;

    [Serializable]
    sealed class Walk
    {
        public string lighting;
        public int waypoints, samples, groundMisses, cameraOverlaps;
        public float distanceMeters, maxGroundGapMeters, averageFps, p95Milliseconds, p99Milliseconds;
        public string[] support;
        public bool pass;
    }

    [Serializable]
    sealed class Report
    {
        public string mode = "yan-fortress";
        public string status = "FAIL";
        public string error, graphicsDevice, unityVersion, inputsSha256;
        public bool standalonePlayer, seamPass, wallPass, railingPass, lightingPass, railBodyPass, riverViewClear;
        public bool artwork, lowBridgeViewClear, artEffectsPass;
        public int width, height, solidNodes, dayLanterns, nightLanterns, changedPixels;
        public int dayMist, nightMist, nightArchitectureLights, mistPixels, riverMotionPixels;
        public float wallCameraDesired, wallCameraResolved, railCameraDesired, railCameraResolved, railActorDistance;
        public Walk[] walks;
        public List<string> screenshots = new();
    }

    static readonly Vector3 GateEye = new(-7.2f, 6.9f, 34.9f);
    static readonly Vector3 BridgeEye = new(12.95f, 4.72f, 3.76f);
    static readonly Vector3 BridgeDetailEye = new(10.1f, 2.62f, .92f);
    static readonly Vector3 MarketEye = new(-5.82f, 5.57f, -4.6f);
    const float Speed = 7.6f;
    bool testing;
    bool night;
    Vector3 facing = Vector3.back;

    void Start()
    {
        SetNight(false);
        if (embedded)
            return;
        Application.targetFrameRate = -1;
        Application.runInBackground = true;
        QualitySettings.vSyncCount = 0;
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
        var input = Keyboard.current;
        if (input.nKey.wasPressedThisFrame)
            SetNight(!night);
        if (input.rKey.wasPressedThisFrame)
        {
            facing = Vector3.back;
            Place(route[0]);
        }
        var vector = new Vector3((input.dKey.isPressed ? 1 : 0) - (input.aKey.isPressed ? 1 : 0), 0,
            (input.wKey.isPressed ? 1 : 0) - (input.sKey.isPressed ? 1 : 0)).normalized;
        if (vector.sqrMagnitude > .025f)
            facing = vector;
        actor.Move(vector * Speed * Mathf.Min(Time.deltaTime, .055f) + Vector3.down * .14f);
        if (actor.transform.position.y < -1.2f)
            Place(route[0]);
        Follow();
    }

    void OnGUI()
    {
        if (!embedded && !testing)
            GUI.Box(new Rect(14, 14, 250, 32), "W A S D    N    R");
    }

    void LateUpdate()
    {
        if (!night || mist.Length == 0)
            return;
        foreach (var cloud in mist)
        {
            var towardView = cameraView.transform.position - cloud.transform.position;
            towardView.y = 0f;
            if (towardView.sqrMagnitude > .01f)
                cloud.transform.rotation = Quaternion.LookRotation(towardView);
        }
    }

    internal bool ToggleLanternsNearby()
    {
        var local = transform.InverseTransformPoint(actor.transform.position);
        if (Mathf.Abs(local.x) > 22f || Mathf.Abs(local.z) > 32f)
            return false;
        SetNight(!night);
        return true;
    }

    void SetNight(bool enabled)
    {
        night = enabled;
        if (!embedded)
        {
            sun.color = night ? new Color(.36f, .53f, .92f) : new Color(1, .92f, .74f);
            sun.intensity = night ? .23f : 1.55f;
            sun.transform.rotation = night ? Quaternion.Euler(41f, 147f, 0) : Quaternion.Euler(47f, 215f, 0);
            RenderSettings.ambientLight = night ? new Color(.095f, .13f, .20f) : new Color(.53f, .56f, .58f);
            RenderSettings.fog = true;
            RenderSettings.fogMode = FogMode.ExponentialSquared;
            RenderSettings.fogDensity = night ? .018f : .011f;
            RenderSettings.fogColor = night ? new Color(.075f, .113f, .189f) : new Color(.58f, .67f, .77f);
            if (artwork)
            {
                sun.intensity = night ? .33f : 1.55f;
                sun.shadows = LightShadows.Soft;
                RenderSettings.ambientMode = AmbientMode.Trilight;
                RenderSettings.ambientSkyColor = night ? new Color(.145f, .202f, .30f) : new Color(.53f, .56f, .58f);
                RenderSettings.ambientEquatorColor = night ? new Color(.112f, .123f, .17f) : new Color(.44f, .44f, .46f);
                RenderSettings.ambientGroundColor = night ? new Color(.092f, .067f, .065f) : new Color(.31f, .28f, .24f);
                RenderSettings.fogDensity = night ? .027f : .011f;
                RenderSettings.fogColor = night ? new Color(.105f, .139f, .203f) : new Color(.58f, .67f, .77f);
                nightGlow.SetActive(night);
            }
            cameraView.backgroundColor = RenderSettings.fogColor;
        }
        river.SetFloat("_Night", night ? 1f : 0f);
        river.SetVector("_StageOrigin", transform.position);
        foreach (var lamp in lanterns)
            lamp.enabled = night;
        foreach (var accent in architectureLights)
            accent.enabled = night;
        SetMist(night);
        foreach (var window in paper)
            window.sharedMaterial = night ? nightPaper : dayPaper;
    }

    void SetMist(bool visible)
    {
        foreach (var cloud in mist)
            cloud.enabled = visible;
    }

    IEnumerator Accept(string output)
    {
        Directory.CreateDirectory(output);
        var report = new Report
        {
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(), unityVersion = Application.unityVersion,
            standalonePlayer = !Application.isEditor, width = Screen.width, height = Screen.height,
            inputsSha256 = inputsSha.text.Trim(), solidNodes = solidNodes, artwork = artwork,
            walks = new[] { new Walk { lighting = "日间" }, new Walk { lighting = "夜间" } }
        };
        using var measure = Measure(output, report).GetEnumerator();
        for (;;)
        {
            YieldInstruction delay;
            try
            {
                if (!measure.MoveNext())
                    break;
                delay = measure.Current;
            }
            catch (Exception error)
            {
                report.error = error.ToString();
                break;
            }
            yield return delay;
        }
        if (report.standalonePlayer && report.graphicsDevice == "Metal" && report.seamPass && report.wallPass
            && report.railingPass && report.railBodyPass && report.lightingPass && report.riverViewClear
            && (!artwork || report.artEffectsPass)
            && report.walks.All(walk => walk.pass)
            && string.IsNullOrEmpty(report.error))
            report.status = "PASS";
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true));
        Debug.Log($"S4 燕家堡城门临河坊市 {report.status}。");
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    IEnumerable<YieldInstruction> Measure(string output, Report report)
    {
        report.seamPass = Ground(Vector3.forward * 33.2f, out var before) && Ground(Vector3.forward * 30.8f, out var after)
            && !before.collider.transform.IsChildOf(map) && after.collider.transform.IsChildOf(map)
            && Mathf.Abs(before.point.y - after.point.y) < .03f;
        report.wallPass = Obstruction(wall, new Vector3(5.2f, 2.1f, 22f), Vector3.back * 7.2f,
            out report.wallCameraDesired, out report.wallCameraResolved);
        report.railingPass = Obstruction(railing, bridge.position + Vector3.up * .80f, Vector3.right * 4.5f,
            out report.railCameraDesired, out report.railCameraResolved);
        Place(bridge.position);
        var stopped = false;
        for (var step = 0; step < 19; step++)
            stopped |= (actor.Move(Vector3.right * .22f + Vector3.down * .095f) & CollisionFlags.Sides) != 0;
        report.railActorDistance = Mathf.Abs(actor.transform.position.x - bridge.position.x);
        report.railBodyPass = stopped && report.railActorDistance is >= 1.4f and <= 2.0f;
        Place(route[0]);

        var avatar = actor.GetComponentsInChildren<MeshRenderer>();
        foreach (var mesh in avatar)
            mesh.enabled = false;
        Show(GateEye, gate.position + Vector3.up * 4.2f);
        yield return new WaitForEndOfFrame();
        Capture(output, report, "01-day-gate");
        Show(MarketEye, market.position + Vector3.up * 1.65f + Vector3.back * 1.84f);
        yield return null;
        yield return new WaitForEndOfFrame();
        var dayImage = Capture(output, report, "02-day-market");
        report.dayLanterns = lanterns.Count(lantern => lantern.enabled);
        report.dayMist = mist.Count(cloud => cloud.enabled);
        foreach (var mesh in avatar)
            mesh.enabled = true;
        foreach (var delay in WalkRoute(route, report.walks[0]))
            yield return delay;

        SetNight(true);
        report.nightLanterns = lanterns.Count(lantern => lantern.enabled);
        report.nightMist = mist.Count(cloud => cloud.enabled);
        report.nightArchitectureLights = architectureLights.Count(light => light.enabled);
        foreach (var mesh in avatar)
            mesh.enabled = false;
        Show(MarketEye, market.position + Vector3.up * 1.65f + Vector3.back * 1.84f);
        yield return null;
        yield return new WaitForEndOfFrame();
        var nightImage = Capture(output, report, "03-night-market");
        report.changedPixels = ChangedPixels(dayImage, nightImage);
        var bridgeTarget = bridge.position + Vector3.up * 1.36f + Vector3.forward * 1.22f;
        report.riverViewClear = !Physics.CheckSphere(BridgeEye, S4LandmarkCamera.Radius,
            followCamera.blockingLayers, QueryTriggerInteraction.Ignore)
            && !Physics.Linecast(BridgeEye, bridgeTarget, followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
        Show(BridgeEye, bridgeTarget);
        if (artwork)
            river.SetFloat("_SampleTime", 2.35f);
        yield return null;
        yield return new WaitForEndOfFrame();
        var riverImage = Capture(output, report, "04-night-riverside");
        if (artwork)
        {
            SetMist(false);
            yield return new WaitForEndOfFrame();
            var clearRiver = Capture(output, report, "05-night-riverside-clear");
            report.mistPixels = ChangedPixels(riverImage, clearRiver, 9);
            river.SetFloat("_SampleTime", 3.14f);
            yield return new WaitForEndOfFrame();
            var movingRiver = Capture(output, report, "06-night-riverside-water-shift");
            report.riverMotionPixels = ChangedPixels(clearRiver, movingRiver, 6);
            river.SetFloat("_SampleTime", -1f);
            SetMist(true);
            var detailTarget = bridge.position + Vector3.up * 2.26f + Vector3.forward * 2.8f;
            report.lowBridgeViewClear = !Physics.CheckSphere(BridgeDetailEye, S4LandmarkCamera.Radius,
                followCamera.blockingLayers, QueryTriggerInteraction.Ignore)
                && !Physics.Linecast(BridgeDetailEye, detailTarget, followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
            Show(BridgeDetailEye, detailTarget);
            yield return null;
            yield return new WaitForEndOfFrame();
            Capture(output, report, "07-night-bridge-detail");
            report.artEffectsPass = report.dayMist == 0 && report.nightMist == mist.Length
                && report.nightArchitectureLights == architectureLights.Length && report.lowBridgeViewClear
                && report.mistPixels > 200 && report.riverMotionPixels > 120;
        }
        report.lightingPass = report.dayLanterns == 0 && report.nightLanterns == lanterns.Length
            && report.nightLanterns >= 12 && report.changedPixels > 35000
            && paper.All(node => node.sharedMaterial == nightPaper) && river.GetFloat("_Night") == 1f;
        foreach (var mesh in avatar)
            mesh.enabled = true;
        foreach (var delay in WalkRoute(route.Reverse().ToArray(), report.walks[1]))
            yield return delay;
    }

    IEnumerable<YieldInstruction> WalkRoute(Vector3[] path, Walk result)
    {
        var samples = new List<float>();
        var supported = new HashSet<string>();
        var goal = 1;
        var carry = 0f;
        var began = Time.realtimeSinceStartupAsDouble;
        var previous = began;
        while (goal < path.Length && Time.realtimeSinceStartupAsDouble - began < 19f)
        {
            yield return null;
            var now = Time.realtimeSinceStartupAsDouble;
            samples.Add((float)(now - previous) * 1000);
            previous = now;
            carry += Mathf.Min(Time.unscaledDeltaTime, .055f);
            while (carry >= .018f && goal < path.Length)
            {
                carry -= .018f;
                var start = actor.transform.position;
                var offset = path[goal] - start;
                offset.y = 0;
                if (offset.magnitude < .105f)
                {
                    goal++;
                    continue;
                }
                facing = offset.normalized;
                actor.Move(facing * Mathf.Min(Speed * .018f, offset.magnitude) + Vector3.down * .138f);
                var finish = actor.transform.position;
                result.distanceMeters += new Vector2(finish.x - start.x, finish.z - start.z).magnitude;
                if (Ground(finish, out var hit))
                {
                    supported.Add(hit.collider.name);
                    result.maxGroundGapMeters = Mathf.Max(result.maxGroundGapMeters, finish.y - hit.point.y);
                }
                else
                    result.groundMisses++;
            }
            Follow();
            if (Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius - .022f,
                    followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
                result.cameraOverlaps++;
        }
        result.waypoints = goal;
        result.support = supported.OrderBy(name => name).ToArray();
        result.samples = samples.Count;
        if (samples.Count > 0)
        {
            samples.Sort();
            result.averageFps = 1000 / samples.Average();
            result.p95Milliseconds = samples[Mathf.CeilToInt(samples.Count * .95f) - 1];
            result.p99Milliseconds = samples[Mathf.CeilToInt(samples.Count * .99f) - 1];
        }
        result.pass = goal == path.Length && result.groundMisses == 0 && result.cameraOverlaps == 0
            && result.maxGroundGapMeters <= .29f && result.averageFps >= 60f
            && new[] { "Solid_YanGateRoad", "Solid_YanTimberBridge", "Solid_YanMarketCourt" }.All(supported.Contains);
    }

    bool Obstruction(Collider expected, Vector3 pivot, Vector3 ideal, out float requested, out float resolved)
    {
        requested = ideal.magnitude;
        var eye = followCamera.Resolve(pivot, pivot + ideal);
        resolved = Vector3.Distance(pivot, eye);
        return Physics.Raycast(pivot, ideal.normalized, out var hit, requested, followCamera.blockingLayers,
            QueryTriggerInteraction.Ignore) && hit.collider == expected && resolved < hit.distance
            && !Physics.CheckSphere(eye, S4LandmarkCamera.Radius, followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
    }

    static int ChangedPixels(Color32[] day, Color32[] night, int threshold = 42)
    {
        var count = 0;
        for (var i = 0; i < day.Length; i++)
        {
            var a = day[i];
            var b = night[i];
            if (Mathf.Abs(a.r - b.r) + Mathf.Abs(a.g - b.g) + Mathf.Abs(a.b - b.b) >= threshold)
                count++;
        }
        return count;
    }

    static Color32[] Capture(string folder, Report report, string label)
    {
        var screenshot = ScreenCapture.CaptureScreenshotAsTexture();
        try
        {
            var path = label + ".png";
            report.screenshots.Add(path);
            File.WriteAllBytes(Path.Combine(folder, path), screenshot.EncodeToPNG());
            return screenshot.GetPixels32();
        }
        finally
        {
            Destroy(screenshot);
        }
    }

    bool Ground(Vector3 at, out RaycastHit hit) => Physics.Raycast(at + Vector3.up * .62f, Vector3.down, out hit,
        1.37f, followCamera.blockingLayers, QueryTriggerInteraction.Ignore);

    void Place(Vector3 at)
    {
        if (Ground(at, out var hit))
            at.y = hit.point.y + .052f;
        actor.enabled = false;
        actor.transform.position = at;
        actor.enabled = true;
        Physics.SyncTransforms();
    }

    void Follow()
    {
        var pivot = actor.transform.position + Vector3.up * 1.25f;
        followCamera.Follow(pivot, pivot - facing * 3.74f + Vector3.up * 1.43f);
    }

    void Show(Vector3 eye, Vector3 target) =>
        cameraView.transform.SetPositionAndRotation(eye, Quaternion.LookRotation(target - eye, Vector3.up));
}

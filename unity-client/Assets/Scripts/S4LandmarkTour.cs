using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;

public sealed class S4LandmarkTour : MonoBehaviour
{
    [Serializable]
    public sealed class Obstacle
    {
        public string kind;
        public Collider collider;
    }

    [Serializable]
    public sealed class Biome
    {
        public string id;
        public string title;
        public string scope;
        public string kind;
        public string referenceFeatures;
        public string proceduralScope;
        public GameObject root;
        public GameObject probeRoot;
        public Vector3[] route;
        public Vector3[] flightRoute;
        public Vector3 anchor;
        public Vector3 seam;
        public Color skyColor;
        public Obstacle[] obstacles;
        public int importedSolidColliders;
        public int importedRenderers;
        public string adjoiningBiome;
        public bool crowdModel;
    }

    [Serializable]
    sealed class ObstacleResult
    {
        public string kind;
        public bool bodyStopped;
        public bool cameraRetracted;
        public bool cameraClear;
        public float cameraDistance;
    }

    [Serializable]
    sealed class FrameStats
    {
        public int frames;
        public float sampledSeconds;
        public float meanFps;
        public float percentile95FrameMs;
        public float percentile99FrameMs;
    }

    [Serializable]
    sealed class BiomeResult
    {
        public string id;
        public string title;
        public string scope;
        public string kind;
        public string referenceFeatures;
        public string proceduralScope;
        public Vector3[] routeWaypointsUnity;
        public int importedSolidColliders;
        public int importedRenderers;
        public string adjoiningBiome;
        public bool crowdModel;
        public float routeMeters;
        public float routeCompletedMeters;
        public int routeSamples;
        public int bodyOverlapSamples;
        public int cameraOverlapSamples;
        public int cameraCorrections;
        public float routeMinGroundGap;
        public bool routeDone;
        public Vector3 routeEndpoint;
        public Vector3 nextWaypoint;
        public string lastSideContact;
        public bool seamGroundComplete;
        public float maximumSeamHeightDelta;
        public bool cameraSeamClear;
        public ObstacleResult[] obstacles;
        public FrameStats frames;
        public string screenshot;
        public int shaderErrorPixels;
        public UrbanFlightResult urbanFlight;
        public bool pass;
    }

    [Serializable]
    sealed class CloudResult
    {
        public float startHeight;
        public float deckBottom;
        public float deckTop;
        public float maxHeight;
        public bool crossedInSequence;
        public int belowToInsideChangedPixels;
        public int insideToAboveChangedPixels;
        public int cloudDeckVisiblePixels;
        public int shaderErrorPixels;
        public FrameStats frames;
        public string[] screenshots = Array.Empty<string>();
        public bool pass;
    }

    [Serializable]
    sealed class UrbanFlightResult
    {
        public Vector3[] waypoints;
        public int completedWaypoints;
        public int bodyOverlapSamples;
        public int cameraOverlapSamples;
        public float distance;
        public float heightRange;
        public FrameStats frames;
        public string screenshot;
        public bool pass;
    }

    [Serializable]
    sealed class Report
    {
        public string status = "FAIL";
        public bool baseline;
        public string unityVersion;
        public string graphicsDevice;
        public string inputsSha256;
        public bool standalonePlayer;
        public int width;
        public int height;
        public List<BiomeResult> biomes = new();
        public CloudResult cloud;
        public string error;
    }

    public Camera airCamera;
    public S4LandmarkCamera followCamera;
    public CharacterController actor;
    public GameObject cloudDeck;
    public TextAsset inputsSha;
    public S4LandmarkContact contact;
    public bool baseline;
    public int expectedLandmarkCount;
    public Biome[] biomes;

    internal const float CloudBottom = 50f;
    internal const float CloudTop = 81f;
    const float WalkSpeed = 6.6f;
    int selected;
    bool automated;
    bool flying;
    Vector3 look = Vector3.forward;

    void Start()
    {
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        Application.runInBackground = true;
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4LandmarkOutput");
        automated = index >= 0 && index + 1 < args.Length;
        if (automated)
            StartCoroutine(Acceptance(args[index + 1]));
        else
            Activate(0);
    }

    void Update()
    {
        if (automated || Keyboard.current == null)
            return;
        var k = Keyboard.current;
        var keys = new[] { k.digit1Key, k.digit2Key, k.digit3Key, k.digit4Key,
            k.digit5Key, k.digit6Key, k.digit7Key, k.digit8Key, k.digit9Key, k.digit0Key,
            k.minusKey, k.f1Key, k.f2Key, k.f3Key, k.f4Key };
        var change = Array.FindIndex(keys, key => key.wasPressedThisFrame);
        if (change >= 0 && change < biomes.Length)
            Activate(change);
        if (k.rKey.wasPressedThisFrame)
            Activate(selected);
        if (k.gKey.wasPressedThisFrame)
        {
            flying = !flying;
            actor.enabled = !flying;
            if (!flying)
                Place(biomes[selected].anchor);
        }
        var speed = Mathf.Min(Time.deltaTime, .06f);
        var horizontal = new Vector3((k.dKey.isPressed ? 1 : 0) - (k.aKey.isPressed ? 1 : 0), 0,
            (k.wKey.isPressed ? 1 : 0) - (k.sKey.isPressed ? 1 : 0));
        if (horizontal.sqrMagnitude > .02f)
            look = horizontal.normalized;
        if (flying)
        {
            var lift = (k.spaceKey.isPressed ? 1 : 0) - (k.leftCtrlKey.isPressed ? 1 : 0);
            var next = actor.transform.position + speed * (horizontal * 16f + Vector3.up * lift * 27f);
            actor.transform.position = new Vector3(next.x, Mathf.Clamp(next.y, 2f, 205f), next.z);
            FollowFlight(look);
        }
        else
        {
            actor.Move(horizontal.normalized * (WalkSpeed * speed) + Vector3.down * .08f);
            FollowWalk(look);
        }
    }

    void Activate(int index)
    {
        for (var i = 0; i < biomes.Length; i++)
            biomes[i].root.SetActive(i == index);
        selected = index;
        flying = false;
        actor.enabled = true;
        cloudDeck.SetActive(true);
        var scene = biomes[index];
        scene.probeRoot.SetActive(false);
        Physics.SyncTransforms();
        Place(scene.route[0]);
        look = Direction(scene.route[0], scene.route[1]);
        FollowWalk(look);
    }

    IEnumerator Acceptance(string output)
    {
        Directory.CreateDirectory(output);
        var report = new Report
        {
            baseline = baseline,
            unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(),
            standalonePlayer = !Application.isEditor,
            inputsSha256 = inputsSha.text.Trim(),
            width = Screen.width,
            height = Screen.height
        };
        foreach (var index in Enumerable.Range(0, biomes.Length))
        {
            var test = MeasureBiome(index, output, report);
            yield return Drive(test, report);
            if (!string.IsNullOrEmpty(report.error))
                break;
        }
        if (report.biomes.Count == biomes.Length && string.IsNullOrEmpty(report.error))
            yield return Drive(MeasureCloud(output, report), report);
        if (report.standalonePlayer && report.graphicsDevice == "Metal" && report.biomes.Count(row => row.kind == "biome") == 8
            && report.biomes.Count(row => row.kind == "landmark") == expectedLandmarkCount
            && report.biomes.All(row => row.pass) && report.cloud?.pass == true)
            report.status = "PASS";

        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true));
        Debug.Log($"S4 八群系验收 {report.status}");
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    static IEnumerator Drive(IEnumerator operation, Report report)
    {
        for (;;)
        {
            object wait;
            try
            {
                if (!operation.MoveNext())
                    yield break;
                wait = operation.Current;
            }
            catch (Exception error)
            {
                report.error = error.ToString();
                yield break;
            }
            yield return wait;
        }
    }

    IEnumerator MeasureBiome(int index, string output, Report report)
    {
        Activate(index);
        var biome = biomes[index];
        var row = new BiomeResult
        {
            id = biome.id, title = biome.title, scope = biome.scope, kind = biome.kind,
            referenceFeatures = biome.referenceFeatures, proceduralScope = biome.proceduralScope,
            routeWaypointsUnity = biome.route,
            importedSolidColliders = biome.importedSolidColliders, importedRenderers = biome.importedRenderers,
            adjoiningBiome = biome.adjoiningBiome, crowdModel = biome.crowdModel,
            routeMinGroundGap = float.PositiveInfinity
        };
        report.biomes.Add(row);
        biome.probeRoot.SetActive(true);
        Physics.SyncTransforms();
        row.obstacles = biome.obstacles.Select(TestObstacle).ToArray();
        biome.probeRoot.SetActive(false);
        Physics.SyncTransforms();
        TestSeam(biome, row);
        Place(biome.route[0]);
        var cameraStart = followCamera.ObstructionCorrections;
        contact.Clear();

        // 预热当前群系的可见材质与阴影，截图安排在计时结束后。
        FollowWalk(Direction(biome.route[0], biome.route[1]));
        for (var i = 0; i < 18; i++)
            yield return null;

        var lengths = new List<float>();
        var legs = new List<Vector3> { biome.route[0] };
        legs.AddRange(biome.route.Skip(1));
        legs.AddRange(biome.route.Reverse().Skip(1));
        row.routeMeters = legs.Zip(legs.Skip(1), (a, b) => Vector3.Distance(a, b)).Sum();
        var routeTimeLimit = Mathf.Max(17f, row.routeMeters / WalkSpeed + 8f);
        var started = Time.realtimeSinceStartupAsDouble;
        var previousFrame = started;
        var lastPosition = actor.transform.position;
        var leg = 1;
        var movementTime = 0f;
        while (leg < legs.Count && Time.realtimeSinceStartupAsDouble - started < routeTimeLimit)
        {
            yield return null;
            var now = Time.realtimeSinceStartupAsDouble;
            lengths.Add((float)(now - previousFrame));
            previousFrame = now;
            const float travelStep = .0125f;
            movementTime += Mathf.Clamp(Time.unscaledDeltaTime, .0001f, .065f);
            while (movementTime >= travelStep && leg < legs.Count)
            {
                movementTime -= travelStep;
                var flat = Vector3.ProjectOnPlane(legs[leg] - actor.transform.position, Vector3.up);
                if (flat.magnitude <= .17f)
                {
                    leg++;
                    continue;
                }
                var forward = flat.normalized;
                look = Vector3.Slerp(look, forward, travelStep * 9f);
                actor.Move(Vector3.ClampMagnitude(flat, WalkSpeed * travelStep) + Vector3.down * .05f);
            }
            FollowWalk(look);
            row.routeSamples++;
            var foot = actor.transform.position;
            row.routeCompletedMeters += Vector3.ProjectOnPlane(foot - lastPosition, Vector3.up).magnitude;
            lastPosition = foot;
            if (Physics.CheckCapsule(foot + Vector3.up * .51f, foot + Vector3.up * 1.43f,
                    .23f, followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
                row.bodyOverlapSamples++;
            if (!CameraClear())
                row.cameraOverlapSamples++;
            if (Ground(foot, out var ground))
                row.routeMinGroundGap = Mathf.Min(row.routeMinGroundGap, foot.y - ground);
        }
        if (float.IsInfinity(row.routeMinGroundGap))
            row.routeMinGroundGap = -999f;
        row.routeDone = leg == legs.Count;
        row.routeEndpoint = actor.transform.position;
        row.nextWaypoint = legs[Mathf.Min(leg, legs.Count - 1)];
        row.lastSideContact = contact.LastSide;
        row.cameraCorrections = followCamera.ObstructionCorrections - cameraStart;
        row.frames = Stats(lengths);

        Place(biome.anchor);
        FollowWalk(Direction(biome.route[0], biome.route[1]));
        yield return null;
        row.screenshot = biome.id + ".png";
        row.shaderErrorPixels = CountShaderErrors(SaveFrame(output, row.screenshot, 1280, 720));
        row.pass = row.routeDone && row.routeSamples > 40 && row.bodyOverlapSamples == 0
            && row.cameraOverlapSamples == 0 && row.routeMinGroundGap >= -.10f && row.shaderErrorPixels < 15
            && row.seamGroundComplete && row.maximumSeamHeightDelta <= .08f && row.cameraSeamClear
            && row.obstacles.All(obstacle => obstacle.bodyStopped && obstacle.cameraRetracted && obstacle.cameraClear)
            && row.frames.meanFps >= 60f && (baseline || (row.importedSolidColliders > 0 && row.importedRenderers > 0));
        if (biome.flightRoute is { Length: > 0 })
        {
            row.urbanFlight = new UrbanFlightResult { waypoints = biome.flightRoute };
            yield return MeasureUrbanFlight(biome, row.urbanFlight, output);
            row.pass &= row.urbanFlight.pass;
        }
        Debug.Log($"S4 {row.id} 走完 {row.routeDone}，帧率 {row.frames.meanFps:F1}，结果 {row.pass}");
    }

    IEnumerator MeasureUrbanFlight(Biome biome, UrbanFlightResult result, string output)
    {
        actor.enabled = false;
        var route = biome.flightRoute;
        var samples = new List<float>();
        actor.transform.position = route[0];
        FollowFlight(Direction(route[0], route[1]));
        for (var index = 0; index < 12; index++)
            yield return null;
        result.completedWaypoints = 1;
        result.heightRange = route.Max(point => point.y) - route.Min(point => point.y);
        var previous = Time.realtimeSinceStartupAsDouble;
        var started = previous;
        while (result.completedWaypoints < route.Length && Time.realtimeSinceStartupAsDouble - started < 30f)
        {
            yield return null;
            var now = Time.realtimeSinceStartupAsDouble;
            var elapsed = (float)(now - previous);
            previous = now;
            samples.Add(elapsed);
            var from = actor.transform.position;
            var target = route[result.completedWaypoints];
            var to = Vector3.MoveTowards(from, target, 16f * Mathf.Min(elapsed, .035f));
            actor.transform.position = to;
            var heading = Direction(from, target);
            FollowFlight(heading);
            result.distance += Vector3.Distance(from, to);
            if (Physics.CheckCapsule(to + Vector3.up * .40f, to + Vector3.up * 1.43f, .28f,
                    followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
                result.bodyOverlapSamples++;
            if (!CameraClear())
                result.cameraOverlapSamples++;
            if (to == target)
                result.completedWaypoints++;
        }
        result.frames = Stats(samples);
        result.screenshot = biome.id + "-flight.png";
        var shaderErrors = CountShaderErrors(SaveFrame(output, result.screenshot, 1280, 720));
        result.pass = result.completedWaypoints == route.Length && result.heightRange >= 10f
            && result.distance >= 20f && result.bodyOverlapSamples == 0 && result.cameraOverlapSamples == 0
            && result.frames.meanFps >= 60f && shaderErrors < 15;
        Place(biome.anchor);
    }

    void TestSeam(Biome biome, BiomeResult row)
    {
        var heights = new List<float>();
        var start = biome.seam - Vector3.forward * 2f;
        var end = biome.seam + Vector3.forward * 2f;
        row.seamGroundComplete = true;
        for (var index = 0; index <= 16; index++)
        {
            if (Ground(Vector3.Lerp(start, end, index / 16f), out var ground))
                heights.Add(ground);
            else
                row.seamGroundComplete = false;
        }
        row.maximumSeamHeightDelta = heights.Count < 2 ? 999f :
            heights.Zip(heights.Skip(1), (left, right) => Mathf.Abs(left - right)).Max();
        row.cameraSeamClear = true;
        foreach (var heading in new[] { Vector3.forward, Vector3.back })
        {
            var from = heading.z > 0 ? start : end;
            Place(from);
            for (var step = 0; step < 45; step++)
            {
                actor.Move(heading * .1f + Vector3.down * .07f);
                FollowWalk(heading);
                row.cameraSeamClear &= CameraClear();
            }
            row.seamGroundComplete &= Mathf.Abs(actor.transform.position.z - (from.z + heading.z * 4.5f)) <= .22f;
        }
    }

    ObstacleResult TestObstacle(Obstacle obstacle)
    {
        var bounds = obstacle.collider.bounds;
        var eyeHeight = Mathf.Clamp(1.15f, bounds.min.y + .14f, bounds.max.y - .13f);
        var pivot = new Vector3(bounds.min.x - 2.3f, eyeHeight, bounds.center.z);
        var target = new Vector3(bounds.max.x + 1.4f, eyeHeight, bounds.center.z);
        var count = followCamera.ObstructionCorrections;
        followCamera.Follow(pivot, target);
        var result = new ObstacleResult
        {
            kind = obstacle.kind, cameraDistance = followCamera.LastDistance,
            cameraRetracted = followCamera.ObstructionCorrections > count,
            cameraClear = CameraClear()
        };
        Place(new Vector3(pivot.x, 0, pivot.z));
        var blocked = false;
        var attempts = Mathf.CeilToInt((target.x - pivot.x) / .10f) + 5;
        for (var step = 0; step < attempts; step++)
        {
            var moved = actor.Move(Vector3.right * .10f + Vector3.down * .04f);
            // 首次触壁测正面阻挡，后续沿曲面绕行另由巡游路段验证。
            if ((moved & CollisionFlags.Sides) == 0)
                continue;
            blocked = true;
            break;
        }
        result.bodyStopped = blocked && actor.transform.position.x < bounds.center.x
            && actor.transform.position.x > pivot.x + .3f;
        return result;
    }

    IEnumerator MeasureCloud(string output, Report report)
    {
        Activate(0);
        actor.enabled = false;
        var origin = actor.transform.position;
        origin.y = 4f;
        var result = new CloudResult { startHeight = origin.y, deckBottom = CloudBottom, deckTop = CloudTop, maxHeight = origin.y };
        report.cloud = result;
        var samples = new List<float>();
        var views = new List<string>();
        var thumbnails = new List<Color32[]>();
        var phases = new List<int>();
        actor.transform.position = origin;
        FollowFlight(Vector3.forward);
        for (var i = 0; i < 12; i++)
            yield return null;

        var previous = Time.realtimeSinceStartupAsDouble;
        var flightTime = 0f;
        while (flightTime < 5f)
        {
            yield return null;
            var now = Time.realtimeSinceStartupAsDouble;
            var tick = Mathf.Clamp((float)(now - previous), .0001f, .08f);
            samples.Add((float)(now - previous));
            previous = now;
            flightTime += tick;
            var height = Mathf.Lerp(origin.y, 150f, flightTime / 5f);
            result.maxHeight = Mathf.Max(result.maxHeight, height);
            actor.transform.position = origin + Vector3.up * (height - origin.y) + Vector3.forward * (flightTime * 3f);
            FollowFlight(Vector3.forward);
            var phase = height < 22f ? 0 : height >= 58f && height <= 73f ? 1 : height > 133f ? 2 : -1;
            if (phase == phases.Count)
            {
                phases.Add(phase);
                var id = new[] { "flight-below", "flight-in-cloud", "flight-above" }[phase] + ".png";
                views.Add(id);
                result.shaderErrorPixels += CountShaderErrors(SaveFrame(output, id, 1280, 720));
                thumbnails.Add(SaveFrame(null, null, 136, 78));
                // 计时只采真实游戏帧，跳过同步截屏阻塞。
                previous = Time.realtimeSinceStartupAsDouble;
            }
        }
        result.crossedInSequence = phases.SequenceEqual(new[] { 0, 1, 2 });
        result.frames = Stats(samples);
        result.screenshots = views.ToArray();
        if (thumbnails.Count == 3)
        {
            result.belowToInsideChangedPixels = PixelDifference(thumbnails[0], thumbnails[1]);
            result.insideToAboveChangedPixels = PixelDifference(thumbnails[1], thumbnails[2]);
        }
        var withCloud = SaveFrame(null, null, 136, 78);
        try
        {
            cloudDeck.SetActive(false);
            result.cloudDeckVisiblePixels = PixelDifference(withCloud, SaveFrame(null, null, 136, 78));
        }
        finally
        {
            cloudDeck.SetActive(true);
        }
        result.pass = result.maxHeight >= 145f && result.crossedInSequence && result.frames.meanFps >= 60f
            && result.belowToInsideChangedPixels >= 1200 && result.insideToAboveChangedPixels >= 1200
            && result.cloudDeckVisiblePixels >= 1600 && result.shaderErrorPixels < 15;
    }

    internal static int CountShaderErrors(Color32[] rows) =>
        rows.Count(pixel => pixel.r >= 245 && pixel.b >= 245 && pixel.g <= 9);

    internal static int PixelDifference(Color32[] first, Color32[] second) => first.Where((a, index) =>
    {
        var b = second[index];
        return Mathf.Abs(a.r - b.r) + Mathf.Abs(a.g - b.g) + Mathf.Abs(a.b - b.b) > 36;
    }).Count();

    bool Ground(Vector3 spot, out float height)
    {
        if (Physics.Raycast(spot + Vector3.up * 2.1f, Vector3.down, out var hit, 6f,
                followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
        {
            height = hit.point.y;
            return true;
        }
        height = 0;
        return false;
    }

    void Place(Vector3 feet)
    {
        if (Ground(feet, out var groundY))
            feet.y = groundY;
        actor.enabled = false;
        actor.transform.position = feet + Vector3.up * .06f;
        actor.enabled = true;
        Physics.SyncTransforms();
    }

    static Vector3 Direction(Vector3 start, Vector3 end)
    {
        var direction = Vector3.ProjectOnPlane(end - start, Vector3.up);
        return direction.sqrMagnitude > .01f ? direction.normalized : Vector3.forward;
    }

    void FollowWalk(Vector3 facing)
    {
        var pivot = actor.transform.position + Vector3.up * 1.40f;
        var right = Vector3.Cross(Vector3.up, facing).normalized;
        followCamera.Follow(pivot + right * .26f, pivot - facing * 5.9f + Vector3.up * 1.75f + right * 1.72f);
        Atmosphere(0);
    }

    void FollowFlight(Vector3 facing)
    {
        var origin = actor.transform.position;
        var pivot = origin + facing * (origin.y > CloudTop ? 38f : 15f) - Vector3.up * (origin.y > CloudTop ? 19f : 0f);
        var eye = origin - facing * 12f + Vector3.up * 6f + Vector3.right * 3f;
        followCamera.Follow(pivot, eye);
        Atmosphere(origin.y);
    }

    void Atmosphere(float altitude)
        => ApplyFlightAtmosphere(airCamera, biomes[selected].skyColor, altitude);

    internal static void ApplyFlightAtmosphere(Camera camera, Color sky, float altitude)
    {
        var murk = Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(CloudBottom - 10f, 64f, altitude))
            * Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(CloudTop + 12f, 70f, altitude));
        RenderSettings.fog = murk > .01f;
        RenderSettings.fogMode = FogMode.ExponentialSquared;
        RenderSettings.fogColor = Color.Lerp(sky, new Color(.64f, .68f, .72f), murk);
        RenderSettings.fogDensity = .054f * murk;
        camera.backgroundColor = Color.Lerp(sky, RenderSettings.fogColor, murk);
    }

    bool CameraClear() => !Physics.CheckSphere(followCamera.transform.position, S4LandmarkCamera.Radius - .03f,
        followCamera.blockingLayers, QueryTriggerInteraction.Ignore);

    static FrameStats Stats(List<float> lengths)
    {
        if (lengths.Count == 0)
            return new FrameStats();
        var seconds = lengths.Sum();
        lengths.Sort();
        return new FrameStats
        {
            frames = lengths.Count, sampledSeconds = seconds, meanFps = lengths.Count / seconds,
            percentile95FrameMs = lengths[(int)((lengths.Count - 1) * .95f)] * 1000f,
            percentile99FrameMs = lengths[(int)((lengths.Count - 1) * .99f)] * 1000f
        };
    }

    Color32[] SaveFrame(string output, string filename, int width, int height)
        => CaptureFrame(airCamera, output, filename, width, height);

    internal static Color32[] CaptureFrame(Camera camera, string output, string filename, int width, int height)
    {
        var target = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(width, height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        try
        {
            RenderPipeline.SubmitRenderRequest(camera, new RenderPipeline.StandardRequest { destination = target });
            RenderTexture.active = target;
            image.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            if (output != null)
                File.WriteAllBytes(Path.Combine(output, filename), image.EncodeToPNG());
            return image.GetPixels32();
        }
        finally
        {
            RenderTexture.active = previous;
            target.Release();
            Destroy(target);
            Destroy(image);
        }
    }
}

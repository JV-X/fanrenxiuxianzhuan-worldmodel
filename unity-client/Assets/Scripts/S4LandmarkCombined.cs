using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Unity.Profiling;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;

public sealed partial class S4LandmarkCombined : MonoBehaviour
{
    [Serializable]
    public sealed class Tile
    {
        public string id, title, kind;
        public GameObject root;
        public Vector3 center, junction, boundary, entrance;
        public Vector3[] detailedRoute, flightRoute;
        public int solids, renderers;
        public bool roadFacesSouth;
    }

    [Serializable]
    sealed class MapPoint
    {
        public string id, title, kind;
        public Vector3 center, junction, seam, routeEntrance;
        public int solidMeshes, renderers;
        public bool activeFromStart, activeAtEnd;
        public bool roadGround, tileGround, seamPass;
        public float largestSeamGroundStep;
    }

    [Serializable]
    sealed class Timing
    {
        public int frames;
        public float averageFps, p95Milliseconds, p99Milliseconds;
        public long peakDrawCalls;
    }

    [Serializable]
    sealed class Walk
    {
        public string name;
        public Vector3[] route;
        public string[] enteredTiles;
        public bool completed, geometryPass;
        public int waypointsReached, supportedSteps, unsupportedSteps, cameraOverlaps;
        public float traveledMeters, largestGroundGap;
        public Vector3 stoppedAt;
        public int motionSteps, forwardBlockedSteps, lastCollisionFlags;
        public int unfocusedFrames, slowFramesWhileFocused, slowFramesWhileUnfocused;
        public float wallSeconds, simulatedSeconds, maxFrameSeconds, frameTimeAbove50Milliseconds, routeClockBacklog;
        public float lastStepMeters, lastWaypointGap;
        public Timing timing;
        public bool pass;
    }

    [Serializable]
    sealed class View
    {
        public string name, screenshot, coverageMask;
        public Vector3 eye, target;
        public Timing timing;
        public int visibleOpaqueRenderers, visibleOpaqueTiles;
        public string[] visibleTileIds;
        public bool pass;
    }

    [Serializable]
    sealed class Report
    {
        public string mode = "combined";
        public bool performanceOnly, evidenceOnly;
        public bool focusStarted, focusFinished;
        public int focusLosses, unfocusedRunFrames;
        public string status = "FAIL";
        public string arrangement = "八群系与十五处地标共用场景，排列、道路、支路和接缝为自由补全。";
        public string coverageMethod = "同一主相机的投影和剔除范围，独立绘制不透明网格的编号。仅统计深度测试后实际留下像素的渲染器。";
        public string unityVersion, graphicsDevice, inputsSha256, error;
        public bool standalonePlayer, oneLoadedScene, continuousActivation, cameraAvoidancePass, actorWallPass;
        public int width, height, activeBiomeCount, activeLandmarkCount, cameraCorrections, targetFrameRate, vSyncCount;
        public float cameraRequestedDistance, cameraResolvedDistance, actorWallStopDistance;
        public bool lanternsPass, wardPass, breakthroughPass, cauldronPass;
        public S4LandmarkHuangling.Audit huanglingDing;
        public S4LandmarkTianlan.Audit tianlanAvatar;
        public float tripodRiseMeters, heldPalmGapMeters, omenHeightMeters;
        public bool transportPass, transportFarRejected, transportBlockedRejected, transportEffectsReset;
        public int transportCount, transportLitLods;
        public float transportLandingDriftMeters, transportLandingGapMeters;
        public CryingSoulAudit cryingSoul;
        public HanLiDisplayAudit hanLiDisplay;
        public HanLiMotionAudit hanLiMotion;
        public TransitionAudit tiannanTransition;
        public TransitionAudit forbiddenTransition;
        public TransitionAudit starSeaTransition;
        public CityGateAudit cityGateTransition;
        public FlightAudit flight;
        public ManualFlightAudit manualFlight;
        public SpiritPouchAudit spiritPouch;
        public GoldSwarmAudit goldSwarm;
        public CrowdAudit crowdSample;
        public List<CoreCharacterAudit> coreCharacters = new();
        public S4LandmarkLuoyun.NascentSoulAudit nascentSoul;
        public List<BreakageAudit> breakage = new();
        public List<MapPoint> map = new();
        public List<Walk> walks = new();
        public List<View> views = new();
    }

    public Camera cameraView;
    public S4LandmarkCamera followCamera;
    public CharacterController actor;
    public Transform structuralRoot;
    public Collider testWall;
    public Tile[] tiles;
    public Shader coverageShader;
    public TextAsset inputsSha;
    public float westRoad;
    public Vector3 overviewEye, overviewTarget;
    public S4LandmarkYan fortress;
    public S4LandmarkHuanglong defense;
    public S4LandmarkLuoyun cave;
    public S4LandmarkXutian palace;
    public S4OuterSeaTransportRoute transport;
    public S4LandmarkCryingSoul cryingSoul;
    public GameObject cloudDeck;
    public S4LandmarkSpiritPouch spiritPouch;
    public S4LandmarkGoldSwarm goldSwarm;
    public GameObject crowdSample;
    public string crowdSampleSha256;
    public int crowdSampleTriangles;
    [Serializable] sealed class CrowdAudit
    {
        public string sha256;
        public int triangles, changedPixels;
        public bool pass;
    }
    GUIStyle goldSwarmPrompt;
    [Serializable] sealed class TransitionAudit
    {
        public string sha256;
        public int renderers, colliders, changedPixels, overlookChangedPixels;
        public bool pass;
    }

    public S4LandmarkHanLiDisplay hanLiDisplay;
    public GameObject tiannanTransition;
    public string transitionSha256;
    public GameObject forbiddenTransition;
    public string forbiddenTransitionSha256;
    public Vector3[] forbiddenTransitionRoute;
    public GameObject starSeaTransition;
    public string starSeaTransitionSha256;
    public Vector3[] starSeaTransitionRoute;

    const float WalkSpeed = 7f;
    const float TestSpeed = 15f;
    const float WaypointTolerance = .16f;
    Vector3 look = Vector3.back;
    bool testing;
    bool overview;
    RouteFrameTiming routeFrameTiming;
    bool performanceOnly, evidenceOnly;
    Report activeReport;

    void OnApplicationFocus(bool focused)
    {
        if (activeReport != null && !focused)
            activeReport.focusLosses++;
    }

    void LateUpdate()
    {
        if (activeReport != null && !Application.isFocused)
            activeReport.unfocusedRunFrames++;
    }

    void Start()
    {
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        Application.runInBackground = true;
        Place(tiles[1].entrance);
        Follow(look);
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4LandmarkOutput");
        testing = index >= 0 && index + 1 < args.Length;
        if (testing)
        {
            performanceOnly = args.Contains("-s4PerformanceOnly");
            evidenceOnly = args.Contains("-s4EvidenceOnly");
            var targetIndex = Array.IndexOf(args, "-s4RouteTargetFps");
            if (targetIndex >= 0 && targetIndex + 1 < args.Length &&
                int.TryParse(args[targetIndex + 1], out var targetFps) && targetFps >= 60)
                Application.targetFrameRate = targetFps;
            if (Array.IndexOf(args, "-s4RouteVSync") >= 0)
                QualitySettings.vSyncCount = 1;
            if (performanceOnly || Array.IndexOf(args, "-s4RouteFrameTiming") >= 0)
                routeFrameTiming = new RouteFrameTiming(!args.Contains("-s4RouteWallTimingOnly"));
            StartCoroutine(Run(args[index + 1]));
        }
    }

    void Update()
    {
        if (testing || Keyboard.current == null)
            return;

        var keyboard = Keyboard.current;
        if (keyboard.rKey.wasPressedThisFrame)
        {
            EndManualFlight();
            overview = false;
            palace.ResetSequence();
            cave.ResetDisplay();
            defense.ResetWard();
            if (defense.huangling)
                defense.huangling.ResetEffect();
            if (defense.tianlan)
                defense.tianlan.ResetEncounter();
            transport.ResetRoute();
            if (cryingSoul)
                cryingSoul.ResetPose();
            if (spiritPouch)
                spiritPouch.ResetPocket();
            if (goldSwarm)
                goldSwarm.ResetSwarm();
            Place(tiles[1].entrance);
        }
        if (goldSwarm)
            goldSwarm.Advance(Mathf.Min(Time.unscaledDeltaTime, .05f), cameraView.transform);
        if (defense.tianlan)
            defense.tianlan.Advance(Mathf.Min(Time.unscaledDeltaTime, .05f));
        if (transport.InTransit)
        {
            transport.AdvanceTransit(Mathf.Min(Time.unscaledDeltaTime, .05f));
            EaseHanLiIdle();
            Follow(look);
            return;
        }
        if (keyboard.gKey.wasPressedThisFrame)
        {
            overview = !overview;
            if (overview && manualFlying)
                RestoreManualSky();
        }
        if (overview)
        {
            EaseHanLiIdle();
            Show(overviewEye, overviewTarget);
            return;
        }
        var direction = new Vector3((keyboard.dKey.isPressed ? 1 : 0) - (keyboard.aKey.isPressed ? 1 : 0), 0,
            (keyboard.wKey.isPressed ? 1 : 0) - (keyboard.sKey.isPressed ? 1 : 0)).normalized;
        var delta = Mathf.Min(Time.unscaledDeltaTime, .05f);
        if (keyboard.vKey.wasPressedThisFrame && !palace.ShowSequence() && !cave.ShowDisplay())
        {
            if (manualFlying)
                TryLandManualFlight();
            else
                BeginManualFlight();
        }
        if (manualFlying)
        {
            var lift = (keyboard.spaceKey.isPressed ? 1 : 0) - (keyboard.leftCtrlKey.isPressed ? 1 : 0);
            MoveManualFlight(direction, lift, delta);
            return;
        }
        if (keyboard.nKey.wasPressedThisFrame)
            fortress.ToggleLanternsNearby();
        if (keyboard.eKey.wasPressedThisFrame && !transport.TryBegin() && !TryCryingSoul()
            && !palace.BeginSequence() && !cave.BeginDisplay())
            defense.ToggleNearby();
        if (cryingSoul && keyboard.qKey.wasPressedThisFrame)
            cryingSoul.ReleaseHammer();
        if (transport.InTransit || palace.ShowSequence() || cave.ShowDisplay())
        {
            EaseHanLiIdle();
            return;
        }
        if (defense.huangling && keyboard.tKey.wasPressedThisFrame)
            defense.huangling.TryPlay(actor.transform.position);
        if (defense.tianlan)
            defense.HandleTianlan(keyboard);

        if (direction.sqrMagnitude > .01f)
            look = direction;
        if (keyboard.fKey.wasPressedThisFrame)
            TryBreakage(look, true);
        if (keyboard.hKey.wasPressedThisFrame)
            TryBreakage(look, false);
        if (goldSwarm && keyboard.jKey.wasPressedThisFrame)
            TryGoldSwarm();
        if (spiritPouch && keyboard.pKey.wasPressedThisFrame)
            spiritPouch.TryBegin(actor.transform.position, look);
        var speed = hanLiDisplay && hanLiDisplay.HasMotion
            ? (keyboard.leftShiftKey.isPressed ? S4LandmarkHanLiDisplay.RunMetersPerSecond : S4LandmarkHanLiDisplay.WalkMetersPerSecond)
            : (keyboard.leftShiftKey.isPressed ? TestSpeed : WalkSpeed);
        MoveActor(direction * (speed * delta) + Vector3.down * .12f, delta);
        if (cryingSoul)
            cryingSoul.Advance(Mathf.Min(Time.unscaledDeltaTime, .05f));
        if (spiritPouch)
            spiritPouch.Advance(delta);
        Follow(look);
    }

    void OnGUI()
    {
        if (testing || manualFlying || overview || transport.InTransit)
            return;
        if (defense.tianlan)
            defense.tianlan.DrawPrompt(actor.transform.position);
        if (!goldSwarm || !goldSwarm.Ready(actor.transform.position))
            return;
        if (goldSwarmPrompt == null)
        {
            goldSwarmPrompt = new GUIStyle(GUI.skin.label);
            goldSwarmPrompt.font = Font.CreateDynamicFontFromOSFont("PingFang SC", 17);
            goldSwarmPrompt.fontSize = 17;
        }
        var action = goldSwarm.Dashing ? "三束掠过" : "汇聚成形";
        var text = goldSwarm.Playing ? action : "J  放出噬金虫 · 自由视角补全";
        GUI.Label(new Rect(18, Screen.height - 62, 480, 35), text, goldSwarmPrompt);
    }

    bool TryCryingSoul(bool withHammer = true) => cryingSoul && cryingSoul.TryBegin(actor.transform.position, transport.HasArrived, withHammer);

    IEnumerator Run(string output)
    {
        Directory.CreateDirectory(output);
        var report = new Report
        {
            standalonePlayer = !Application.isEditor,
            performanceOnly = performanceOnly,
            evidenceOnly = evidenceOnly,
            unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(),
            width = Screen.width,
            height = Screen.height,
            inputsSha256 = inputsSha.text.Trim(),
            oneLoadedScene = UnityEngine.SceneManagement.SceneManager.loadedSceneCount == 1,
            continuousActivation = true,
            focusStarted = Application.isFocused
        };
        activeReport = report;
        var check = CheckWorld(output, report);
        for (;;)
        {
            object wait;
            try
            {
                if (!check.MoveNext())
                    break;
                wait = check.Current;
            }
            catch (Exception error)
            {
                report.error = error.ToString();
                break;
            }
            yield return wait;
        }
        check.Dispose();

        var active = tiles.Where(tile => tile.root.activeInHierarchy).ToArray();
        report.activeBiomeCount = active.Count(tile => tile.kind == "biome");
        report.activeLandmarkCount = active.Count(tile => tile.kind == "landmark");
        foreach (var point in report.map)
            point.activeAtEnd = active.Any(tile => tile.id == point.id);
        var routesPass = report.standalonePlayer && report.graphicsDevice == "Metal" && report.oneLoadedScene
            && report.continuousActivation && report.activeBiomeCount == 8 && report.activeLandmarkCount == 15
            && report.map.Count == tiles.Length && report.map.All(point => point.activeFromStart && point.activeAtEnd && point.seamPass)
            && report.walks.Count == 8 + breakageSites.Length + (forbiddenTransition ? 1 : 0) + (starSeaTransition ? 1 : 0)
                + (cityGateTransition ? 2 : 0)
            && report.walks.All(walk => walk.pass)
            && report.breakage.Count == breakageSites.Length && report.breakage.All(row => row.pass)
            && report.flight is { pass: true } && report.transportPass && report.actorWallPass
            && string.IsNullOrEmpty(report.error);
        if (routesPass && (performanceOnly || (
            report.views.Count == 3 && report.views.All(view => view.pass)
            && report.lanternsPass && report.wardPass && report.breakthroughPass && report.cauldronPass
            && (!defense.huangling || report.huanglingDing is { pass: true })
            && (!defense.tianlan || report.tianlanAvatar is { pass: true })
            && report.transportPass && (!cryingSoul || report.cryingSoul is { pass: true })
            && (!hanLiDisplay || report.hanLiDisplay is { pass: true })
            && (!hanLiDisplay || !hanLiDisplay.HasMotion || report.hanLiMotion is { pass: true })
            && (!tiannanTransition || report.tiannanTransition is { pass: true })
            && (!forbiddenTransition || report.forbiddenTransition is { pass: true })
            && (!starSeaTransition || report.starSeaTransition is { pass: true })
            && (!cityGateTransition || report.cityGateTransition is { pass: true })
            && report.manualFlight is { pass: true }
            && (!spiritPouch || report.spiritPouch is { pass: true })
            && (!goldSwarm || report.goldSwarm is { pass: true })
            && (!crowdSample || report.crowdSample is { pass: true })
            && report.coreCharacters.Count == coreActors.Length && report.coreCharacters.All(row => row.pass)
            && (string.IsNullOrEmpty(cave.nascentSoulSha) || report.nascentSoul is { pass: true })
            && report.cameraAvoidancePass)))
            report.status = "PASS";

        report.focusFinished = Application.isFocused;
        activeReport = null;
        report.targetFrameRate = Application.targetFrameRate;
        report.vSyncCount = QualitySettings.vSyncCount;
        routeFrameTiming?.Save(Path.Combine(output, "route-frame-timing.csv"));
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true));
        Debug.Log($"S4 {tiles.Length} 地块合体验收 {report.status}。");
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    IEnumerator<YieldInstruction> CheckWorld(string output, Report report)
    {
        Physics.SyncTransforms();
        foreach (var tile in tiles)
            report.map.Add(CheckSeam(tile));

        using var draws = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Draw Calls Count", 1);
        var yue = Find("yue-town");
        var market = Find("tainan-market");
        var yan = Find("yan-fortress-route");
        var luoyun = Find("luoyun-breakthrough");
        var huanglong = Find("huanglong-defense");
        var xutian = Find("xutian-inner-hall");
        var swamp = Find("forbidden-swamp");
        var sea = Find("star-sea");
        var port = Find("coastal-mountain-port");
        if (!performanceOnly)
            foreach (var instruction in CheckCoreCharacters(report, output))
                yield return instruction;
        if (crowdSample && !performanceOnly)
        {
            var skins = crowdSample.GetComponentsInChildren<SkinnedMeshRenderer>();
            var triangles = skins.Sum(skin => Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                .Sum(part => (int)skin.sharedMesh.GetIndexCount(part) / 3));
            var audit = new CrowdAudit { sha256 = crowdSampleSha256, triangles = triangles };
            var target = crowdSample.transform.position + Vector3.up * .86f;
            foreach (var instruction in CheckTransitionView(crowdSample, output, "huang-feng-crowd",
                target + new Vector3(2.8f, .65f, -3.3f), target, pixels => audit.changedPixels = pixels))
                yield return instruction;
            audit.pass = triangles == crowdSampleTriangles && audit.changedPixels > 2000;
            report.crowdSample = audit;
        }
        var westFirst = new Vector3(westRoad, 0, swamp.junction.z);
        var westSecond = new Vector3(westRoad, 0, sea.junction.z);
        var densePath = new[] { yue.entrance, yue.junction, market.junction, market.entrance,
            market.junction, yan.junction, yan.entrance };
        var distantPath = new[] { swamp.entrance, swamp.junction, westFirst, westSecond, sea.junction,
            sea.entrance, sea.junction, port.junction, port.entrance };
        foreach (var instruction in CheckWalk(report, "天南密集区三地块", densePath, new[] { yue, market, yan }, draws))
            yield return instruction;
        foreach (var instruction in CheckWalk(report, "禁地至星海港口", distantPath, new[] { swamp, sea, port }, draws))
            yield return instruction;

        CheckWall(report, market);
        foreach (var instruction in CheckDetailedLandmarks(report, output, draws, yan, huanglong, luoyun, xutian))
            yield return instruction;
        if (cryingSoul)
            report.cryingSoul = new CryingSoulAudit
            {
                rejectedBeforeArrival = !cryingSoul.TryBegin(cryingSoul.transform.position, transport.HasArrived)
            };
        foreach (var instruction in CheckTransport(report, output, draws))
            yield return instruction;
        if (!performanceOnly)
        {
            if (hanLiDisplay && report.transportPass)
                foreach (var instruction in CheckHanLiDisplay(report, output))
                    yield return instruction;
            if (cryingSoul)
                foreach (var instruction in CheckCryingSoul(report, output))
                    yield return instruction;
            if (hanLiDisplay && hanLiDisplay.HasMotion)
                foreach (var instruction in CheckHanLiMotion(report, output, market))
                    yield return instruction;
        }
        foreach (var site in breakageSites)
            foreach (var instruction in CheckBreakage(site, report, output, draws))
                yield return instruction;
        if (!performanceOnly)
        {
            foreach (var instruction in CheckView(report, output, "tiannan-dense", new Vector3(149, 44, 77),
                new Vector3(162, 0, -23), new[] { yue.id, market.id, yan.id }, draws))
                yield return instruction;
            foreach (var instruction in CheckView(report, output, "xinghai-port-and-mountain", new Vector3(190, 95, -67),
                new Vector3(190, 9, -188), new[] { port.id, "celestial-city-watergate", "celestial-sacred-mountain" }, draws))
                yield return instruction;
            foreach (var instruction in CheckView(report, output, "combined-overview", overviewEye,
                overviewTarget, tiles.Select(tile => tile.id).ToArray(), draws))
                yield return instruction;
            if (tiannanTransition)
            {
                var row = MeasureTransition(tiannanTransition, transitionSha256);
                report.tiannanTransition = row;
                foreach (var instruction in CheckTransitionView(tiannanTransition, output, "tiannan-transition",
                             new Vector3(32.5f, 1.72f, 44.5f), new Vector3(48f, 1.22f, 31f), pixels => row.changedPixels = pixels))
                    yield return instruction;
                row.pass = row.renderers > 0 && row.colliders == 0 && row.changedPixels > 5000;
            }
        }
        if (forbiddenTransition)
        {
            report.forbiddenTransition = MeasureTransition(forbiddenTransition, forbiddenTransitionSha256);
            foreach (var instruction in CheckWalkingTransition(report, output, draws, report.forbiddenTransition,
                         forbiddenTransition, forbiddenTransitionRoute, new[] { swamp }, 5.5f,
                         "山脚古道转入禁地沼泽", "forbidden-transition",
                         new Vector3(-.72f, 1.69f, -53.7f), new Vector3(3.1f, 1.1f, -73f),
                         new Vector3(-38f, 60f, -30f), new Vector3(1f, -.3f, -54f)))
                yield return instruction;
        }
        if (starSeaTransition)
        {
            report.starSeaTransition = MeasureTransition(starSeaTransition, starSeaTransitionSha256);
            foreach (var instruction in CheckWalkingTransition(report, output, draws, report.starSeaTransition,
                         starSeaTransition, starSeaTransitionRoute, new[] { sea, port }, TestSpeed,
                         "星海北岸沿旧道至魁星岛港", "star-sea-transition",
                         new Vector3(61f, 1.81f, -141.65f), new Vector3(74f, 1.24f, -165f),
                         new Vector3(40f, 44f, -114f), new Vector3(38f, 1.3f, -162f)))
                yield return instruction;
        }
        if (cityGateTransition)
            foreach (var instruction in CheckCityGateTransition(report, output, draws, port))
                yield return instruction;
        foreach (var instruction in CheckFlight(report, output, draws))
            yield return instruction;
        if (performanceOnly)
            yield break;
        foreach (var instruction in CheckManualFlight(report, market, output))
            yield return instruction;
        if (spiritPouch)
            foreach (var instruction in CheckSpiritPouch(report, output, market))
                yield return instruction;
        if (goldSwarm)
            foreach (var instruction in CheckGoldSwarm(report, output, Find("ice-fire-trial")))
                yield return instruction;
    }

    IEnumerable<YieldInstruction> CheckWalkingTransition(Report report, string output, ProfilerRecorder draws,
        TransitionAudit row, GameObject layer, Vector3[] route, Tile[] visits, float speed, string title, string prefix,
        Vector3 trailEye, Vector3 trailTarget, Vector3 overlookEye, Vector3 overlookTarget)
    {
        foreach (var instruction in CheckWalk(report, title, route, visits, draws, speed))
            yield return instruction;
        var walking = report.walks.Last();
        if (performanceOnly)
            yield break;
        foreach (var instruction in CheckTransitionView(layer, output, prefix + "-trail",
                     trailEye, trailTarget, pixels => row.changedPixels = pixels))
            yield return instruction;
        foreach (var instruction in CheckTransitionView(layer, output, prefix + "-overlook",
                     overlookEye, overlookTarget, pixels => row.overlookChangedPixels = pixels))
            yield return instruction;
        row.pass = row.renderers > 0 && row.colliders == 0 && row.changedPixels > 5000
            && row.overlookChangedPixels > 5000 && walking.pass && walking.forwardBlockedSteps == 0;
    }

    static TransitionAudit MeasureTransition(GameObject layer, string sha256) => new TransitionAudit
    {
        sha256 = sha256,
        renderers = layer.GetComponentsInChildren<MeshRenderer>().Length,
        colliders = layer.GetComponentsInChildren<Collider>(true).Length,
    };

    IEnumerable<YieldInstruction> CheckTransitionView(GameObject layer, string output, string name,
        Vector3 eye, Vector3 target, Action<int> onMeasured, float lensMm = 0f)
    {
        var oldFov = cameraView.fieldOfView;
        var wasActive = layer.activeSelf;
        Show(eye, target);
        if (lensMm > 0f)
            cameraView.fieldOfView = 2f * Mathf.Atan(18f / (lensMm * cameraView.aspect)) * Mathf.Rad2Deg;
        try
        {
            yield return new WaitForEndOfFrame();
            var withTransition = S4LandmarkTour.CaptureFrame(cameraView, output, name + "-with.png", Screen.width, Screen.height);
            layer.SetActive(false);
            var withoutTransition = S4LandmarkTour.CaptureFrame(cameraView, output, name + "-without.png", Screen.width, Screen.height);
            onMeasured(S4LandmarkTour.PixelDifference(withTransition, withoutTransition));
        }
        finally
        {
            cameraView.fieldOfView = oldFov;
            layer.SetActive(wasActive);
        }
    }

    IEnumerable<YieldInstruction> CheckDetailedLandmarks(Report report, string output, ProfilerRecorder draws,
        Tile yan, Tile huanglong, Tile luoyun, Tile xutian)
    {
        var unlit = fortress.lanterns.All(lantern => !lantern.enabled);
        var rejectedFar = !fortress.ToggleLanternsNearby() && !defense.ToggleNearby()
            && !cave.BeginDisplay() && !palace.BeginSequence();

        foreach (var instruction in CheckWalk(report, yan.title, LocalRoute(yan), new[] { yan }, draws, 7.6f))
            yield return instruction;
        var lit = fortress.ToggleLanternsNearby() && fortress.lanterns.Count(lantern => lantern.enabled) == 18
            && fortress.paper.All(renderer => renderer.sharedMaterial == fortress.nightPaper);
        yield return new WaitForEndOfFrame();
        SaveScreenshot(output, "yan-market-lanterns");
        report.lanternsPass = rejectedFar && unlit && lit && fortress.ToggleLanternsNearby()
            && fortress.lanterns.All(lantern => !lantern.enabled);

        var wardOpened = false;
        bool TryWard()
        {
            if (!defense.shield.enabled || !defense.ToggleNearby())
                return false;
            var opened = !defense.shield.enabled && defense.WardInSync;
            var closed = defense.ToggleNearby() && defense.shield.enabled && defense.WardInSync;
            wardOpened = opened && closed && defense.ToggleNearby() && !defense.shield.enabled && defense.WardInSync;
            return wardOpened;
        }

        foreach (var instruction in CheckWalk(report, huanglong.title, LocalRoute(huanglong), new[] { huanglong }, draws,
            6.3f, TryWard))
            yield return instruction;
        report.wardPass = rejectedFar && wardOpened && actor.transform.position.z < defense.shield.transform.position.z - .8f;
        defense.ResetWard();
        if (defense.huangling && !performanceOnly)
        {
            report.huanglingDing = new S4LandmarkHuangling.Audit();
            foreach (var wait in defense.CheckHuangling(report.huanglingDing, output))
                yield return wait;
        }

        if (defense.tianlan && !performanceOnly)
        {
            report.tianlanAvatar = new S4LandmarkTianlan.Audit();
            foreach (var wait in defense.tianlan.Measure(report.tianlanAvatar, defense, cameraView, actor, output))
                yield return wait;
        }

        foreach (var instruction in CheckWalk(report, luoyun.title, LocalRoute(luoyun), new[] { luoyun }, draws, 7.6f))
            yield return instruction;
        foreach (var instruction in CheckBreakthrough(report, output))
            yield return instruction;

        foreach (var instruction in CheckWalk(report, xutian.title, LocalRoute(xutian), new[] { xutian }, draws,
            7.6f, palace.BeginSequence, () => CheckCauldron(report, output)))
            yield return instruction;
        report.breakthroughPass &= rejectedFar;
        report.cauldronPass &= rejectedFar;
    }

    static Vector3[] LocalRoute(Tile tile) => new[] { tile.junction }.Concat(tile.detailedRoute).ToArray();

    IEnumerable<YieldInstruction> CheckTransport(Report report, string output, ProfilerRecorder draws)
    {
        var tile = tiles.Single(entry => entry.root == transport.gameObject);
        var join = tile.junction + Vector3.left * 8f;
        var dais = transport.DaisAnchor.position + Vector3.back * .4f;
        report.transportFarRejected = !transport.TryBegin();
        foreach (var instruction in CheckWalk(report, "从合体地图步行登上外海传送阵",
            new[] { join, tile.junction, tile.entrance, dais }, new[] { tile }, draws, 3.2f))
            yield return instruction;
        if (!report.walks.Last().geometryPass || !transport.CanActivate)
            yield break;

        var blocker = new GameObject("Blocked landing probe");
        blocker.layer = Mathf.RoundToInt(Mathf.Log(transport.solidLayers.value, 2));
        blocker.transform.position = transport.arrivalLanding.position + Vector3.up * .5f;
        var obstacle = blocker.AddComponent<BoxCollider>();
        obstacle.size = new Vector3(.83f, .68f, .90f);
        Physics.SyncTransforms();
        report.transportBlockedRejected = !transport.TryBegin() && !transport.InTransit;
        blocker.SetActive(false);
        Destroy(blocker);
        Physics.SyncTransforms();
        var rested = transport.daisEffects.SelectMany(effect => effect.GetComponentsInChildren<Transform>()
            .Where(part => part.name.EndsWith("RingPivot", StringComparison.Ordinal)))
            .ToDictionary(ring => ring, ring => ring.localRotation);
        if (!transport.TryBegin())
            yield break;
        var captured = false;
        while (transport.InTransit)
        {
            transport.AdvanceTransit(Mathf.Clamp(Time.unscaledDeltaTime, .001f, .05f));
            report.transportLitLods = Mathf.Max(report.transportLitLods,
                transport.daisEffects.Count(effect => effect.IsActive));
            if (!captured && transport.lightColumn.enabled && transport.TransitElapsed > .55f)
            {
                yield return new WaitForEndOfFrame();
                SaveScreenshot(output, "outer-sea-transport-energized");
                captured = true;
            }
            Follow(look);
            yield return null;
        }
        report.transportCount = transport.TransferCount;
        report.transportEffectsReset = !transport.lightColumn.enabled && transport.daisEffects.All(effect => !effect.IsActive)
            && rested.Count == 9 && rested.All(pair => Quaternion.Angle(pair.Key.localRotation, pair.Value) < .05f);
        if (!transport.HasArrived || !Ground(actor.transform.position, out var ground)
            || !ground.collider.name.StartsWith("Solid_ArrivalCourt", StringComparison.Ordinal))
            yield break;
        var arrival = actor.transform.position;
        report.transportLandingDriftMeters = Flat(arrival - transport.arrivalLanding.position).magnitude;
        report.transportLandingGapMeters = arrival.y - ground.point.y;
        foreach (var instruction in CheckWalk(report, "传送后从同一角色落脚处走到石道出口",
            new[] { arrival, transport.arrivalExit.position }, Array.Empty<Tile>(), draws, 3.2f, placeAtStart: false))
            yield return instruction;
        yield return new WaitForEndOfFrame();
        SaveScreenshot(output, "outer-sea-transport-arrival-exit");
        report.transportPass = report.transportFarRejected && report.transportBlockedRejected && report.transportEffectsReset
            && report.transportCount == 1 && report.transportLitLods == 3 && captured
            && report.transportLandingDriftMeters < .03f && report.transportLandingGapMeters is >= 0f and < .07f
            && report.walks.Last().geometryPass && report.walks.Last().traveledMeters > 7f && !transport.TryBegin();
    }

    IEnumerable<YieldInstruction> CheckBreakthrough(Report report, string output)
    {
        if (!cave.BeginDisplay())
            yield break;
        var start = Time.unscaledTime;
        var sawSoul = false;
        while (cave.ShowDisplay() && Time.unscaledTime - start < 10f)
        {
            report.omenHeightMeters = Mathf.Max(report.omenHeightMeters, cave.effects.ActiveHeight);
            if (cave.soul.activeSelf && !sawSoul)
            {
                yield return new WaitForEndOfFrame();
                SaveScreenshot(output, "luoyun-soul");
                sawSoul = true;
            }
            if (!performanceOnly && report.nascentSoul == null && cave.CanCaptureNascentSoul && Time.unscaledTime - start >= 6.67f)
            {
                report.nascentSoul = new S4LandmarkLuoyun.NascentSoulAudit();
                foreach (var instruction in cave.CaptureNascentSoul(output, report.nascentSoul))
                    yield return instruction;
            }
            yield return null;
        }
        cave.ResetDisplay();
        cave.VerifyNascentSoulReset(report.nascentSoul);
        report.breakthroughPass = sawSoul && report.omenHeightMeters > 35f && !cave.soul.activeSelf;
    }

    IEnumerable<YieldInstruction> CheckCauldron(Report report, string output)
    {
        var start = Time.unscaledTime;
        while (palace.ShowSequence() && Time.unscaledTime - start < 9f)
        {
            var rise = palace.tripod.position.y - palace.dingRest.position.y;
            if (rise > 8f && report.tripodRiseMeters <= 8f)
            {
                yield return new WaitForEndOfFrame();
                SaveScreenshot(output, "xutian-cauldron");
            }
            report.tripodRiseMeters = Mathf.Max(report.tripodRiseMeters, rise);
            yield return null;
        }
        report.heldPalmGapMeters = Vector3.Distance(palace.tripod.position, palace.receivingPalm.position + Vector3.up * .08f);
        report.cauldronPass = report.tripodRiseMeters > 8f && report.heldPalmGapMeters < .04f
            && palace.tripod.gameObject.activeSelf && palace.receivingPalm.gameObject.activeSelf;
        palace.ResetSequence();
        report.cauldronPass &= !palace.tripod.gameObject.activeSelf && !palace.receivingPalm.gameObject.activeSelf;
    }

    Tile Find(string id) => tiles.Single(tile => tile.id == id);

    MapPoint CheckSeam(Tile tile)
    {
        var result = new MapPoint
        {
            id = tile.id, title = tile.title, kind = tile.kind, center = tile.center, junction = tile.junction,
            seam = tile.boundary, routeEntrance = tile.entrance, solidMeshes = tile.solids, renderers = tile.renderers,
            activeFromStart = tile.root.activeInHierarchy
        };
        var count = 0;
        var previous = 0f;
        for (var index = 0; index <= 16; index++)
        {
            var at = tile.boundary + (tile.roadFacesSouth ? Vector3.back : Vector3.forward) * (2f - index * .25f);
            if (!Ground(at, out var ground))
                continue;
            if (index == 0)
                result.roadGround = ground.collider.transform.IsChildOf(structuralRoot);
            if (index == 16)
                result.tileGround = ground.collider.transform.IsChildOf(tile.root.transform);
            if (count > 0)
                result.largestSeamGroundStep = Mathf.Max(result.largestSeamGroundStep,
                    Mathf.Abs(ground.point.y - previous));
            previous = ground.point.y;
            count++;
        }
        result.seamPass = count == 17 && result.roadGround && result.tileGround && result.largestSeamGroundStep <= .19f;
        return result;
    }

    IEnumerable<YieldInstruction> CheckWalk(Report report, string name, Vector3[] route, Tile[] visits, ProfilerRecorder draws,
        float speed = TestSpeed, Func<bool> moveInteraction = null,
        Func<IEnumerable<YieldInstruction>> afterInteraction = null, bool placeAtStart = true)
    {
        var row = new Walk { name = name, route = route };
        report.walks.Add(row);
        var routeIndex = report.walks.Count;
        if (placeAtStart)
            Place(route[0]);
        Follow(Flat(route[1] - route[0]).normalized);
        for (var frame = 0; frame < 24; frame++)
            yield return null;

        var reached = new HashSet<Tile>();
        var timings = new List<float>();
        var leg = 1;
        var started = Time.realtimeSinceStartupAsDouble;
        var previousTime = started;
        var previousFocus = Application.isFocused;
        var elapsed = 0f;
        var drawPeak = 0L;
        const float step = .02f;
        var realClock = hanLiDisplay && hanLiDisplay.HasMotion;
        while (leg < route.Length && Time.realtimeSinceStartupAsDouble - started < 33)
        {
            yield return null;
            var previousFrame = previousTime;
            RecordFrame(timings, draws, ref previousTime, ref drawPeak);
            var frameSeconds = realClock ? (float)(previousTime - previousFrame) : Time.unscaledDeltaTime;
            var currentFocus = Application.isFocused;
            var focusedThroughout = previousFocus && currentFocus;
            previousFocus = currentFocus;
            routeFrameTiming?.Read(routeIndex, leg, previousTime, timings[timings.Count - 1], focusedThroughout);
            if (!focusedThroughout)
                row.unfocusedFrames++;
            if (frameSeconds > .05f)
            {
                if (focusedThroughout) row.slowFramesWhileFocused++;
                else row.slowFramesWhileUnfocused++;
            }
            // 新版按本帧墙钟间隔积累前进量，短时阻塞的余量留给下一帧消化。
            elapsed += realClock ? Mathf.Max(0f, frameSeconds) : Mathf.Clamp(frameSeconds, .0001f, .05f);
            row.maxFrameSeconds = Mathf.Max(row.maxFrameSeconds, frameSeconds);
            row.frameTimeAbove50Milliseconds += Mathf.Max(0f, frameSeconds - .05f);
            var frameBudget = realClock ? 12 : int.MaxValue;
            while (elapsed >= step && leg < route.Length && frameBudget-- > 0)
            {
                elapsed -= step;
                var at = actor.transform.position;
                var direction = Flat(route[leg] - at);
                if (direction.magnitude <= WaypointTolerance)
                {
                    leg++;
                    continue;
                }

                look = direction.normalized;
                var flags = MoveActor(look * Mathf.Min(speed * step, direction.magnitude) + Vector3.down * .19f, step);
                var next = actor.transform.position;
                row.lastStepMeters = Flat(next - at).magnitude;
                row.lastCollisionFlags = (int)flags;
                row.lastWaypointGap = Flat(route[leg] - next).magnitude;
                row.motionSteps++;
                if ((flags & CollisionFlags.Sides) != 0 && row.lastStepMeters < .01f)
                    row.forwardBlockedSteps++;
                row.traveledMeters += row.lastStepMeters;
                if (Ground(next, out var ground))
                {
                    row.supportedSteps++;
                    row.largestGroundGap = Mathf.Max(row.largestGroundGap, next.y - ground.point.y);
                    foreach (var tile in visits)
                        if (!reached.Contains(tile) && Flat(tile.entrance - next).sqrMagnitude < 1f
                            && ground.collider.transform.IsChildOf(tile.root.transform))
                            reached.Add(tile);
                }
                else
                    row.unsupportedSteps++;
            }
            if (moveInteraction != null && moveInteraction())
            {
                moveInteraction = null;
                if (afterInteraction != null)
                {
                    if (hanLiDisplay)
                        hanLiDisplay.ResetMotion();
                    var pauseStarted = Time.realtimeSinceStartupAsDouble;
                    foreach (var instruction in afterInteraction())
                        yield return instruction;
                    previousTime = Time.realtimeSinceStartupAsDouble;
                    previousFocus = Application.isFocused;
                    started += previousTime - pauseStarted;
                }
            }
            Follow(look);
            if (Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius * .97f,
                    followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
                row.cameraOverlaps++;
            report.continuousActivation &= tiles.All(tile => tile.root.activeInHierarchy);
        }
        row.enteredTiles = visits.Where(reached.Contains).Select(tile => tile.id).ToArray();
        row.waypointsReached = leg;
        row.stoppedAt = actor.transform.position;
        row.completed = leg == route.Length;
        row.timing = Summary(timings, drawPeak);
        row.wallSeconds = (float)(Time.realtimeSinceStartupAsDouble - started);
        row.simulatedSeconds = row.motionSteps * step;
        row.routeClockBacklog = elapsed;
        row.geometryPass = row.completed && row.enteredTiles.Length == visits.Length && row.unsupportedSteps == 0
            && row.cameraOverlaps == 0 && row.largestGroundGap <= .38f;
        row.pass = row.geometryPass && (evidenceOnly || row.timing.averageFps >= 60f);
        if (hanLiDisplay)
            hanLiDisplay.ResetMotion();
    }

    void CheckWall(Report report, Tile market)
    {
        var start = market.junction + Vector3.forward * .4f;
        Place(start);
        var blocked = false;
        for (var index = 0; index < 50; index++)
            blocked |= (actor.Move(new Vector3(0, -.05f, .2f)) & CollisionFlags.Sides) != 0;
        report.actorWallStopDistance = testWall.bounds.min.z - actor.transform.position.z;
        report.actorWallPass = blocked && report.actorWallStopDistance > .14f && report.actorWallStopDistance <= .42f;

        var pivot = start + Vector3.up * 1.35f;
        var desired = pivot + Vector3.forward * 10f;
        var before = followCamera.ObstructionCorrections;
        var safe = followCamera.Resolve(pivot, desired);
        report.cameraCorrections = followCamera.ObstructionCorrections - before;
        report.cameraRequestedDistance = Vector3.Distance(pivot, desired);
        report.cameraResolvedDistance = Vector3.Distance(pivot, safe);
        report.cameraAvoidancePass = Physics.SphereCast(pivot, S4LandmarkCamera.Radius, Vector3.forward, out var hit,
            report.cameraRequestedDistance, followCamera.blockingLayers, QueryTriggerInteraction.Ignore)
            && hit.collider == testWall && report.cameraCorrections == 1
            && report.cameraResolvedDistance < report.cameraRequestedDistance
            && !Physics.CheckSphere(safe, S4LandmarkCamera.Radius, followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
    }

    IEnumerable<YieldInstruction> CheckView(Report report, string output, string name, Vector3 eye, Vector3 target,
        string[] requiredTiles, ProfilerRecorder draws)
    {
        Show(eye, target);
        var row = new View
        {
            name = name, eye = eye, target = target, screenshot = name + ".png", coverageMask = name + "-coverage.png"
        };
        report.views.Add(row);
        for (var frame = 0; frame < 30; frame++)
            yield return null;
        var timings = new List<float>();
        var previous = Time.realtimeSinceStartupAsDouble;
        var drawPeak = 0L;
        var end = previous + 1.45;
        while (Time.realtimeSinceStartupAsDouble < end)
        {
            yield return null;
            RecordFrame(timings, draws, ref previous, ref drawPeak);
            report.continuousActivation &= tiles.All(tile => tile.root.activeInHierarchy);
        }
        row.timing = Summary(timings, drawPeak);
        yield return new WaitForEndOfFrame();
        SaveScreenshot(output, name);
        var visible = S4LandmarkCoverage.Read(cameraView, coverageShader, tiles.Select(tile => tile.root).ToArray(),
            structuralRoot, actor.transform, Path.Combine(output, row.coverageMask));
        row.visibleOpaqueRenderers = visible.renderers;
        row.visibleTileIds = visible.tiles.Select(index => tiles[index].id).ToArray();
        row.visibleOpaqueTiles = row.visibleTileIds.Length;
        row.pass = requiredTiles.All(row.visibleTileIds.Contains) && row.visibleOpaqueRenderers >= row.visibleOpaqueTiles
            && (evidenceOnly || (row.timing.frames >= 60 && row.timing.averageFps >= 60f)) && row.timing.peakDrawCalls > 0;
    }

    void SaveScreenshot(string output, string name)
    {
        if (performanceOnly) return;
        var screenshot = ScreenCapture.CaptureScreenshotAsTexture();
        try
        {
            File.WriteAllBytes(Path.Combine(output, name + ".png"), screenshot.EncodeToPNG());
        }
        finally
        {
            Destroy(screenshot);
        }
    }

    static void RecordFrame(List<float> timings, ProfilerRecorder draws, ref double previous, ref long drawPeak)
    {
        var now = Time.realtimeSinceStartupAsDouble;
        timings.Add((float)(now - previous) * 1000f);
        previous = now;
        if (draws.Valid)
            drawPeak = Math.Max(drawPeak, draws.LastValue);
    }

    static Timing Summary(List<float> timings, long drawPeak)
    {
        timings.Sort();
        if (timings.Count == 0)
            return new Timing();
        return new Timing
        {
            frames = timings.Count,
            averageFps = 1000f / timings.Average(),
            p95Milliseconds = timings[Mathf.CeilToInt(timings.Count * .95f) - 1],
            p99Milliseconds = timings[Mathf.CeilToInt(timings.Count * .99f) - 1],
            peakDrawCalls = drawPeak
        };
    }

    bool Ground(Vector3 at, out RaycastHit hit) =>
        Physics.Raycast(at + Vector3.up * .82f, Vector3.down, out hit, 1.4f, followCamera.blockingLayers,
            QueryTriggerInteraction.Ignore);

    void Place(Vector3 position)
    {
        if (Ground(position, out var ground))
            position.y = ground.point.y + .06f;
        actor.enabled = false;
        actor.transform.position = position;
        actor.enabled = true;
        if (hanLiDisplay)
            hanLiDisplay.ResetMotion();
        Physics.SyncTransforms();
    }

    CollisionFlags MoveActor(Vector3 displacement, float dt)
    {
        var start = actor.transform.position;
        var flags = actor.Move(displacement);
        if (hanLiDisplay && dt > 0)
            hanLiDisplay.AdvanceMotion(Flat(actor.transform.position - start).magnitude / dt, dt);
        return flags;
    }

    void EaseHanLiIdle()
    {
        if (hanLiDisplay)
            hanLiDisplay.AdvanceMotion(0f, Mathf.Min(Time.unscaledDeltaTime, .05f));
    }

    void Follow(Vector3 direction)
    {
        if (hanLiDisplay)
            hanLiDisplay.Face(direction);
        var pivot = actor.transform.position + Vector3.up * 1.4f;
        followCamera.Follow(pivot, pivot - 4.65f * direction + Vector3.up * 1.55f);
    }

    void Show(Vector3 eye, Vector3 target) =>
        cameraView.transform.SetPositionAndRotation(eye, Quaternion.LookRotation(target - eye, Vector3.up));

    static Vector3 Flat(Vector3 vector) => new Vector3(vector.x, 0, vector.z);
}

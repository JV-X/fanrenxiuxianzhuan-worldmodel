using System;
using System.Collections.Generic;
using System.Linq;
using Unity.Profiling;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable] sealed class ManualFlightAudit
    {
        public float rise, horizontalTravel, landingGap;
        public SwordRiderAudit sword;
        public bool refusedMidAir, groundedAfterSwitch, cameraClear, pass;
    }

    [Serializable] sealed class SwordRiderAudit
    {
        public string swordSha256, stanceSha256;
        public int supportSamples, completeContacts, bladeVisiblePixels;
        public float minimumShoeGap, maximumShoeGap, maxFollowError, maxHeadingError, settleMilliseconds;
        public bool stance, idleRestored, pass;
    }

    public Transform flightSword;
    public AnimationClip swordStance;
    public string flightSwordSha256, swordStanceSha256;
    bool manualFlying;
    Color manualSky;
    (bool Enabled, FogMode Mode, Color Color, float Density) manualFog;
    S0SwordFlight swordRider;
    Vector3 groundedRigPosition;
    Quaternion groundedRigRotation;

    void BeginManualFlight()
    {
        manualFlying = true;
        manualSky = cameraView.backgroundColor;
        manualFog = (RenderSettings.fog, RenderSettings.fogMode, RenderSettings.fogColor, RenderSettings.fogDensity);
        if (flightSword)
        {
            hanLiDisplay.SetOnSword(true);
            var rig = hanLiDisplay.motionRig;
            groundedRigPosition = rig.localPosition;
            groundedRigRotation = rig.localRotation;
            flightSword.gameObject.SetActive(true);
            swordRider = S0SwordFlight.Create(rig, flightSword, hanLiDisplay.motionAnimator, swordStance);
            if (swordRider == null)
            {
                flightSword.gameObject.SetActive(false);
                hanLiDisplay.SetOnSword(false);
            }
            else
            {
                foreach (var blade in flightSword.GetComponentsInChildren<MeshCollider>())
                    Physics.IgnoreCollision(actor, blade);
                PoseSwordRider();
            }
        }
    }

    void RestoreManualSky()
    {
        cameraView.backgroundColor = manualSky;
        (RenderSettings.fog, RenderSettings.fogMode, RenderSettings.fogColor, RenderSettings.fogDensity) = manualFog;
    }

    void EndManualFlight()
    {
        if (!manualFlying)
            return;
        manualFlying = false;
        RestoreManualSky();
        if (swordRider != null)
        {
            swordRider.Dispose();
            swordRider = null;
            hanLiDisplay.motionRig.SetLocalPositionAndRotation(groundedRigPosition, groundedRigRotation);
            flightSword.gameObject.SetActive(false);
            hanLiDisplay.SetOnSword(false);
        }
    }

    bool TryLandManualFlight()
    {
        if (!Physics.Raycast(actor.transform.position + Vector3.up * .08f, Vector3.down, out var floor, .52f,
                followCamera.blockingLayers, QueryTriggerInteraction.Ignore) || floor.normal.y < .7f)
            return false;
        var distance = actor.transform.position.y - floor.point.y + .08f;
        if ((actor.Move(Vector3.down * distance) & CollisionFlags.Below) == 0)
            return false;
        EndManualFlight();
        Follow(look);
        return true;
    }

    void MoveManualFlight(Vector3 direction, int lift, float delta)
    {
        if (direction.sqrMagnitude > .01f)
            look = direction;
        var rise = Mathf.Min(actor.transform.position.y + lift * 27f * delta, 205f) - actor.transform.position.y;
        actor.Move(direction * (16f * delta) + Vector3.up * rise);
        if (swordRider != null)
            PoseSwordRider();
        else
        {
            if (hanLiDisplay)
                hanLiDisplay.Face(look);
            EaseHanLiIdle();
        }
        FollowFlight(look, manualSky);
    }

    Vector3 SwordCenter => actor.transform.position + Vector3.up * .08f;
    float SwordYaw => Vector3.SignedAngle(swordRider.BladeAxis, look, Vector3.up);

    void PoseSwordRider() => swordRider.SetPositionAndHeading(SwordCenter, SwordYaw);

    void CheckSwordContact(SwordRiderAudit row)
    {
        Physics.SyncTransforms();
        var contact = swordRider.Probe(SwordYaw);
        row.supportSamples++;
        if (contact.leftSupport && contact.rightSupport && contact.heelAndForefootSupported == 4)
            row.completeContacts++;
        row.minimumShoeGap = Mathf.Min(row.minimumShoeGap, contact.leftClearance, contact.rightClearance, contact.minHeelAndForefootClearance);
        row.maximumShoeGap = Mathf.Max(row.maximumShoeGap, contact.leftClearance, contact.rightClearance, contact.maxHeelAndForefootClearance);
        var body = hanLiDisplay.motionAnimator.GetBoneTransform(HumanBodyBones.Hips);
        var blade = flightSword.GetComponentsInChildren<MeshRenderer>().Select(renderer => renderer.bounds)
            .Aggregate((bounds, next) => { bounds.Encapsulate(next); return bounds; });
        row.maxFollowError = Mathf.Max(row.maxFollowError, Vector3.Distance(SwordCenter, blade.center));
        var direction = blade.size.z > blade.size.x ? Vector3.forward : Vector3.right;
        row.maxHeadingError = Mathf.Max(row.maxHeadingError, Mathf.Min(Vector3.Angle(direction, look), Vector3.Angle(-direction, look)));
        if (!body || Vector3.Distance(body.position, SwordCenter) > 1.4f)
            row.completeContacts--;
    }

    IEnumerable<YieldInstruction> CheckManualFlight(Report report, Tile market, string output)
    {
        var row = new ManualFlightAudit();
        report.manualFlight = row;
        Place(market.junction + Vector3.left * 6f);
        var start = actor.transform.position;
        look = Vector3.back;
        Follow(look);
        var beforeTakeoff = Time.realtimeSinceStartupAsDouble;
        BeginManualFlight();
        try
        {
            for (var step = 0; step < 18; step++)
                MoveManualFlight(Vector3.zero, 1, .016f);
            row.rise = actor.transform.position.y - start.y;
            row.refusedMidAir = !TryLandManualFlight() && manualFlying;
            if (swordRider != null)
            {
                row.sword = new SwordRiderAudit
                {
                    swordSha256 = flightSwordSha256, stanceSha256 = swordStanceSha256,
                    stance = swordRider.StandPoseSupplied, settleMilliseconds = (float)((Time.realtimeSinceStartupAsDouble - beforeTakeoff) * 1000),
                };
                CheckSwordContact(row.sword);
            }
            for (var step = 0; step < 20; step++)
                MoveManualFlight(Vector3.left, 0, .016f);
            row.horizontalTravel = Flat(actor.transform.position - start).magnitude;
            if (swordRider != null)
            {
                CheckSwordContact(row.sword);
                var aim = SwordCenter + Vector3.up * .85f;
                Show(aim + new Vector3(2.8f, 1.15f, -3.2f), aim);
                yield return new WaitForEndOfFrame();
                var present = S4LandmarkTour.CaptureFrame(cameraView, output, "han-li-manual-sword-flight.png", report.width, report.height);
                flightSword.gameObject.SetActive(false);
                try
                {
                    var hidden = S4LandmarkTour.CaptureFrame(cameraView, output, "han-li-manual-sword-hidden.png", report.width, report.height);
                    row.sword.bladeVisiblePixels = S4LandmarkTour.PixelDifference(present, hidden);
                }
                finally { flightSword.gameObject.SetActive(true); }
            }
            for (var step = 0; step < 25; step++)
                MoveManualFlight(Vector3.zero, -1, .016f);
            row.groundedAfterSwitch = TryLandManualFlight() && !manualFlying && actor.isGrounded;
            row.landingGap = Ground(actor.transform.position, out var floor) ? actor.transform.position.y - floor.point.y : 99f;
            row.cameraClear = !Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius - .03f,
                followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
            if (row.sword != null)
            {
                row.sword.idleRestored = !flightSword.gameObject.activeSelf && !hanLiDisplay.OnSword
                    && hanLiDisplay.CurrentMotion == "idle";
                row.sword.pass = row.sword.stance && row.sword.supportSamples == 2 && row.sword.completeContacts == 2
                    && row.sword.minimumShoeGap >= -.015f && row.sword.maximumShoeGap <= .04f && row.sword.maxFollowError < .02f
                    && row.sword.maxHeadingError < 1f && row.sword.bladeVisiblePixels > 100 && row.sword.idleRestored;
            }
            row.pass = row.rise > 7f && row.horizontalTravel > 4.9f && row.refusedMidAir
                && row.groundedAfterSwitch && Mathf.Abs(row.landingGap) < .09f && row.cameraClear
                && (!flightSword || row.sword is { pass: true });
        }
        finally { EndManualFlight(); }
    }

    [Serializable] sealed class FlightAudit
    {
        public Vector3[] cityWaypoints;
        public int completedCityWaypoints, actorOverlaps, cameraOverlaps, blockedSteps, shaderErrorPixels;
        public float cityMeters, cityHeightRange, cloudBottom, cloudTop, maxHeight;
        public int belowToInsideChangedPixels, insideToAboveChangedPixels, cloudDeckVisiblePixels;
        public Timing cityTiming, cloudTiming;
        public float cloudSeconds, longestCityFrameSeconds, longestCloudFrameSeconds;
        public int cityUnfocusedFrames, cloudUnfocusedFrames;
        public string cityScreenshot;
        public string[] cloudScreenshots;
        public bool pass;
    }

    IEnumerable<YieldInstruction> CheckFlight(Report report, string output, ProfilerRecorder draws)
    {
        var route = Find("celestial-sacred-mountain").flightRoute;
        var result = new FlightAudit
        {
            cityWaypoints = route,
            cityHeightRange = route.Max(point => point.y) - route.Min(point => point.y),
            cloudBottom = S4LandmarkTour.CloudBottom,
            cloudTop = S4LandmarkTour.CloudTop
        };
        report.flight = result;
        var originalPosition = actor.transform.position;
        var sky = cameraView.backgroundColor;
        var originalFog = (RenderSettings.fog, RenderSettings.fogMode, RenderSettings.fogColor, RenderSettings.fogDensity);
        var cityTimes = new List<float>();
        var cloudTimes = new List<float>();
        var thumbnails = new List<Color32[]>();
        var cloudShots = new List<string>();
        var cloudPhases = 0;
        long cityDraws = 0, cloudDraws = 0;
        try
        {
            Place(route[0]);
            FollowFlight(route[1] - route[0], sky);
            yield return null;
            result.completedCityWaypoints = 1;
            var previous = Time.realtimeSinceStartupAsDouble;
            var previousFocus = Application.isFocused;
            var deadline = previous + 30;
            while (result.completedCityWaypoints < route.Length && Time.realtimeSinceStartupAsDouble < deadline)
            {
                yield return null;
                RecordFrame(cityTimes, draws, ref previous, ref cityDraws);
                if (!SampleFlightTiming("city-flight", result.completedCityWaypoints))
                    result.cityUnfocusedFrames++;
                result.longestCityFrameSeconds = Mathf.Max(result.longestCityFrameSeconds, cityTimes[^1] / 1000f);
                var from = actor.transform.position;
                var target = route[result.completedCityWaypoints];
                var delta = Mathf.Min(cityTimes[^1] / 1000f, .05f);
                AdvanceFlight(Vector3.MoveTowards(from, target, 16f * delta), target - from, sky, report, result);
                result.cityMeters += Vector3.Distance(from, actor.transform.position);
                if ((target - actor.transform.position).sqrMagnitude < .0004f)
                    result.completedCityWaypoints++;
            }
            result.cityTiming = Summary(cityTimes, cityDraws);
            if (!performanceOnly)
            {
                result.cityScreenshot = "combined-sacred-mountain-flight.png";
                result.shaderErrorPixels += S4LandmarkTour.CountShaderErrors(S4LandmarkTour.CaptureFrame(
                    cameraView, output, result.cityScreenshot, report.width, report.height));
            }
            if (result.completedCityWaypoints != route.Length)
                yield break;

            var start = actor.transform.position;
            var climb = new Vector3(-15f, 150f - start.y, 0f);
            var elapsed = 0f;
            var backlog = 0f;
            const float climbStep = .02f;
            previous = Time.realtimeSinceStartupAsDouble;
            previousFocus = Application.isFocused;
            deadline = previous + 25;
            while (elapsed < 5f && Time.realtimeSinceStartupAsDouble < deadline)
            {
                yield return null;
                RecordFrame(cloudTimes, draws, ref previous, ref cloudDraws);
                if (!SampleFlightTiming("cloud-flight", cloudPhases))
                    result.cloudUnfocusedFrames++;
                var frameSeconds = cloudTimes[^1] / 1000f;
                result.longestCloudFrameSeconds = Mathf.Max(result.longestCloudFrameSeconds, frameSeconds);
                backlog += frameSeconds;
                // 慢帧余量留给下一帧分步补齐。每步仍使用角色碰撞体。
                for (var budget = 12; budget > 0 && backlog >= climbStep && elapsed < 5f; budget--)
                {
                    backlog -= climbStep;
                    elapsed = Mathf.Min(5f, elapsed + climbStep);
                    AdvanceFlight(start + climb * (elapsed / 5f), Vector3.left, sky, report, result);
                }
                var height = actor.transform.position.y;
                result.maxHeight = Mathf.Max(result.maxHeight, height);
                var phase = height < 22f ? 0 : height >= 58f && height <= 73f ? 1 : height > 133f ? 2 : -1;
                if (phase != cloudPhases)
                    continue;
                cloudPhases++;
                if (performanceOnly)
                    continue;
                var filename = new[] { "combined-flight-below.png", "combined-flight-inside.png", "combined-flight-above.png" }[phase];
                cloudShots.Add(filename);
                result.shaderErrorPixels += S4LandmarkTour.CountShaderErrors(S4LandmarkTour.CaptureFrame(
                    cameraView, output, filename, report.width, report.height));
                thumbnails.Add(S4LandmarkTour.CaptureFrame(cameraView, null, null, 136, 78));
                deadline += Time.realtimeSinceStartupAsDouble - previous;
                previous = Time.realtimeSinceStartupAsDouble;
                previousFocus = Application.isFocused;
            }
            result.cloudSeconds = elapsed;

            bool SampleFlightTiming(string section, int waypoint)
            {
                var focus = Application.isFocused;
                var focusedThroughout = focus && previousFocus;
                previousFocus = focus;
                var timings = section == "city-flight" ? cityTimes : cloudTimes;
                routeFrameTiming?.Read(0, waypoint, previous, timings[^1], focusedThroughout, section);
                return focusedThroughout;
            }

            if (!performanceOnly)
            {
                if (thumbnails.Count == 3)
                {
                    result.belowToInsideChangedPixels = S4LandmarkTour.PixelDifference(thumbnails[0], thumbnails[1]);
                    result.insideToAboveChangedPixels = S4LandmarkTour.PixelDifference(thumbnails[1], thumbnails[2]);
                }
                var withCloud = S4LandmarkTour.CaptureFrame(cameraView, null, null, 136, 78);
                cloudDeck.SetActive(false);
                result.cloudDeckVisiblePixels = S4LandmarkTour.PixelDifference(withCloud,
                    S4LandmarkTour.CaptureFrame(cameraView, null, null, 136, 78));
            }
        }
        finally
        {
            cloudDeck.SetActive(true);
            cameraView.backgroundColor = sky;
            (RenderSettings.fog, RenderSettings.fogMode, RenderSettings.fogColor, RenderSettings.fogDensity) = originalFog;
            Place(originalPosition);
        }

        result.cloudTiming = Summary(cloudTimes, cloudDraws);
        result.cloudScreenshots = cloudShots.ToArray();
        result.pass = result.completedCityWaypoints == route.Length && result.cityMeters >= 20f && result.cityHeightRange >= 10f
            && (evidenceOnly || (result.cityTiming.averageFps >= 60f && result.cloudTiming.averageFps >= 60f))
            && result.cityTiming.peakDrawCalls > 0 && result.cloudTiming.peakDrawCalls > 0
            && result.actorOverlaps == 0 && result.cameraOverlaps == 0 && result.blockedSteps == 0
            && result.maxHeight >= 145f && cloudPhases == 3
            && (performanceOnly || (cloudShots.Count == 3 && result.shaderErrorPixels < 15
                && result.belowToInsideChangedPixels >= 1200 && result.insideToAboveChangedPixels >= 1200
                && result.cloudDeckVisiblePixels >= 1600));
    }

    void AdvanceFlight(Vector3 target, Vector3 heading, Color sky, Report report, FlightAudit result)
    {
        if (actor.Move(target - actor.transform.position) != CollisionFlags.None)
            result.blockedSteps++;
        FollowFlight(heading, sky);
        var radius = actor.radius - actor.skinWidth;
        var center = actor.transform.TransformPoint(actor.center);
        var halfSpan = Vector3.up * (actor.height * .5f - actor.radius);
        if (Physics.CheckCapsule(center - halfSpan, center + halfSpan, radius, followCamera.blockingLayers,
            QueryTriggerInteraction.Ignore))
            result.actorOverlaps++;
        if (Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius - .03f,
            followCamera.blockingLayers, QueryTriggerInteraction.Ignore))
            result.cameraOverlaps++;
        report.continuousActivation &= tiles.All(tile => tile.root.activeInHierarchy);
    }

    void FollowFlight(Vector3 heading, Color sky)
    {
        var direction = Flat(heading).normalized;
        var origin = actor.transform.position;
        var aboveCloud = origin.y > S4LandmarkTour.CloudTop;
        var target = origin + direction * (aboveCloud ? 38f : 15f) - Vector3.up * (aboveCloud ? 19f : 0f);
        var pivot = origin + Vector3.up * 1.4f;
        var eye = followCamera.Resolve(pivot, origin - direction * 12f + Vector3.up * 6f + Vector3.right * 3f);
        Show(eye, target);
        S4LandmarkTour.ApplyFlightAtmosphere(cameraView, sky, origin.y);
    }
}

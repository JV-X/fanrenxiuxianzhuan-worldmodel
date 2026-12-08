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
        public bool refusedMidAir, groundedAfterSwitch, cameraClear, pass;
    }

    bool manualFlying;
    Color manualSky;
    (bool Enabled, FogMode Mode, Color Color, float Density) manualFog;

    void BeginManualFlight()
    {
        manualFlying = true;
        manualSky = cameraView.backgroundColor;
        manualFog = (RenderSettings.fog, RenderSettings.fogMode, RenderSettings.fogColor, RenderSettings.fogDensity);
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
        if (hanLiDisplay)
            hanLiDisplay.Face(look);
        EaseHanLiIdle();
        FollowFlight(look, manualSky);
    }

    void CheckManualFlight(Report report, Tile market)
    {
        var row = new ManualFlightAudit();
        report.manualFlight = row;
        Place(market.junction + Vector3.left * 6f);
        var start = actor.transform.position;
        Follow(Vector3.left);
        BeginManualFlight();
        try
        {
            for (var step = 0; step < 18; step++)
                MoveManualFlight(Vector3.zero, 1, .016f);
            row.rise = actor.transform.position.y - start.y;
            row.refusedMidAir = !TryLandManualFlight() && manualFlying;
            for (var step = 0; step < 20; step++)
                MoveManualFlight(Vector3.left, 0, .016f);
            row.horizontalTravel = Flat(actor.transform.position - start).magnitude;
            for (var step = 0; step < 25; step++)
                MoveManualFlight(Vector3.zero, -1, .016f);
            row.groundedAfterSwitch = TryLandManualFlight() && !manualFlying && actor.isGrounded;
            row.landingGap = Ground(actor.transform.position, out var floor) ? actor.transform.position.y - floor.point.y : 99f;
            row.cameraClear = !Physics.CheckSphere(cameraView.transform.position, S4LandmarkCamera.Radius - .03f,
                followCamera.blockingLayers, QueryTriggerInteraction.Ignore);
            row.pass = row.rise > 7f && row.horizontalTravel > 4.9f && row.refusedMidAir
                && row.groundedAfterSwitch && Mathf.Abs(row.landingGap) < .09f && row.cameraClear;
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
        public float cloudSeconds, longestCloudFrameSeconds;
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
        long cityDraws = 0, cloudDraws = 0;
        try
        {
            Place(route[0]);
            FollowFlight(route[1] - route[0], sky);
            yield return null;
            result.completedCityWaypoints = 1;
            var previous = Time.realtimeSinceStartupAsDouble;
            var deadline = previous + 30;
            while (result.completedCityWaypoints < route.Length && Time.realtimeSinceStartupAsDouble < deadline)
            {
                yield return null;
                RecordFrame(cityTimes, draws, ref previous, ref cityDraws);
                var from = actor.transform.position;
                var target = route[result.completedCityWaypoints];
                var delta = Mathf.Min(cityTimes[^1] / 1000f, .05f);
                AdvanceFlight(Vector3.MoveTowards(from, target, 16f * delta), target - from, sky, report, result);
                result.cityMeters += Vector3.Distance(from, actor.transform.position);
                if ((target - actor.transform.position).sqrMagnitude < .0004f)
                    result.completedCityWaypoints++;
            }
            result.cityTiming = Summary(cityTimes, cityDraws);
            result.cityScreenshot = "combined-sacred-mountain-flight.png";
            result.shaderErrorPixels += S4LandmarkTour.CountShaderErrors(S4LandmarkTour.CaptureFrame(
                cameraView, output, result.cityScreenshot, report.width, report.height));
            if (result.completedCityWaypoints != route.Length)
                yield break;

            var start = actor.transform.position;
            var climb = new Vector3(-15f, 150f - start.y, 0f);
            var elapsed = 0f;
            var backlog = 0f;
            const float climbStep = .02f;
            previous = Time.realtimeSinceStartupAsDouble;
            deadline = previous + 25;
            while (elapsed < 5f && Time.realtimeSinceStartupAsDouble < deadline)
            {
                yield return null;
                RecordFrame(cloudTimes, draws, ref previous, ref cloudDraws);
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
                if (phase != cloudShots.Count)
                    continue;
                var filename = new[] { "combined-flight-below.png", "combined-flight-inside.png", "combined-flight-above.png" }[phase];
                cloudShots.Add(filename);
                result.shaderErrorPixels += S4LandmarkTour.CountShaderErrors(S4LandmarkTour.CaptureFrame(
                    cameraView, output, filename, report.width, report.height));
                thumbnails.Add(S4LandmarkTour.CaptureFrame(cameraView, null, null, 136, 78));
                deadline += Time.realtimeSinceStartupAsDouble - previous;
                previous = Time.realtimeSinceStartupAsDouble;
            }
            result.cloudSeconds = elapsed;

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
            && result.cityTiming.averageFps >= 60f && result.cloudTiming.averageFps >= 60f
            && result.cityTiming.peakDrawCalls > 0 && result.cloudTiming.peakDrawCalls > 0
            && result.actorOverlaps == 0 && result.cameraOverlaps == 0 && result.blockedSteps == 0
            && result.maxHeight >= 145f && cloudShots.Count == 3 && result.shaderErrorPixels < 15
            && result.belowToInsideChangedPixels >= 1200 && result.insideToAboveChangedPixels >= 1200
            && result.cloudDeckVisiblePixels >= 1600;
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

using System;
using System.Collections.Generic;
using System.Linq;
using Unity.Profiling;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable]
    public sealed class CityGateView
    {
        public string name;
        public Vector3 eye, target;
        public float lensMm;
    }

    [Serializable]
    sealed class CityGateViewAudit
    {
        public string name;
        public int changedPixels;
    }

    [Serializable]
    sealed class CityGateAudit
    {
        public string sha256, scope;
        public int renderers, colliders;
        public bool watergateReached, sacredFootReached, pass;
        public CityGateViewAudit[] views;
    }

    public GameObject cityGateTransition;
    public string cityGateTransitionSha256, cityGateScope;
    public Vector3[] cityGateRoute, cityGateSacredRoute;
    public CityGateView[] cityGateViews;

    IEnumerable<YieldInstruction> CheckCityGateTransition(Report report, string output, ProfilerRecorder draws, Tile port)
    {
        var watergate = Find("celestial-city-watergate");
        var mountain = Find("celestial-sacred-mountain");
        // 此处的验收终点是木栈外段，进入山城后的巡游入口继续沿用原航点。
        var foot = new Tile { id = mountain.id, root = mountain.root, entrance = cityGateSacredRoute.Last() };
        var measured = MeasureTransition(cityGateTransition, cityGateTransitionSha256);
        var row = new CityGateAudit
        {
            sha256 = measured.sha256,
            scope = cityGateScope,
            renderers = measured.renderers,
            colliders = measured.colliders,
        };
        report.cityGateTransition = row;

        foreach (var instruction in CheckWalk(report, "魁星岛港沿旧海岸路至天星城水门", cityGateRoute,
                     new[] { port, watergate }, draws))
            yield return instruction;
        var first = report.walks.Last();
        row.watergateReached = CheckCityGateArrival(first, cityGateRoute.Last(), watergate);

        foreach (var instruction in CheckWalk(report, "天星城水门沿旧海岸路至圣山脚木栈入口", cityGateSacredRoute,
                     new[] { watergate, foot }, draws, placeAtStart: !row.watergateReached))
            yield return instruction;
        var second = report.walks.Last();
        row.sacredFootReached = CheckCityGateArrival(second, foot.entrance, foot);

        if (performanceOnly)
            yield break;

        var views = new List<CityGateViewAudit>();
        foreach (var camera in cityGateViews)
        {
            var shot = new CityGateViewAudit { name = camera.name };
            views.Add(shot);
            foreach (var instruction in CheckTransitionView(cityGateTransition, output, "city-gate-transition-" + camera.name,
                         camera.eye, camera.target, pixels => shot.changedPixels = pixels, camera.lensMm))
                yield return instruction;
        }
        row.views = views.ToArray();
        row.pass = row.renderers > 0 && row.colliders == 0 && row.watergateReached && row.sacredFootReached
            && row.views.Length == 3 && row.views.All(shot => shot.changedPixels > 5000);
    }

    bool CheckCityGateArrival(Walk walk, Vector3 destination, Tile tile)
        => walk.geometryPass && walk.forwardBlockedSteps == 0
            && Flat(walk.stoppedAt - destination).magnitude <= WaypointTolerance
            && Ground(walk.stoppedAt, out var ground) && ground.collider.transform.IsChildOf(tile.root.transform);
}

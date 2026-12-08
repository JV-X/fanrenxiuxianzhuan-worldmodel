using System;
using System.Collections.Generic;
using System.Linq;
using Unity.Profiling;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable]
    public sealed class BreakageSite
    {
        public string tileId;
        public S4BreakageLane lane;
        public Vector3 junction;
    }

    [Serializable]
    sealed class BreakageAudit
    {
        public string asset, tileId, floor;
        public bool rejectedOutOfReach, dry, burning, neighborInitiallyUnlit, spreadFromMovingDebris;
        public int fragments, movingFragments, solidFragments, fragmentsWithFlames, fragmentsWithThreeLods;
        public int fragmentsTouchingGround, fragmentsWithCollision;
        public float ignitingFragmentTravel, bypassMeters;
        public bool bypassPass, pass;
    }

    public BreakageSite[] breakageSites = Array.Empty<BreakageSite>();

    const float BreakageRange = 4.8f;
    static readonly float[] AimHeights = { .39f, .84f, 1.29f, 1.65f };

    bool TryBreakage(Vector3 direction, bool ignite)
    {
        if (breakageSites.Length == 0)
            return false;
        var nearest = BreakageRange;
        Collider target = null;
        foreach (var height in AimHeights)
        {
            var origin = actor.transform.position + Vector3.up * height;
            if (Physics.Raycast(origin, direction, out var hit, nearest, followCamera.blockingLayers,
                    QueryTriggerInteraction.Ignore))
            {
                nearest = hit.distance;
                target = hit.collider;
            }
        }
        var breakable = target ? target.GetComponentInParent<S4Breakable>() : null;
        return breakable && (ignite ? breakable.IgniteAt(target) : breakable.Shatter(direction, 6.2f));
    }

    void FaceBreakable(S4Breakable target, float west, bool openShed)
    {
        var bounds = target.IntactCollider.bounds;
        var z = openShed ? bounds.min.z + bounds.size.z * .10f : bounds.center.z;
        Place(new Vector3(bounds.min.x - west, target.transform.position.y, z));
        look = Vector3.right;
    }

    IEnumerable<YieldInstruction> CheckBreakage(BreakageSite site, Report report, string output, ProfilerRecorder draws)
    {
        var lane = site.lane;
        var row = new BreakageAudit { asset = lane.asset, tileId = site.tileId, floor = lane.floor.name };
        report.breakage.Add(row);
        var openShed = lane.asset == "shed";

        FaceBreakable(lane.intact, BreakageRange + 1f, openShed);
        row.rejectedOutOfReach = !TryBreakage(look, true) && lane.intact.State == S4Breakable.BreakageState.Intact;
        FaceBreakable(lane.intact, 2.3f, openShed);
        row.dry = TryBreakage(look, false) && lane.intact.State == S4Breakable.BreakageState.Fractured
            && !lane.intact.IntactCollider.enabled && lane.intact.VisibleFlames == 0;
        FrameBreakage(lane.intact);
        yield return new WaitForSeconds(.28f);
        yield return new WaitForEndOfFrame();
        SaveScreenshot(output, $"breakage-{lane.asset}-dry");

        FaceBreakable(lane.source, 2.3f, openShed);
        row.burning = TryBreakage(look, true) && lane.source.State == S4Breakable.BreakageState.Burning
            && lane.source.IntactCollider.enabled && HasFlame(lane.source.IntactFire)
            && lane.source.IntactLod.lodCount == 3 && lane.source.BurningLod.lodCount == 3;
        FrameBreakage(lane.source);
        yield return new WaitForEndOfFrame();
        SaveScreenshot(output, $"breakage-{lane.asset}-burning");

        var pieces = lane.source.Pieces;
        var starts = pieces.ToDictionary(piece => piece.body, piece => piece.body.transform.position);
        var contacts = pieces.Select(piece =>
        {
            var probe = piece.body.gameObject.AddComponent<S4GroundContactProbe>();
            probe.floor = lane.floor;
            return probe;
        }).ToArray();
        row.neighborInitiallyUnlit = lane.neighbor.State == S4Breakable.BreakageState.Intact;
        void OnSpread(S4Breakable source, Rigidbody shard)
        {
            if (source != lane.source || !shard || !starts.TryGetValue(shard, out var initial))
                return;
            row.ignitingFragmentTravel = Vector3.Distance(initial, shard.position);
            row.spreadFromMovingDebris = row.ignitingFragmentTravel >= .12f;
        }
        lane.neighbor.Ignited += OnSpread;
        var shattered = TryBreakage(look, false);
        Physics.SyncTransforms();
        row.fragments = pieces.Length;
        row.solidFragments = pieces.Count(piece => piece.collider.enabled && !piece.collider.isTrigger
            && piece.collider.bounds.size.sqrMagnitude > 0f);
        row.fragmentsWithThreeLods = pieces.Count(piece => piece.intactLod.lodCount == 3 && piece.burningLod.lodCount == 3);
        row.fragmentsWithFlames = pieces.Count(piece => piece.IsBurning && HasFlame(piece.flame));
        var traveled = new HashSet<Rigidbody>();
        var shot = false;
        var waitSteps = Mathf.CeilToInt(3.3f / Time.fixedDeltaTime);
        for (var step = 0; step < waitSteps; step++)
        {
            yield return new WaitForFixedUpdate();
            foreach (var piece in pieces)
                if (Vector3.Distance(starts[piece.body], piece.body.position) > .24f)
                    traveled.Add(piece.body);
            if (!shot && row.spreadFromMovingDebris)
            {
                shot = true;
                FrameBreakage(lane.source, lane.neighbor.transform.position);
                yield return new WaitForEndOfFrame();
                SaveScreenshot(output, $"breakage-{lane.asset}-spread");
            }
        }
        lane.neighbor.Ignited -= OnSpread;
        row.movingFragments = traveled.Count;
        row.fragmentsWithCollision = contacts.Count(probe => probe.HitObjects.Count > 0);
        row.fragmentsTouchingGround = contacts.Count(probe => probe.HasContact);

        var start = site.junction;
        // 松树从北侧解体，绕行沿同一条路的南侧通过碎片区。
        var side = lane.asset == "pine" ? -2f : 2f;
        var route = new[] { start, start + new Vector3(5f, 0, side), start + new Vector3(18f, 0, side),
            start + Vector3.right * 23f };
        foreach (var instruction in CheckWalk(report, $"{site.tileId} 路旁四态件绕行", route,
            Array.Empty<Tile>(), draws, WalkSpeed))
            yield return instruction;
        var walk = report.walks.Last();
        row.bypassMeters = walk.traveledMeters;
        row.bypassPass = walk.pass && row.bypassMeters > 22f;
        row.pass = row.rejectedOutOfReach && row.dry && row.burning && shattered
            && lane.source.State == S4Breakable.BreakageState.BurningFractured && row.neighborInitiallyUnlit
            && row.spreadFromMovingDebris && lane.neighbor.State == S4Breakable.BreakageState.Burning
            && row.fragments >= 4 && row.fragments == row.movingFragments && row.fragments == row.solidFragments
            && row.fragments == row.fragmentsWithThreeLods && row.fragments == row.fragmentsWithFlames
            && row.fragmentsTouchingGround > 0 && row.fragments == row.fragmentsWithCollision && row.bypassPass;
    }

    static bool HasFlame(GameObject flame) => flame.activeInHierarchy
        && flame.GetComponentsInChildren<MeshRenderer>().Any(renderer => renderer.enabled
            && renderer.sharedMaterial && renderer.sharedMaterial.shader.isSupported);

    void FrameBreakage(S4Breakable source, Vector3? neighbor = null)
    {
        var target = source.transform.position + Vector3.up * 1.3f;
        if (neighbor.HasValue)
            target = (target + neighbor.Value + Vector3.up) * .5f;
        Show(target + new Vector3(3.5f, 3.6f, 8.2f), target);
    }
}

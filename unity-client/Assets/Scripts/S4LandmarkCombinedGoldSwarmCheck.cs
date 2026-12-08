using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable] sealed class GoldSwarmAudit
    {
        public bool farRejected, elevatedRejected, repeatedRejected, pouchIsolated, reset, ended, replayed, pass;
        public float approachMeters;
        public string scope;
        public string site = "ice-fire-trial";
        public List<GoldSwarmShot> shots = new();
    }

    [Serializable] sealed class GoldSwarmShot
    {
        public int lod, count, wings, flecks, movingSources, visibleSwarmPixels, visibleDustPixels;
        public float sourceErrorM, tailM, seconds;
        public string clip, sha256, screenshot, baseline;
        public GoldSwarmMotionCheck.MotionCheck original;
    }

    bool TryGoldSwarm() => goldSwarm && goldSwarm.TryBegin(actor.transform.position, cameraView.transform);

    IEnumerable<YieldInstruction> CheckGoldSwarm(Report report, string output, Tile site)
    {
        var row = new GoldSwarmAudit { scope = goldSwarm.scope };
        report.goldSwarm = row;
        goldSwarm.ResetSwarm();
        var position = goldSwarm.transform.position;
        Place(site.entrance);
        row.farRejected = !TryGoldSwarm() && !goldSwarm.Playing;
        row.elevatedRejected = !goldSwarm.TryBegin(position + Vector3.up * 2, cameraView.transform);
        var start = actor.transform.position;
        for (var frame = 0; frame < 180 && !goldSwarm.Ready(actor.transform.position); frame++)
            MoveActor(Vector3.back * .075f + Vector3.down * .08f, 1f / 60f);
        row.approachMeters = Flat(actor.transform.position - start).magnitude;
        if (!GoldSwarmGround(site) || row.approachMeters < 5)
            yield break;

        var pouchBefore = spiritPouch && spiritPouch.Released;
        var petBefore = spiritPouch ? spiritPouch.pet.transform.position : Vector3.zero;
        var target = goldSwarm.origin.position + Vector3.up * 1.65f;
        var oldFov = cameraView.fieldOfView;
        var distances = new[] { 9.5f, 17f, 24f };
        try
        {
            for (var lod = 0; lod < goldSwarm.levels.Length; lod++)
            {
                var eye = target + Vector3.forward * distances[lod] + Vector3.up * (1.25f + lod * 1.5f);
                Show(eye, target);
                cameraView.fieldOfView = 2 * Mathf.Atan(2.48f / distances[lod]) * Mathf.Rad2Deg;
                if (!TryGoldSwarm() || goldSwarm.ActiveLod != lod)
                    yield break;
                row.repeatedRejected = !TryGoldSwarm() && (lod == 0 || row.repeatedRejected);
                foreach (var motion in goldSwarm.levels[lod].source.motions)
                {
                    // 原 glTF 顺序为 gather、dash，按真实试玩时钟逐步走到两段拍点。
                    var shotTime = motion.name == "gather" ? 1.5f : 5.08f;
                    while (goldSwarm.Age + 1f / 60f < shotTime)
                        goldSwarm.Advance(1f / 60f, cameraView.transform);
                    goldSwarm.Advance(shotTime - goldSwarm.Age, cameraView.transform);
                    yield return new WaitForEndOfFrame();
                    row.shots.Add(CaptureGoldSwarm(output, lod, motion));
                }
                if (lod == 0)
                {
                    goldSwarm.ResetSwarm();
                    row.reset = DormantGoldSwarm();
                    row.replayed = TryGoldSwarm() && goldSwarm.Age == 0 && !goldSwarm.Dashing;
                }
                goldSwarm.Advance(2 * S4LandmarkGoldSwarm.ClipSeconds - goldSwarm.Age, cameraView.transform);
                row.ended = DormantGoldSwarm() && (lod == 0 || row.ended);
            }

            row.pouchIsolated = !spiritPouch || pouchBefore == spiritPouch.Released
                && spiritPouch.pet.transform.position == petBefore && report.spiritPouch is { pass: true };
            row.pass = row.shots.Count == 6 && row.farRejected && row.elevatedRejected && row.repeatedRejected
                && row.pouchIsolated && row.reset && row.ended && row.replayed
                && row.shots.All(shot => shot.wings == 2 * shot.count && shot.flecks == 24 * shot.count
                    && shot.movingSources >= .75f * shot.count && shot.visibleSwarmPixels > 250 && shot.visibleDustPixels > 150
                    && shot.sourceErrorM < .0001f && shot.tailM > .005f);
        }
        finally
        {
            goldSwarm.ResetSwarm();
            cameraView.fieldOfView = oldFov;
        }
    }

    bool GoldSwarmGround(Tile site) => Ground(actor.transform.position, out var floor)
        && floor.collider.transform.IsChildOf(site.root.transform);

    bool DormantGoldSwarm() => !goldSwarm.Playing && goldSwarm.Age == 0
        && goldSwarm.levels.All(level => !level.instance.activeSelf && (level.dust == null || !level.dust.Visible));

    GoldSwarmShot CaptureGoldSwarm(string output, int lod, GoldSwarmInputs.Motion motion)
    {
        var level = goldSwarm.levels[lod];
        var animation = goldSwarm.Dashing ? level.dash : level.gather;
        if (animation.name != motion.name || goldSwarm.ActiveLod != lod)
            throw new InvalidOperationException("试玩展示的动作和档位与同机位回读不符。");
        var shot = new GoldSwarmShot
        {
            lod = lod, clip = animation.name, sha256 = level.source.sha256, count = level.bodies.Length,
            seconds = goldSwarm.Age, wings = level.wings.Length, flecks = level.dust.Flecks,
            movingSources = level.dust.MovingSources, sourceErrorM = level.dust.SourceErrorM,
            tailM = level.dust.MeanTailDepthM, screenshot = $"gold-swarm-lod{lod}-{animation.name}.png",
            baseline = $"gold-swarm-lod{lod}-{animation.name}-idle.png",
        };
        Color32[] Frame(string directory = null, string file = null) =>
            S4LandmarkTour.CaptureFrame(cameraView, directory, file, Screen.width, Screen.height);
        Frame();
        var active = Frame(output, shot.screenshot);
        level.dust.Visible = false;
        try
        {
            shot.visibleDustPixels = WarmDifference(active, Frame());
            level.instance.SetActive(false);
            shot.visibleSwarmPixels = WarmDifference(active, Frame(output, shot.baseline));
        }
        finally
        {
            level.instance.SetActive(true);
            level.dust.Visible = true;
        }
        shot.original = GoldSwarmMotionCheck.Measure(level.instance, level.bodies, level.wings, animation, motion);
        goldSwarm.Advance(0, cameraView.transform);
        return shot;
    }

    static int WarmDifference(Color32[] active, Color32[] reference)
    {
        var count = 0;
        for (var i = 0; i < active.Length; i++)
        {
            var color = active[i];
            if (color.r > 75 && color.r > color.b * 1.24f && color.g > color.b
                && color.r > reference[i].r + 16 && color.g > reference[i].g + 7)
                count++;
        }
        return count;
    }
}

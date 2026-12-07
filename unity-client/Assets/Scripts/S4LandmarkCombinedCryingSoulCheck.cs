using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable]
    sealed class CryingSoulAudit
    {
        public string clip = S4LandmarkCryingSoul.ClipName;
        public bool pass, reachedAfterTransport, rejectedBeforeArrival, rejectedAtDistance;
        public Vector3 entry, encounter;
        public string encounterGround;
        public List<CryingSoulLodAudit> levels = new();
        public CryingSoulAutoLodAudit autoLod;
        public CryingSoulHammerAudit hammer;
    }

    [Serializable]
    sealed class CryingSoulLodAudit
    {
        public int lod, triangles, bones, frames, palmHits, frozenHits;
        public int airVisiblePixels, landVisiblePixels;
        public string sha256, handBone, airScreenshot, landScreenshot, landingGround;
        public bool pass, started, activeCollider, renderSamples;
        public float peakClearance, minClearance, landingClearance, travelMeters, turnDegrees;
        public float palmTravel, expectedPalmTravel, palmMaxError, synchronizedPalmMaxError;
    }

    IEnumerable<YieldInstruction> CheckCryingSoul(Report report, string output)
    {
        var result = report.cryingSoul;
        result.entry = actor.transform.position;
        result.encounter = cryingSoul.transform.position;
        result.rejectedAtDistance = !cryingSoul.TryBegin(transport.arrivalLanding.position, transport.HasArrived);
        result.reachedAfterTransport = report.transportPass && transport.HasArrived
            && Vector3.Distance(Flat(result.entry), Flat(transport.arrivalExit.position)) < .22f;
        if (!result.reachedAfterTransport || !Ground(result.encounter, out var floor))
            yield break;
        result.encounterGround = floor.collider.name;

        foreach (var instruction in CheckCryingSoulAutoLod(result, floor.point.y, output))
            yield return instruction;
        for (var lod = 0; lod < cryingSoul.levels.Length; lod++)
            foreach (var instruction in CheckCryingSoulLod(result, lod, floor.point.y, output))
                yield return instruction;
        if (cryingSoul.hammerEnabled)
            foreach (var instruction in CheckCryingSoulHammer(result, output))
                yield return instruction;
        result.pass = result.rejectedBeforeArrival && result.rejectedAtDistance && result.reachedAfterTransport
            && result.encounterGround.StartsWith("Solid_Arrival", StringComparison.Ordinal)
            && result.autoLod is { pass: true }
            && (!cryingSoul.hammerEnabled || result.hammer is { pass: true })
            && result.levels.Count == 3 && result.levels.All(level => level.pass);
    }

    IEnumerable<YieldInstruction> CheckCryingSoulLod(CryingSoulAudit result, int lod, float floor, string output)
    {
        var level = cryingSoul.levels[lod];
        var row = new CryingSoulLodAudit
        {
            lod = lod, sha256 = level.sha256, triangles = level.triangles, bones = level.skin.bones.Length,
            handBone = level.hand.name, minClearance = float.MaxValue
        };
        result.levels.Add(row);
        cryingSoul.SelectAuditLod(lod);
        row.started = TryCryingSoul(withHammer: false);
        if (!row.started)
            yield break;
        var expectedStart = PalmPoint(level.hand);
        var hipsStart = level.hips.position;
        var headingStart = level.hips.rotation;
        row.activeCollider = cryingSoul.levels.Count(candidate => candidate.palm.enabled) == 1
            && level.palm.enabled && level.palm.transform == level.hand;
        var frozen = new GameObject("Crying Soul frozen palm control");
        var frozenPalm = frozen.AddComponent<SphereCollider>();
        frozen.transform.position = expectedStart;
        frozenPalm.radius = .022f;
        var baked = new Mesh();
        try
        {
            Physics.SyncTransforms();
            row.activeCollider &= ProbePalm(expectedStart, level.palm) && ProbePalm(expectedStart, frozenPalm);
            var physicsStart = level.palm.bounds.center;
            var point = result.encounter + cryingSoul.transform.forward * .30f + Vector3.up * .55f;
            Show(point + new Vector3(.33f, 1.05f, 1.20f), point);
            for (var frame = 1; frame <= 60; frame++)
            {
                cryingSoul.Advance(1f / 24f);
                row.frames++;
                level.skin.BakeMesh(baked);
                var clearance = baked.vertices.Min(vertex => level.skin.transform.TransformPoint(vertex).y) - floor;
                row.minClearance = Mathf.Min(row.minClearance, clearance);
                row.peakClearance = Mathf.Max(row.peakClearance, clearance);
                if (frame == 27)
                    row.turnDegrees = Quaternion.Angle(headingStart, level.hips.rotation);
                if (frame % 6 == 0)
                {
                    Physics.SyncTransforms();
                    var expected = PalmPoint(level.hand);
                    var center = level.palm.bounds.center;
                    if (ProbePalm(expected, level.palm)) row.palmHits++;
                    if (ProbePalm(expected, frozenPalm)) row.frozenHits++;
                    row.palmMaxError = Mathf.Max(row.palmMaxError, Vector3.Distance(center, expected));
                    row.palmTravel = Mathf.Max(row.palmTravel, Vector3.Distance(physicsStart, center));
                    row.expectedPalmTravel = Mathf.Max(row.expectedPalmTravel, Vector3.Distance(expectedStart, expected));
                    row.synchronizedPalmMaxError = Mathf.Max(row.synchronizedPalmMaxError,
                        cryingSoul.levels.Max(candidate => Vector3.Distance(PalmPoint(candidate.hand), expected)));
                }
                if (frame == 60)
                {
                    var landing = level.hips.position;
                    landing.y = floor;
                    if (Ground(landing, out var hit))
                    {
                        row.landingGround = hit.collider.name;
                        row.landingClearance = clearance + floor - hit.point.y;
                    }
                }
                if (frame is not (27 or 60))
                    continue;
                yield return new WaitForEndOfFrame();
                var screenshot = $"crying-soul-lod{lod}-{(frame == 27 ? "air" : "land")}";
                var withSoul = ReadCryingSoulFrame(output, screenshot);
                level.skin.forceRenderingOff = true;
                yield return new WaitForEndOfFrame();
                var withoutSoul = ReadCryingSoulFrame(output, null);
                level.skin.forceRenderingOff = false;
                var visiblePixels = withSoul.Zip(withoutSoul, (a, b) => Math.Abs(a.r - b.r)
                    + Math.Abs(a.g - b.g) + Math.Abs(a.b - b.b) > 30).Count(changed => changed);
                if (frame == 27)
                {
                    row.airScreenshot = screenshot + ".png";
                    row.airVisiblePixels = visiblePixels;
                }
                else
                {
                    row.landScreenshot = screenshot + ".png";
                    row.landVisiblePixels = visiblePixels;
                }
            }
            row.travelMeters = Flat(level.hips.position - hipsStart).magnitude;
            row.renderSamples = row.airVisiblePixels > 2000 && row.landVisiblePixels > 2000;
            row.pass = row.started && row.activeCollider && row.renderSamples && !cryingSoul.Playing
                && row.frames == 60 && row.palmHits == 10 && row.frozenHits == 0
                && row.palmMaxError < .002f && row.palmTravel > .65f && row.synchronizedPalmMaxError < .002f
                && Mathf.Abs(row.palmTravel - row.expectedPalmTravel) < .002f
                && row.peakClearance > .40f && row.minClearance > -.006f && Mathf.Abs(row.landingClearance) < .006f
                && row.landingGround != null && row.landingGround.StartsWith("Solid_Arrival", StringComparison.Ordinal)
                && row.travelMeters is > .60f and < .80f && row.turnDegrees > 45f;
        }
        finally
        {
            frozen.SetActive(false);
            Destroy(frozen);
            Destroy(baked);
            cryingSoul.ResetPose();
            cryingSoul.SelectAuditLod(-1);
        }
    }

    static Color32[] ReadCryingSoulFrame(string output, string name)
    {
        var image = ScreenCapture.CaptureScreenshotAsTexture();
        try
        {
            if (name != null)
                System.IO.File.WriteAllBytes(System.IO.Path.Combine(output, name + ".png"), image.EncodeToPNG());
            return image.GetPixels32();
        }
        finally { Destroy(image); }
    }

    // 由掌骨独立预测探针位置，静止在起始点的对照球在运动过程中应当漏检。
    static Vector3 PalmPoint(Transform hand) => hand.TransformPoint(new Vector3(0, .015f, 0));

    static bool ProbePalm(Vector3 point, SphereCollider collider) =>
        Physics.RaycastAll(point - Vector3.up * .065f, Vector3.up, .13f, Physics.AllLayers,
            QueryTriggerInteraction.Ignore).Any(hit => hit.collider == collider);
}

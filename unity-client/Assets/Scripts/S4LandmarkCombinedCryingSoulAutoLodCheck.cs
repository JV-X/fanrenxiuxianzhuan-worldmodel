using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable]
    sealed class CryingSoulAutoLodAudit
    {
        public bool pass;
        public float fov, lodBias, lodSize;
        public Vector3 target, cameraDirection;
        public List<CryingSoulLodSight> sweep = new();
        public List<CryingSoulLodBoundary> boundaries = new();
        public CryingSoulAutoMotion motion;
    }

    [Serializable]
    sealed class CryingSoulLodSight
    {
        public float distance;
        public int lod;
        public int[] colorPixels;
        public string proofScreenshot, naturalScreenshot;
    }

    [Serializable]
    sealed class CryingSoulLodBoundary
    {
        public int nearLod, farLod;
        public float threshold, lastNearDistance, firstFarDistance;
        public CryingSoulLodSight lastNear, firstFar;
        public bool pass;
    }

    [Serializable]
    sealed class CryingSoulAutoMotion
    {
        public bool pass, started, activeCollider;
        public int frames, palmHits, frozenHits;
        public List<CryingSoulLodSight> views = new();
        public string landingGround;
        public float peakClearance, landingClearance, palmTravel, maxBoneGap;
    }

    IEnumerable<YieldInstruction> CheckCryingSoulAutoLod(CryingSoulAudit result, float floor, string output)
    {
        var group = cryingSoul.lodGroup;
        var lods = group.GetLODs();
        var audit = new CryingSoulAutoLodAudit
        {
            fov = cameraView.fieldOfView, lodBias = QualitySettings.lodBias, lodSize = group.size,
            target = group.transform.TransformPoint(group.localReferencePoint),
            cameraDirection = new Vector3(.27f, .85f, .34f).normalized
        };
        result.autoLod = audit;
        var originalMaterials = cryingSoul.levels.Select(level => level.skin.sharedMaterials).ToArray();
        var colors = new[] { Color.red, Color.green, Color.magenta };
        var material = colors.Select(color =>
        {
            var marker = new Material(cryingSoul.lodEvidenceShader);
            marker.SetColor("_ProofColor", color);
            return marker;
        }).ToArray();
        var marked = originalMaterials.Select((slots, index) => Enumerable.Repeat(material[index], slots.Length).ToArray()).ToArray();
        // 在实际相机上测色，距离只用于移动机位。三档渲染器及 LODGroup 一直保持自动设置。
        var projected = audit.lodSize * audit.lodBias / (2f * Mathf.Tan(audit.fov * Mathf.Deg2Rad / 2f));
        var estimates = lods.Select(lod => projected / lod.screenRelativeTransitionHeight).ToArray();
        var stations = new[] { estimates[0] * .45f, (estimates[0] + estimates[1]) / 2f,
            estimates[1] * 1.65f, estimates[2] * 1.32f };
        var names = new[] { "near", "mid", "far", "culled", "far-return", "mid-return", "near-return" };
        var outbound = new[] { 0, 1, 2, 3, 2, 1, 0 };
        try
        {
            cryingSoul.ResetPose();
            for (var index = 0; index < outbound.Length; index++)
            {
                var distance = stations[outbound[index]];
                for (var level = 0; level < marked.Length; level++)
                    cryingSoul.levels[level].skin.sharedMaterials = marked[level];
                var stem = "crying-soul-auto-" + names[index];
                foreach (var instruction in ObserveAutoLod(audit, distance, output, stem + "-proof", audit.sweep.Add))
                    yield return instruction;
                if (index >= 3)
                    continue;
                RestoreMaterials();
                yield return null;
                yield return new WaitForEndOfFrame();
                SaveScreenshot(output, stem);
                audit.sweep[index].naturalScreenshot = stem + ".png";
            }

            var sequence = new[] { 0, 1, 2, -1, 2, 1, 0 };
            if (!audit.sweep.Select(sample => sample.lod).SequenceEqual(sequence))
                yield break;
            for (var index = 0; index < lods.Length; index++)
            {
                var boundary = new CryingSoulLodBoundary
                {
                    nearLod = sequence[index], farLod = sequence[index + 1], threshold = lods[index].screenRelativeTransitionHeight,
                    lastNear = audit.sweep[index], firstFar = audit.sweep[index + 1]
                };
                audit.boundaries.Add(boundary);
                for (var step = 0; step < 12; step++)
                {
                    var width = boundary.firstFar.distance - boundary.lastNear.distance;
                    if (width <= .08f)
                    {
                        boundary.pass = true;
                        break;
                    }
                    CryingSoulLodSight sample = null;
                    foreach (var instruction in ObserveAutoLod(audit, boundary.lastNear.distance + width / 2f,
                        output, null, observed => sample = observed))
                        yield return instruction;
                    if (sample.lod == boundary.nearLod)
                        boundary.lastNear = sample;
                    else if (sample.lod == boundary.farLod)
                        boundary.firstFar = sample;
                    else
                        break;
                }
                boundary.lastNearDistance = boundary.lastNear.distance;
                boundary.firstFarDistance = boundary.firstFar.distance;
            }
            foreach (var instruction in CheckCryingSoulMotionWithAutoLod(audit, stations, floor, output))
                yield return instruction;
            audit.pass = audit.boundaries.Count == 3 && audit.boundaries.All(boundary => boundary.pass) && audit.motion.pass;
        }
        finally
        {
            cryingSoul.ResetPose();
            RestoreMaterials();
            foreach (var marker in material)
                Destroy(marker);
        }

        void RestoreMaterials()
        {
            for (var index = 0; index < originalMaterials.Length; index++)
                cryingSoul.levels[index].skin.sharedMaterials = originalMaterials[index];
        }
    }

    IEnumerable<YieldInstruction> ObserveAutoLod(CryingSoulAutoLodAudit audit, float distance, string output,
        string screenshot, Action<CryingSoulLodSight> accept)
    {
        Show(audit.target + audit.cameraDirection * distance, audit.target);
        yield return null;
        yield return new WaitForEndOfFrame();
        var colors = new int[3];
        var pixels = ReadCryingSoulFrame(output, screenshot);
        var width = Screen.width;
        var height = Screen.height;
        for (var y = height / 5; y < height * 4 / 5; y++)
            for (var x = width / 5; x < width * 4 / 5; x++)
            {
                var pixel = pixels[y * width + x];
                if (pixel.g < 25 && pixel.r > 230 && pixel.b < 25) colors[0]++;
                if (pixel.g > 230 && pixel.r < 25 && pixel.b < 25) colors[1]++;
                if (pixel.g < 25 && pixel.r > 230 && pixel.b > 230) colors[2]++;
            }
        var visible = Enumerable.Range(0, colors.Length).Where(index => colors[index] >= 8).ToArray();
        accept(new CryingSoulLodSight
        {
            distance = Vector3.Distance(cameraView.transform.position, audit.target), colorPixels = colors,
            lod = visible.Length == 1 ? visible[0] : visible.Length == 0 ? -1 : -2,
            proofScreenshot = screenshot == null ? null : screenshot + ".png"
        });
    }

    IEnumerable<YieldInstruction> CheckCryingSoulMotionWithAutoLod(CryingSoulAutoLodAudit audit, float[] distances,
        float floor, string output)
    {
        var motion = new CryingSoulAutoMotion { started = TryCryingSoul(withHammer: false) };
        audit.motion = motion;
        if (!motion.started)
            yield break;
        var main = cryingSoul.levels[0];
        var fixedProbe = new GameObject("Frozen palm in automatic LOD check");
        fixedProbe.transform.position = PalmPoint(main.hand);
        var frozen = fixedProbe.AddComponent<SphereCollider>();
        frozen.radius = .022f;
        var baked = new Mesh();
        try
        {
            Physics.SyncTransforms();
            var initialPalm = main.palm.bounds.center;
            motion.activeCollider = cryingSoul.levels.Count(level => level.palm.enabled) == 1 && main.palm.enabled
                && main.palm.transform == main.hand && ProbePalm(PalmPoint(main.hand), main.palm)
                && ProbePalm(PalmPoint(main.hand), frozen);
            for (var frame = 1; frame <= 60; frame++)
            {
                cryingSoul.Advance(1f / 24f);
                motion.frames++;
                main.skin.BakeMesh(baked);
                var lowest = baked.vertices.Min(vertex => main.skin.transform.TransformPoint(vertex).y);
                motion.peakClearance = Mathf.Max(motion.peakClearance, lowest - floor);
                if (frame % 6 == 0)
                {
                    Physics.SyncTransforms();
                    var center = main.palm.bounds.center;
                    var expected = PalmPoint(main.hand);
                    if (ProbePalm(expected, main.palm)) motion.palmHits++;
                    if (ProbePalm(expected, frozen)) motion.frozenHits++;
                    motion.palmTravel = Mathf.Max(motion.palmTravel, Vector3.Distance(initialPalm, center));
                    motion.maxBoneGap = Mathf.Max(motion.maxBoneGap,
                        cryingSoul.levels.Max(level => Vector3.Distance(center, PalmPoint(level.hand))));
                }

                var station = frame switch { 12 => 0, 27 => 1, 44 => 2, _ => -1 };
                if (station >= 0)
                    foreach (var instruction in ObserveAutoLod(audit, distances[station], output,
                        $"crying-soul-auto-motion-{frame:00}", motion.views.Add))
                        yield return instruction;
                if (frame == 60 && Ground(new Vector3(main.hips.position.x, floor, main.hips.position.z), out var hit))
                {
                    motion.landingGround = hit.collider.name;
                    motion.landingClearance = lowest - hit.point.y;
                }
            }
            motion.pass = motion.activeCollider && !cryingSoul.Playing && motion.frames == 60 && motion.peakClearance > .4f
                && motion.views.Select(view => view.lod).SequenceEqual(new[] { 0, 1, 2 })
                && motion.palmHits == 10 && motion.frozenHits == 0 && motion.palmTravel > .65f && motion.maxBoneGap < .002f
                && motion.landingGround == "Solid_ArrivalLookout" && Mathf.Abs(motion.landingClearance) < .006f;
        }
        finally
        {
            fixedProbe.SetActive(false);
            Destroy(fixedProbe);
            Destroy(baked);
        }
    }
}

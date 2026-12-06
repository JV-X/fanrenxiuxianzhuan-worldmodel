using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

static class S0ShoeGrounding
{
    const float SurfaceTolerance = .025f;
    const float SupportingFloatLimit = .04f;
    const float MaximumRootLift = .24f;

    [Serializable]
    internal sealed class Result
    {
        public string status;
        public int shoeVertices;
        public int validFrames;
        public int supportFrames;
        public int launchFrames;
        public int airborneFrames;
        public int landingFrames;
        public int leftSupportFrames;
        public int rightSupportFrames;
        public int supportPenetrationBefore;
        public int supportPenetrationAfter;
        public int supportFloatingBefore;
        public int supportFloatingAfter;
        public int airborneBelowFloorFrames;
        public float proposedRootLiftMetres;
        public float minimumShoeBefore;
        public float minimumShoeAfter;
        public float minimumSupportingShoeBefore;
        public float minimumSupportingShoeAfter;
        public float maximumSupportingShoeAfter;
        public bool previewApplied;
        public bool originalRootMotion;
        public float rootVerticalRangeMetres;
        public Sample[] previewSamples;
        public Sample[] samples;
    }

    [Serializable]
    internal sealed class Sample
    {
        public float seconds;
        public string phase;
        public string supportFoot;
        public float leftHeel;
        public float leftForefoot;
        public float rightHeel;
        public float rightForefoot;
        public float rootY;
    }

    internal sealed class Sampler
    {
        readonly Collider floor;
        readonly Dictionary<SkinnedMeshRenderer, (int vertex, int patch)[]> selections;
        readonly int[] counts;
        readonly List<Sample> samples = new();

        internal Sampler(Animator animator, SkinnedMeshRenderer[] skins, Collider ground, Mesh scratch)
        {
            floor = ground;
            var foot = new[] { animator.GetBoneTransform(HumanBodyBones.LeftFoot), animator.GetBoneTransform(HumanBodyBones.RightFoot) };
            var toe = new[] { animator.GetBoneTransform(HumanBodyBones.LeftToes), animator.GetBoneTransform(HumanBodyBones.RightToes) };
            var axes = foot.Select((node, side) => Vector3.ProjectOnPlane(toe[side] ? toe[side].position - node.position
                : animator.transform.forward, Vector3.up).normalized).ToArray();
            var shoePoints = new[] {
                new List<(SkinnedMeshRenderer skin, int index, float height, float longitudinal)>(),
                new List<(SkinnedMeshRenderer skin, int index, float height, float longitudinal)>(),
            };
            foreach (var skin in skins.Where(renderer => renderer.sharedMesh.isReadable))
            {
                skin.BakeMesh(scratch);
                var vertices = scratch.vertices;
                var skinBones = skin.bones;
                var mesh = skin.sharedMesh;
                var transform = skin.localToWorldMatrix;
                var influence = mesh.GetAllBoneWeights();
                var influencePerVertex = mesh.GetBonesPerVertex();
                var weightIndex = 0;
                for (var index = 0; index < influencePerVertex.Length; index++)
                {
                    var right = 0f;
                    var left = 0f;
                    for (var weight = 0; weight < influencePerVertex[index]; weight++, weightIndex++)
                    {
                        var entry = influence[weightIndex];
                        if (entry.boneIndex >= skinBones.Length)
                            continue;
                        var bone = skinBones[entry.boneIndex];
                        if (bone == foot[0] || toe[0] && bone == toe[0])
                            left += entry.weight;
                        if (bone == foot[1] || toe[1] && bone == toe[1])
                            right += entry.weight;
                    }
                    if (index >= vertices.Length || Mathf.Max(left, right) < .65f)
                        continue;
                    var side = left > right ? 0 : 1;
                    var point = transform.MultiplyPoint3x4(vertices[index]);
                    if (point.y > foot[side].position.y + .01f)
                        continue;
                    shoePoints[side].Add((skin, index, point.y, Vector3.Dot(point - foot[side].position, axes[side])));
                }
            }

            var patches = new List<(SkinnedMeshRenderer skin, int vertex, int patch)>();
            for (var side = 0; side < shoePoints.Length; side++)
            {
                var points = shoePoints[side].OrderBy(point => point.longitudinal).ToArray();
                var end = points.Length / 3;
                AddPatch(points.Take(end), side * 2);
                AddPatch(points.Skip(points.Length - end), side * 2 + 1);
            }
            selections = patches.GroupBy(point => point.skin).ToDictionary(group => group.Key,
                group => group.Select(point => (point.vertex, point.patch)).ToArray());
            counts = Enumerable.Range(0, 4).Select(key => patches.Count(point => point.patch == key)).ToArray();

            void AddPatch(IEnumerable<(SkinnedMeshRenderer skin, int index, float height, float longitudinal)> region, int patch)
            {
                var lower = region.OrderBy(vertex => vertex.height).ToArray();
                foreach (var point in lower.Take(Math.Min(32, Math.Max(3, lower.Length / 5))))
                    patches.Add((point.skin, point.index, patch));
            }
        }

        internal void Sample(float seconds, float rootY, Mesh scratch)
        {
            if (counts.Any(count => count < 3))
                return;
            var heights = new[] { float.PositiveInfinity, float.PositiveInfinity, float.PositiveInfinity, float.PositiveInfinity };
            foreach (var (skin, selected) in selections)
            {
                skin.BakeMesh(scratch);
                var vertices = scratch.vertices;
                var transform = skin.localToWorldMatrix;
                foreach (var (vertex, patch) in selected)
                {
                    var point = transform.MultiplyPoint3x4(vertices[vertex]);
                    var ray = new Ray(point + Vector3.up * 2f, Vector3.down);
                    if (!floor.Raycast(ray, out var hit, 4f))
                        continue;
                    heights[patch] = Mathf.Min(heights[patch], point.y - hit.point.y);
                }
            }
            if (heights.All(float.IsFinite))
                samples.Add(new Sample { seconds = seconds, rootY = rootY,
                    leftHeel = heights[0], leftForefoot = heights[1], rightHeel = heights[2], rightForefoot = heights[3] });
        }

        internal Result Evaluate(string motion, float duration, bool originalRootMotion)
        {
            var result = new Result {
                status = "SHOE_OR_FLOOR_MISSING", shoeVertices = counts.Sum(), samples = samples.ToArray(),
                originalRootMotion = originalRootMotion,
            };
            result.validFrames = samples.Count;
            if (samples.Count < 9)
                return result;
            result.rootVerticalRangeMetres = samples.Max(sample => sample.rootY) - samples.Min(sample => sample.rootY);
            var jump = motion is "jump" or "jumping";
            var lows = samples.Select(LowerShoe).ToArray();
            var sortedLows = lows.OrderBy(value => value).ToArray();
            var candidates = new List<float>();
            if (jump)
            {
                var launch = samples.Where(point => point.seconds <= duration * .22f).Select(LowerShoe).OrderBy(height => height).ToArray();
                var landing = samples.Where(point => point.seconds >= duration * .68f).Select(LowerShoe).OrderBy(height => height).ToArray();
                if (launch.Length == 0 || landing.Length == 0)
                {
                    result.status = "CONTACT_PHASE_UNRESOLVED";
                    return result;
                }
                candidates.Add(launch[launch.Length / 4]);
                candidates.Add(landing[landing.Length / 4]);
            }
            else
            {
                for (var frame = 1; frame < lows.Length - 1; frame++)
                    if (lows[frame] <= lows[frame - 1] && lows[frame] <= lows[frame + 1] &&
                        lows[frame] < sortedLows[sortedLows.Length / 2])
                        candidates.Add(lows[frame]);
            }
            if (candidates.Count == 0)
            {
                result.status = "CONTACT_PHASE_UNRESOLVED";
                return result;
            }

            candidates.Sort();
            var supportHeight = candidates[candidates.Count / 2];
            result.proposedRootLiftMetres = Mathf.Clamp(-supportHeight, -MaximumRootLift, MaximumRootLift);
            result.minimumShoeBefore = sortedLows[0];
            result.minimumShoeAfter = sortedLows[0] + result.proposedRootLiftMetres;
            const float airborneThreshold = .045f;
            var firstAirborne = jump ? Array.FindIndex(lows, height => height - supportHeight > airborneThreshold) : -1;
            var lastAirborne = jump ? Array.FindLastIndex(lows, height => height - supportHeight > airborneThreshold) : -1;
            for (var index = 0; index < samples.Count; index++)
            {
                var sample = samples[index];
                var left = Mathf.Min(sample.leftHeel, sample.leftForefoot);
                var right = Mathf.Min(sample.rightHeel, sample.rightForefoot);
                var lowest = lows[index];
                if (jump && firstAirborne >= 0 && index >= firstAirborne && index <= lastAirborne)
                {
                    sample.phase = "AIRBORNE";
                    result.airborneFrames++;
                    if (lowest < -SurfaceTolerance)
                        result.airborneBelowFloorFrames++;
                    continue;
                }
                if (jump && firstAirborne >= 0)
                {
                    sample.phase = index < firstAirborne ? "LAUNCH_SUPPORT" : "LANDING_SUPPORT";
                    if (sample.phase == "LAUNCH_SUPPORT")
                        result.launchFrames++;
                    else
                        result.landingFrames++;
                }
                else if (!jump && motion is "run" or "running" or "fastrun" && lowest > supportHeight + .083f)
                {
                    sample.phase = "FLIGHT";
                    result.airborneFrames++;
                    continue;
                }
                else
                    sample.phase = "SUPPORT";

                sample.supportFoot = left < right - .025f ? "LEFT" : right < left - .025f ? "RIGHT" : "BOTH";
                result.supportFrames++;
                if (sample.supportFoot is "LEFT" or "BOTH") result.leftSupportFrames++;
                if (sample.supportFoot is "RIGHT" or "BOTH") result.rightSupportFrames++;
                if (lowest < -SurfaceTolerance) result.supportPenetrationBefore++;
                if (lowest + result.proposedRootLiftMetres < -SurfaceTolerance) result.supportPenetrationAfter++;
                if (lowest > SupportingFloatLimit) result.supportFloatingBefore++;
                if (lowest + result.proposedRootLiftMetres > SupportingFloatLimit) result.supportFloatingAfter++;
            }
            var supporting = samples.Where(sample => !IsAirborne(sample)).Select(LowerShoe).ToArray();
            if (supporting.Length > 0)
            {
                result.minimumSupportingShoeBefore = supporting.Min();
                result.minimumSupportingShoeAfter = supporting.Min() + result.proposedRootLiftMetres;
                result.maximumSupportingShoeAfter = supporting.Max() + result.proposedRootLiftMetres;
            }
            result.status = jump && (result.launchFrames == 0 || result.airborneFrames == 0 || result.landingFrames == 0)
                ? "CONTACT_PHASE_UNRESOLVED"
                : result.airborneBelowFloorFrames > 0 ? "AIRBORNE_SHOE_BELOW_FLOOR"
                : result.supportPenetrationAfter > 0 ? "PENETRATION_REMAINS" : "CONTACT_MEASURED";
            return result;
        }

        internal void VerifyPreview(Result result)
        {
            if (samples.Count != result.samples.Length)
            {
                result.status = "PREVIEW_EVIDENCE_MISSING";
                return;
            }
            result.previewApplied = true;
            result.previewSamples = samples.ToArray();
            for (var index = 0; index < samples.Count; index++)
            {
                result.previewSamples[index].phase = result.samples[index].phase;
                result.previewSamples[index].supportFoot = result.samples[index].supportFoot;
            }
            var supporting = result.previewSamples.Where(sample => !IsAirborne(sample)).Select(LowerShoe).ToArray();
            result.supportPenetrationAfter = supporting.Count(height => height < -SurfaceTolerance);
            result.supportFloatingAfter = supporting.Count(height => height > SupportingFloatLimit);
            result.minimumShoeAfter = result.previewSamples.Min(LowerShoe);
            if (supporting.Length > 0)
            {
                result.minimumSupportingShoeAfter = supporting.Min();
                result.maximumSupportingShoeAfter = supporting.Max();
            }
            result.airborneBelowFloorFrames = result.previewSamples.Count(sample => IsAirborne(sample) && LowerShoe(sample) < -SurfaceTolerance);
            result.status = result.supportPenetrationAfter >= result.supportPenetrationBefore || result.airborneBelowFloorFrames > 0
                ? "PREVIEW_DID_NOT_IMPROVE"
                : result.supportFloatingAfter > 0 ? "ROOT_OFFSET_PREVIEW_PARTIAL" : "ROOT_OFFSET_PREVIEW_MEASURED";
        }

        internal void ClearSamples() => samples.Clear();
    }

    static bool IsAirborne(Sample sample) => sample.phase is "AIRBORNE" or "FLIGHT";

    static float LowerShoe(Sample point) => Mathf.Min(point.leftHeel, point.leftForefoot, point.rightHeel, point.rightForefoot);
}

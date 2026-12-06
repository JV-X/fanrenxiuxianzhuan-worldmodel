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
        public string ikStatus;
        public int ikFailedSupportPenetration;
        public int ikFailedSupportFloating;
        public int ikAirborneBelowFloor;
        public float ikMaximumRootLiftMetres;
        public float ikMaximumRootFrameStepMetres;
        public float ikShortestSupportMetres;
        public float ikTallestSupportMetres;
        public float ikAirborneMaximumDifferenceMetres;
        public float ikMaximumKneeFrameChangeDegrees;
        public float sourceMaximumKneeFrameChangeDegrees;
        public Sample[] ikSamples;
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
        public Vector3 leftAnkle;
        public Vector3 rightAnkle;
        public Vector3 leftHip;
        public Vector3 rightHip;
        public float leftLegReach;
        public float rightLegReach;
        public float leftKneeDegrees;
        public float rightKneeDegrees;
    }

    internal sealed class Sampler
    {
        readonly Collider floor;
        readonly Transform[] feet;
        readonly Transform[] thighs;
        readonly Transform[] knees;
        readonly Dictionary<SkinnedMeshRenderer, (int vertex, int patch)[]> selections;
        readonly int[] counts;
        readonly List<Sample> samples = new();

        internal Sampler(Animator animator, SkinnedMeshRenderer[] skins, Collider ground, Mesh scratch)
        {
            floor = ground;
            var foot = new[] { animator.GetBoneTransform(HumanBodyBones.LeftFoot), animator.GetBoneTransform(HumanBodyBones.RightFoot) };
            feet = foot;
            thighs = new[] { animator.GetBoneTransform(HumanBodyBones.LeftUpperLeg), animator.GetBoneTransform(HumanBodyBones.RightUpperLeg) };
            knees = new[] { animator.GetBoneTransform(HumanBodyBones.LeftLowerLeg), animator.GetBoneTransform(HumanBodyBones.RightLowerLeg) };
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
                samples.Add(new Sample {
                    seconds = seconds, rootY = rootY, leftAnkle = feet[0].position, rightAnkle = feet[1].position,
                    leftHip = thighs[0].position, rightHip = thighs[1].position,
                    leftLegReach = LegReach(0), rightLegReach = LegReach(1),
                    leftKneeDegrees = KneeAngle(0), rightKneeDegrees = KneeAngle(1),
                    leftHeel = heights[0], leftForefoot = heights[1], rightHeel = heights[2], rightForefoot = heights[3]
                });

            float LegReach(int side) => Vector3.Distance(thighs[side].position, knees[side].position)
                + Vector3.Distance(knees[side].position, feet[side].position);

            float KneeAngle(int side) => Vector3.Angle(thighs[side].position - knees[side].position,
                feet[side].position - knees[side].position);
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

        internal void VerifyIk(Result result)
        {
            if (samples.Count != result.samples.Length)
            {
                result.ikStatus = "IK_EVIDENCE_MISSING";
                return;
            }
            result.ikSamples = samples.ToArray();
            for (var index = 0; index < result.samples.Length; index++)
            {
                var original = result.samples[index];
                samples[index].phase = original.phase;
                samples[index].supportFoot = original.supportFoot;
                if (IsAirborne(original))
                    result.ikAirborneMaximumDifferenceMetres = Mathf.Max(result.ikAirborneMaximumDifferenceMetres,
                        Mathf.Abs(LowerShoe(samples[index]) - LowerShoe(original)));
                if (index > 0)
                {
                    result.ikMaximumKneeFrameChangeDegrees = Mathf.Max(result.ikMaximumKneeFrameChangeDegrees,
                        KneeTravel(samples[index - 1], samples[index]));
                    result.sourceMaximumKneeFrameChangeDegrees = Mathf.Max(result.sourceMaximumKneeFrameChangeDegrees,
                        KneeTravel(result.samples[index - 1], original));
                }
            }
            var grounded = samples.Where(sample => !IsAirborne(sample)).Select(LowerShoe).ToArray();
            result.ikShortestSupportMetres = grounded.Min();
            result.ikTallestSupportMetres = grounded.Max();
            result.ikFailedSupportPenetration = grounded.Count(height => height < -SurfaceTolerance);
            result.ikFailedSupportFloating = grounded.Count(height => height > SupportingFloatLimit);
            result.ikAirborneBelowFloor = samples.Count(sample => IsAirborne(sample) && LowerShoe(sample) < -SurfaceTolerance);
            result.ikStatus = result.ikFailedSupportPenetration == 0 && result.ikFailedSupportFloating == 0 &&
                result.ikAirborneBelowFloor == 0 ? "IK_GROUNDING_CONTACT_MEASURED" : "IK_GROUNDING_PARTIAL";

            static float KneeTravel(Sample previous, Sample current) => Mathf.Max(
                Mathf.Abs(current.leftKneeDegrees - previous.leftKneeDegrees),
                Mathf.Abs(current.rightKneeDegrees - previous.rightKneeDegrees));
        }
    }

    static bool IsAirborne(Sample sample) => sample.phase is "AIRBORNE" or "FLIGHT";

    static float LowerShoe(Sample point) => Mathf.Min(point.leftHeel, point.leftForefoot, point.rightHeel, point.rightForefoot);

    internal static (Vector3 leftShift, Vector3 rightShift, float rootLift)[] PlanIk(Result result)
    {
        var raw = Enumerable.Range(0, result.samples.Length).Select(index => ChooseIk(result, index)).ToArray();
        // 向相邻帧平滑传递腿长上限；这样双脚交接时也不会突然抬高根部。
        const float maxLiftSpeed = .48f;
        var planned = new (Vector3 leftShift, Vector3 rightShift, float rootLift)[raw.Length];
        for (var index = 0; index < raw.Length; index++)
        {
            var time = result.samples[index].seconds;
            var lift = raw[index].rootLift;
            for (var neighbour = 0; neighbour < raw.Length; neighbour++)
                lift = Mathf.Min(lift, raw[neighbour].rootLift +
                    maxLiftSpeed * Mathf.Abs(result.samples[neighbour].seconds - time));
            var lowerBy = raw[index].rootLift - lift;
            var frame = result.samples[index];
            var left = frame.supportFoot is "LEFT" or "BOTH" ? raw[index].leftShift + Vector3.up * lowerBy : Vector3.zero;
            var right = frame.supportFoot is "RIGHT" or "BOTH" ? raw[index].rightShift + Vector3.up * lowerBy : Vector3.zero;
            planned[index] = (left, right, lift);
            if (index > 0)
                result.ikMaximumRootFrameStepMetres = Mathf.Max(result.ikMaximumRootFrameStepMetres,
                    Mathf.Abs(planned[index - 1].rootLift - lift));
        }
        return planned;
    }

    static (Vector3 leftShift, Vector3 rightShift, float rootLift) ChooseIk(Result result, int index)
    {
        var frame = result.samples[index];
        if (IsAirborne(frame))
            return (Vector3.zero, Vector3.zero, result.originalRootMotion ? 0f : result.proposedRootLiftMetres);
        var jump = result.originalRootMotion;
        // 走跑保留原绕地轨迹；跳跃的根部增量仅用于落脚窗口。
        var rootLift = jump ? Mathf.Clamp(-LowerShoe(frame) - .016f, 0f, .04f) : result.proposedRootLiftMetres;
        var leftLocked = frame.supportFoot is "LEFT" or "BOTH";
        var rightLocked = frame.supportFoot is "RIGHT" or "BOTH";
        var leftShift = leftLocked ? GoalShift(true, index) : Vector3.zero;
        var rightShift = rightLocked ? GoalShift(false, index) : Vector3.zero;
        if (!jump)
        {
            if (leftLocked)
                rootLift = LimitLift(rootLift, frame.leftHip, frame.leftAnkle + leftShift, frame.leftLegReach);
            if (rightLocked)
                rootLift = LimitLift(rootLift, frame.rightHip, frame.rightAnkle + rightShift, frame.rightLegReach);
        }
        if (leftLocked)
            leftShift.y = Mathf.Clamp(leftShift.y - rootLift, -.16f, .18f);
        if (rightLocked)
            rightShift.y = Mathf.Clamp(rightShift.y - rootLift, -.16f, .18f);
        return (leftShift, rightShift, rootLift);

        Vector3 GoalShift(bool left, int current)
        {
            var here = result.samples[current];
            var hereAnkle = left ? here.leftAnkle : here.rightAnkle;
            var height = left ? Mathf.Min(here.leftHeel, here.leftForefoot) : Mathf.Min(here.rightHeel, here.rightForefoot);
            var delayFrames = jump ? 0 : 2;
            var anchor = hereAnkle;
            for (var previous = current - 1; previous >= Mathf.Max(0, current - delayFrames); previous--)
            {
                var earlier = result.samples[previous];
                if (IsAirborne(earlier) || !(earlier.supportFoot == "BOTH" || earlier.supportFoot == (left ? "LEFT" : "RIGHT")))
                    break;
                anchor = left ? earlier.leftAnkle : earlier.rightAnkle;
            }
            var horizontal = Vector3.ClampMagnitude(Vector3.ProjectOnPlane(anchor - hereAnkle, Vector3.up), .035f);
            return horizontal + Vector3.up * (.008f - height);
        }

        static float LimitLift(float requested, Vector3 hip, Vector3 target, float legReach)
        {
            var horizontal = Vector3.ProjectOnPlane(hip - target, Vector3.up).sqrMagnitude;
            var vertical = Mathf.Sqrt(Mathf.Max(0f, (legReach - .003f) * (legReach - .003f) - horizontal));
            return Mathf.Min(requested, Mathf.Max(-.05f, target.y - hip.y + vertical));
        }
    }
}

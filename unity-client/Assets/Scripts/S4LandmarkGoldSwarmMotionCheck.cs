using System;
using System.Linq;
using UnityEngine;

public static class GoldSwarmMotionCheck
{
    [Serializable]
    public sealed class MotionCheck
    {
        public string name;
        public float sampleSeconds, meanTravelM, maxDccErrorM, maxLoopSeamM, maxWingLoopDegrees, meanSignedTravelXM;
        public float horizontalSpanM, heightSpanM, laneGapM, meanLaneGapAtStartM, meanLaneGapAtSampleM;
        public int movingInsects, animatedWings;
        public string screenshot;
        public int goldPixels;
    }

    public static (Transform[] bodies, Transform[] wings) Bind(GameObject model, int expectedCount)
    {
        var hierarchy = model.GetComponentsInChildren<Transform>(true).ToLookup(node => node.name);
        var root = hierarchy["GoldInsectSwarm"].Single();
        var count = root.childCount;
        Require(count == expectedCount, $"个体数为 {count}，应为 {expectedCount}");
        var names = Enumerable.Range(1, count).Select(index => $"Insect_{index:000}").ToArray();
        var bodies = names.Select(name => hierarchy[name].Single()).ToArray();
        var wings = names.SelectMany(name => new[] { hierarchy[name + "_WingL"].Single(), hierarchy[name + "_WingR"].Single() }).ToArray();
        for (int i = 0; i < bodies.Length; i++)
            Require(bodies[i].parent == root && wings[2 * i].parent == bodies[i] && wings[2 * i + 1].parent == bodies[i], "翼与虫身层级不一致");
        return (bodies, wings);
    }

    public static void Require(bool ok, string message)
    {
        if (!ok)
            throw new InvalidOperationException(message);
    }

    static float MeanLaneGap(Vector3[] points)
    {
        var centers = Enumerable.Range(0, 3).Select(lane =>
            points.Where((point, index) => index % 3 == lane).Aggregate(Vector3.zero, (sum, point) => sum + point) / (points.Length / 3)).ToArray();
        return (Vector3.Distance(centers[0], centers[1]) + Vector3.Distance(centers[1], centers[2])
            + Vector3.Distance(centers[0], centers[2])) / 3;
    }

    public static MotionCheck Measure(GameObject model, Transform[] bodies, Transform[] wings, AnimationClip clip, GoldSwarmInputs.Motion motion)
    {
        clip.SampleAnimation(model, 0);
        var start = bodies.Select(body => body.localPosition).ToArray();
        var wingStart = wings.Select(wing => wing.localRotation).ToArray();
        clip.SampleAnimation(model, motion.time);
        var sample = bodies.Select(body => body.localPosition).ToArray();
        var movement = start.Zip(sample, Vector3.Distance).ToArray();
        // 翼拍错相且掠过检查点恰逢完整周期，合并后两帧的采样。
        clip.SampleAnimation(model, motion.time + 1f / 24f);
        var firstWingTravel = wings.Zip(wingStart, (wing, rotation) => Quaternion.Angle(wing.localRotation, rotation)).ToArray();
        clip.SampleAnimation(model, motion.time + 2f / 24f);
        var animatedWings = Enumerable.Range(0, wings.Length).Count(i =>
            Mathf.Max(firstWingTravel[i], Quaternion.Angle(wings[i].localRotation, wingStart[i])) >= 2);
        var measure = new MotionCheck
        {
            name = motion.name,
            sampleSeconds = motion.time,
            horizontalSpanM = sample.Max(p => p.x) - sample.Min(p => p.x),
            heightSpanM = sample.Max(p => p.y) - sample.Min(p => p.y),
            meanTravelM = movement.Average(),
            movingInsects = movement.Count(value => value >= .2f),
            animatedWings = animatedWings,
            maxDccErrorM = Enumerable.Range(0, bodies.Length).Max(i => Mathf.Max(Vector3.Distance(start[i], motion.agents[i].start),
                Vector3.Distance(sample[i], motion.agents[i].sample))),
            meanSignedTravelXM = sample.Zip(start, (current, before) => current.x - before.x).Average(),
            meanLaneGapAtStartM = MeanLaneGap(start),
            meanLaneGapAtSampleM = MeanLaneGap(sample),
        };
        clip.SampleAnimation(model, clip.length);
        measure.maxLoopSeamM = bodies.Zip(start, (body, point) => Vector3.Distance(body.localPosition, point)).Max();
        measure.maxWingLoopDegrees = wings.Zip(wingStart, (wing, rotation) => Quaternion.Angle(wing.localRotation, rotation)).Max();
        Require(measure.maxDccErrorM <= .001f && measure.maxLoopSeamM <= .001f && measure.maxWingLoopDegrees < .1f,
            $"{motion.name} 回读偏差 {measure.maxDccErrorM} 米，循环接缝 {measure.maxLoopSeamM} 米和 {measure.maxWingLoopDegrees} 度");
        Require(measure.movingInsects == bodies.Length && measure.animatedWings == wings.Length,
            $"{motion.name} 个体运动或翼拍不足（{measure.movingInsects} 虫，{measure.animatedWings} 翼）");
        if (motion.name == "gather")
            Require(measure.meanLaneGapAtSampleM < .6f * measure.meanLaneGapAtStartM && measure.horizontalSpanM > 3.4f && measure.heightSpanM > 1,
                $"汇聚轴或双翼宽度不足：{measure.meanLaneGapAtStartM:F2} -> {measure.meanLaneGapAtSampleM:F2} 米，水平宽 {measure.horizontalSpanM:F2} 米");
        else
        {
            var laneHeights = Enumerable.Range(0, 3).Select(lane => sample.Where((point, index) => index % 3 == lane).Average(point => point.y)).ToArray();
            measure.laneGapM = Mathf.Min(laneHeights[1] - laneHeights[0], laneHeights[2] - laneHeights[1]);
            Require(measure.meanSignedTravelXM < -4 && measure.laneGapM > .75f,
                $"三束并行轴或方向错误：最小垂直间距 {measure.laneGapM:F2} 米，横移 {measure.meanSignedTravelXM:F2} 米");
        }
        return measure;
    }
}

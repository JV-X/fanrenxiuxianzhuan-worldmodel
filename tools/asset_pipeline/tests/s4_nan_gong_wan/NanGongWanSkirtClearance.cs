using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

// 根据本帧靴裤的实际体积调整裙腔。裙腰以上仍由原蒙皮完整驱动。
public sealed class NanGongWanSkirtClearance : IDisposable
{
    public const string DressName = "NanGongWan_HD35";
    public const string BootPrefix = "NanGongWan_Boot_";
    public const string LeggingPrefix = "NanGongWan_Legging_";
    const int Rows = 41;
    const int Columns = 56;
    const float Bottom = .048f;
    const float Top = .846f;
    const float Interval = (Top - Bottom) / (Rows - 1);
    static readonly (float y, float width, float depth, float center)[] SkirtProfile =
    {
        (.048f, .201f, .158f, .014f), (.095f, .274f, .175f, .018f),
        (.22f, .273f, .164f, .025f), (.36f, .235f, .147f, .026f),
        (.52f, .209f, .136f, .031f), (.66f, .176f, .127f, .036f),
        (.76f, .153f, .118f, .038f), (.846f, .139f, .101f, .037f),
    };
    readonly SkinnedMeshRenderer source;
    readonly SkinnedMeshRenderer[] legs;
    readonly Transform waist;
    readonly Transform leftKnee, rightKnee, leftHeel, rightHeel;
    readonly Matrix4x4 waistRest;
    readonly Mesh pose = new();
    readonly Mesh display;
    readonly GameObject visible;
    readonly List<Vector3> vertices = new();
    readonly List<Vector3> normals = new();
    readonly List<Vector3> poseNormals = new();
    readonly List<Vector4> tangents = new();
    readonly List<Vector3> legVertices = new();
    readonly List<Vector3> legSamples = new();
    readonly List<float> pressure = new();
    readonly bool[] skirtPoints;
    readonly Vector3[] rest;
    readonly Vector3[] previousWorld;
    Vector3 previousSide;
    float fallSeconds;
    readonly float[,] raw = new float[Rows, Columns];
    readonly float[,] field = new float[Rows, Columns];
    readonly float[,] spread = new float[Rows, Columns];
    readonly float[] heights = new float[Rows];
    public float RiseM { get; private set; }
    public float MaxMoveM { get; private set; }
    public float FallFrameMotionM { get; private set; }
    public Mesh Visible => visible.activeSelf ? display : null;

    public NanGongWanSkirtClearance(Transform actor, Animator animator, SkinnedMeshRenderer[] parts)
    {
        waist = animator.GetBoneTransform(HumanBodyBones.Hips);
        leftKnee = animator.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
        rightKnee = animator.GetBoneTransform(HumanBodyBones.RightLowerLeg);
        leftHeel = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
        rightHeel = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        waistRest = actor.worldToLocalMatrix * waist.localToWorldMatrix;
        source = parts.Single(part => part.name == DressName);
        legs = parts.Where(part => part.name.StartsWith(BootPrefix, StringComparison.Ordinal) ||
            part.name.StartsWith(LeggingPrefix, StringComparison.Ordinal)).ToArray();
        if (legs.Length != 4) throw new ArgumentException("缺少成对靴裤。", nameof(parts));
        source.BakeMesh(pose);
        var toActor = actor.worldToLocalMatrix * source.localToWorldMatrix;
        rest = pose.vertices.Select(toActor.MultiplyPoint3x4).ToArray();
        previousWorld = new Vector3[rest.Length];
        skirtPoints = rest.Select(point => point.y < Top &&
            (point.y < .69f || Mathf.Abs(point.x) < .175f)).ToArray();
        display = Object.Instantiate(source.sharedMesh);
        display.MarkDynamic();
        visible = new GameObject("NanGongWan visible skirt");
        visible.transform.SetParent(source.transform, false);
        visible.AddComponent<MeshFilter>().sharedMesh = display;
        visible.AddComponent<MeshRenderer>().sharedMaterials = source.sharedMaterials;
        visible.SetActive(false);
    }

    static Vector3 Shape(float height)
    {
        int index = 0;
        while (index < SkirtProfile.Length - 2 && height > SkirtProfile[index + 1].y)
            index++;
        var lower = SkirtProfile[index];
        var upper = SkirtProfile[index + 1];
        return Vector3.Lerp(new Vector3(lower.width, lower.depth, lower.center),
            new Vector3(upper.width, upper.depth, upper.center), Mathf.InverseLerp(lower.y, upper.y, height));
    }

    static (float radius, float angle) Polar(Vector3 point, Vector3 shape)
    {
        var u = point.x / shape.x;
        var v = (point.z - shape.z) / shape.y;
        return (Mathf.Sqrt(u * u + v * v), Mathf.Atan2(u, v));
    }

    static float Column(float angle) => Mathf.Repeat(angle / (Mathf.PI * 2), 1f) * Columns;

    static float Falloff(float low, float high, float value) =>
        1 - Mathf.SmoothStep(0, 1, Mathf.InverseLerp(low, high, value));

    float OldHeight(float newHeight)
    {
        var lower = 0;
        var upper = Rows - 1;
        while (upper - lower > 1)
        {
            var middle = (lower + upper) / 2;
            if (heights[middle] < newHeight) lower = middle;
            else upper = middle;
        }
        return Bottom + (lower + Mathf.InverseLerp(heights[lower], heights[upper], newHeight)) * Interval;
    }

    public void Apply(float floorY)
    {
        fallSeconds = FallFrameMotionM = 0;
        var waistSpace = waistRest * waist.worldToLocalMatrix;
        legSamples.Clear();
        pressure.Clear();
        foreach (var leg in legs)
        {
            leg.BakeMesh(pose);
            pose.GetVertices(legVertices);
            var toActor = waistSpace * leg.localToWorldMatrix;
            foreach (var vertex in legVertices)
            {
                var point = toActor.MultiplyPoint3x4(vertex);
                if (point.y < Bottom || point.y > Top) continue;
                legSamples.Add(point);
                pressure.Add(Mathf.Max(0, Polar(point, Shape(point.y)).radius - .80f));
            }
        }
        pressure.Sort();
        RiseM = pressure.Count == 0 ? 0 :
            Mathf.Min(.064f, .072f * pressure[Mathf.FloorToInt((pressure.Count - 1) * .94f)]);
        for (var row = 0; row < Rows; row++)
        {
            var height = Bottom + row * Interval;
            heights[row] = height + RiseM * Falloff(Bottom, Top, height);
        }

        Array.Clear(raw, 0, raw.Length);
        foreach (var point in legSamples)
        {
            if (point.y < heights[0] - .010f) continue;
            var height = OldHeight(point.y);
            var shape = Shape(height);
            var (radius, angle) = Polar(point, shape);
            var required = Mathf.Max(0, radius - .77f + .019f / Mathf.Min(shape.x, shape.y));
            var row = Mathf.Clamp(Mathf.RoundToInt((height - Bottom) / Interval), 0, Rows - 1);
            var col = Mathf.RoundToInt(Column(angle)) % Columns;
            raw[row, col] = Mathf.Max(required, raw[row, col]);
        }

        Array.Clear(spread, 0, spread.Length);
        Array.Clear(field, 0, field.Length);
        for (var row = 0; row < Rows; row++)
        for (var col = 0; col < Columns; col++)
        {
            if (raw[row, col] <= 0) continue;
            for (var offset = -12; offset <= 12; offset++)
            {
                var next = (col + offset + Columns) % Columns;
                var strength = Mathf.Exp(-.5f * offset * offset / (5.4f * 5.4f));
                spread[row, next] = Mathf.Max(spread[row, next], raw[row, col] * strength);
            }
        }
        for (var row = 0; row < Rows; row++)
        for (var col = 0; col < Columns; col++)
        {
            if (spread[row, col] <= 0) continue;
            for (var neighbor = Mathf.Max(0, row - 7); neighbor <= Mathf.Min(Rows - 1, row + 7); neighbor++)
            {
                var distance = row - neighbor;
                var strength = Mathf.Exp(-.5f * distance * distance / (3.4f * 3.4f));
                field[neighbor, col] = Mathf.Max(field[neighbor, col], spread[row, col] * strength);
            }
        }
        source.BakeMesh(pose);
        pose.GetVertices(vertices);
        var toWaist = waistSpace * source.localToWorldMatrix;
        var fromWaist = toWaist.inverse;
        var localToWorld = source.localToWorldMatrix;
        var worldToLocal = localToWorld.inverse;
        MaxMoveM = 0;
        for (var index = 0; index < vertices.Count; index++)
        {
            if (!skirtPoints[index]) continue;
            var point = rest[index];
            var shape = Shape(point.y);
            var (radius, angle) = Polar(point, shape);
            var radial = Mathf.Clamp((point.y - Bottom) / Interval, 0, Rows - 1.0001f);
            var azimuth = Column(angle);
            var row = Mathf.FloorToInt(radial);
            var col = Mathf.FloorToInt(azimuth) % Columns;
            var next = (col + 1) % Columns;
            var fraction = azimuth - Mathf.Floor(azimuth);
            var amount = Mathf.Lerp(Mathf.Lerp(field[row, col], field[row, next], fraction),
                Mathf.Lerp(field[row + 1, col], field[row + 1, next], fraction), radial - row);
            var radialWeight = amount * Falloff(.64f, Top, point.y) / Mathf.Max(.68f, radius);
            var outward = Vector3.ClampMagnitude(new Vector3(point.x, 0, point.z - shape.z) * radialWeight, .26f);
            var target = point + outward + Vector3.up * (RiseM * Falloff(Bottom, Top, point.y));
            var baked = toWaist.MultiplyPoint3x4(vertices[index]);
            var corrected = Vector3.Lerp(baked, target, Falloff(.65f, Top, point.y));
            var world = localToWorld.MultiplyPoint3x4(fromWaist.MultiplyPoint3x4(corrected));
            world.y = Mathf.Max(floorY + .001f, world.y);
            var result = worldToLocal.MultiplyPoint3x4(world);
            MaxMoveM = Mathf.Max(MaxMoveM, Vector3.Distance(vertices[index], result));
            vertices[index] = result;
        }
        Show();
    }

    public void ApplyFall(float floorY, float dt)
    {
        var toWorld = source.localToWorldMatrix;
        var toLocal = toWorld.inverse;
        if (fallSeconds == 0)
        {
            display.GetVertices(vertices);
            for (var index = 0; index < vertices.Count; index++)
                previousWorld[index] = toWorld.MultiplyPoint3x4(vertices[index]);
        }
        fallSeconds += dt;
        source.BakeMesh(pose);
        pose.GetVertices(vertices);
        var knee = (leftKnee.position + rightKnee.position) * .5f;
        var heel = (leftHeel.position + rightHeel.position) * .5f;
        var rigRoot = waist.localToWorldMatrix * waistRest.inverse;
        var down = (heel - waist.position).normalized;
        var side = Vector3.ProjectOnPlane(rigRoot.MultiplyVector(Vector3.right), down).normalized;
        var flat = Falloff(.21f, .78f, Mathf.Abs(Vector3.Dot(down, Vector3.up)));
        var groundSide = Vector3.Cross(Vector3.up, down).normalized;
        if (Vector3.Dot(groundSide, side) < 0) groundSide = -groundSide;
        side = Vector3.Slerp(side, groundSide, flat).normalized;
        var lastSide = Vector3.ProjectOnPlane(previousSide, down).normalized;
        if (lastSide.sqrMagnitude > .5f)
            side = Vector3.RotateTowards(lastSide, side, dt * 7f, 0f).normalized;
        previousSide = side;
        var forward = Vector3.Cross(down, side).normalized;
        var drapeWeight = 1 - Falloff(.055f, .38f, fallSeconds);
        var kneeWidth = rightKnee.position - leftKnee.position;
        var heelWidth = rightHeel.position - leftHeel.position;
        var clearance = floorY + .003f;
        RiseM = MaxMoveM = FallFrameMotionM = 0;
        for (var index = 0; index < vertices.Count; index++)
        {
            var baked = toWorld.MultiplyPoint3x4(vertices[index]);
            var target = baked;
            if (skirtPoints[index])
            {
                var restPoint = rest[index];
                var phase = Mathf.InverseLerp(.883f, .079f, restPoint.y);
                var free = 1 - Falloff(.02f, .33f, phase);
                var overThigh = Mathf.InverseLerp(0, .50f, phase);
                var overShin = Mathf.InverseLerp(.50f, 1f, phase);
                var center = phase < .50f
                    ? Vector3.Lerp(waist.position + down * .062f, knee, overThigh)
                    : Vector3.Lerp(knee, heel + down * .035f, overShin);
                var separation = phase < .50f
                    ? Vector3.Lerp(side * .16f, kneeWidth, overThigh)
                    : Vector3.Lerp(kneeWidth, heelWidth, overShin);
                var profile = Shape(restPoint.y);
                var width = Mathf.Max(profile.x, Mathf.Abs(Vector3.Dot(side, separation)) * .5f + .078f);
                var depth = Mathf.Max(profile.y * Mathf.Lerp(1, .42f, flat),
                    Mathf.Abs(Vector3.Dot(forward, separation)) * .5f + .054f);
                var around = (restPoint.z - profile.z) * depth / profile.y;
                var settled = center + side * (restPoint.x * width / profile.x) - forward * around;
                var upward = Mathf.Clamp01(-forward.y * around / Mathf.Max(.001f, depth));
                var top = center.y + Mathf.Abs(separation.y) * .5f + Mathf.Lerp(.081f, .038f, phase);
                settled.y = Mathf.Lerp(settled.y, Mathf.Max(top, settled.y), free * flat * upward);
                var requested = Vector3.Lerp(baked, settled, drapeWeight * free);
                target = Vector3.MoveTowards(previousWorld[index], requested, Mathf.Min(.125f, dt * 3.45f));
            }
            target.y = Mathf.Max(target.y, clearance);
            MaxMoveM = Mathf.Max(MaxMoveM, Vector3.Distance(target, baked));
            if (skirtPoints[index])
                FallFrameMotionM = Mathf.Max(FallFrameMotionM, Vector3.Distance(target, previousWorld[index]));
            previousWorld[index] = target;
            vertices[index] = toLocal.MultiplyPoint3x4(target);
        }
        Show();
    }

    void Show()
    {
        display.SetVertices(vertices);
        // 使用着色时长裙变形的法线，保留全身其余部位的烘焙法线。
        display.RecalculateNormals();
        display.GetNormals(normals);
        pose.GetNormals(poseNormals);
        for (var i = 0; i < normals.Count; i++)
            if (!skirtPoints[i]) normals[i] = poseNormals[i];
        display.SetNormals(normals);
        pose.GetTangents(tangents);
        if (tangents.Count == vertices.Count) display.SetTangents(tangents);
        display.RecalculateBounds();
        source.enabled = false;
        visible.SetActive(true);
    }

    public void Restore()
    {
        RiseM = MaxMoveM = 0;
        fallSeconds = FallFrameMotionM = 0;
        previousSide = Vector3.zero;
        visible.SetActive(false);
        source.enabled = true;
    }

    public void Dispose()
    {
        Restore();
        Object.Destroy(visible);
        Object.Destroy(display);
        Object.Destroy(pose);
    }
}

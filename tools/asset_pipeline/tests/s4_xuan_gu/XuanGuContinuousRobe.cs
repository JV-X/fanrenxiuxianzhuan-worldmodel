using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

/// <summary>用同一个连续袍面包住玄骨的双腿，倒地时让腰下袍面沿膝脚铺放。</summary>
internal sealed class XuanGuContinuousRobe : IDisposable
{
    const int Rows = 32;
    const int Sectors = 64;
    const float Bottom = .192f;
    const float Top = 1.08f;
    const float Center = -.011f;
    const float Tau = 2f * Mathf.PI;

    readonly Transform[] legs;
    readonly Transform hips;
    readonly SkinnedMeshRenderer cloth, trousers;
    readonly Matrix4x4 restToHip, restToMesh;
    readonly Mesh original, output, bakedTrousers = new();
    readonly int[] trouserTriangles;
    readonly Vector3[] pattern, changed;
    readonly float[] outerRadius;
    readonly List<Vector3> samples = new();
    readonly float[,] radius = new float[Rows, Sectors];
    readonly float[,] spread = new float[Rows, Sectors];

    public float MaximumDisplacementM { get; private set; }
    public float MinimumDrapedHeightM { get; private set; }
    public int CorrectedVertices { get; private set; }

    public XuanGuContinuousRobe(Transform facing, Transform[] legs, SkinnedMeshRenderer[] skins)
    {
        this.legs = legs;
        hips = legs[0];
        cloth = skins.Single(skin => skin.name == "XuanGu_ContinuousRobe");
        trousers = skins.Single(skin => skin.name == "XuanGu_02");
        original = cloth.sharedMesh;
        restToHip = hips.worldToLocalMatrix * facing.localToWorldMatrix;
        var meshToRest = facing.worldToLocalMatrix * cloth.localToWorldMatrix;
        restToMesh = meshToRest.inverse;
        pattern = original.vertices.Select(point => meshToRest.MultiplyPoint3x4(point)).ToArray();
        if (pattern.Min(point => point.y) < .14f || pattern.Max(point => point.y) < 1.10f)
            throw new InvalidOperationException("玄骨连续下摆和原点的坐标系不一致。");
        var hipIndex = Array.IndexOf(cloth.bones, hips);
        if (hipIndex < 0 || original.boneWeights.Any(weight => weight.boneIndex0 != hipIndex || weight.weight0 < .9999f))
            throw new InvalidOperationException("玄骨连续下摆须完整绑定腰骨。");
        trouserTriangles = trousers.sharedMesh.triangles;
        var outer = new Dictionary<(int, int), float>();
        foreach (var point in pattern)
        {
            var key = Section(point);
            float radial = Radial(point);
            if (!outer.TryGetValue(key, out float value) || radial > value)
                outer[key] = radial;
        }
        outerRadius = pattern.Select(point => outer[Section(point)]).ToArray();
        changed = new Vector3[pattern.Length];
        output = Object.Instantiate(original);
        output.MarkDynamic();
        cloth.sharedMesh = output;
    }

    public void Apply(float floor, bool falling, float jumpTime)
    {
        var restToWorld = hips.localToWorldMatrix * restToHip;
        var worldToRest = restToWorld.inverse;
        PrepareClearance(worldToRest);
        var knees = (legs[2].position + legs[6].position) * .5f;
        var heels = (legs[3].position + legs[7].position) * .5f;
        var along = Vector3.ProjectOnPlane(heels - hips.position, Vector3.up);
        var weakness = 1f - Smooth(.25f, .57f, hips.position.y - floor);
        var lay = falling ? weakness * Smooth(.09f, .31f, along.magnitude) : 0f;
        var alongFloor = along.normalized;
        var across = Vector3.Cross(Vector3.up, alongFloor);
        if (Vector3.Dot(across, restToWorld.MultiplyVector(Vector3.right)) < 0f)
            across = -across;
        var nearbyKnees = legs[6].position - legs[2].position;
        var nearbyHeels = legs[7].position - legs[3].position;
        float lift = Smooth(0f, .10f, jumpTime) * (1f - Smooth(.62f, 1.10f, jumpTime));
        MaximumDisplacementM = 0f;
        MinimumDrapedHeightM = float.PositiveInfinity;
        CorrectedVertices = 0;
        for (int i = 0; i < pattern.Length; i++)
        {
            var rest = pattern[i];
            float height = rest.y;
            float radiusInPattern = Radial(rest);
            // 内返与外袍共享同一净空，保留衣料自身厚度。
            float referenceRadius = outerRadius[i];
            float pressure = Mathf.Max(0f, RequiredRadius(rest) - referenceRadius);
            float rise = falling ? 0f : .075f * Smooth(.04f, .23f, pressure) * (1f - Smooth(.24f, .57f, height));
            if (lift > 0f)
            {
                float jumpRise = .116f * (1f - Smooth(.23f, .63f, height));
                rise = Mathf.Lerp(rise, jumpRise, lift);
                // 按抬起后的实际高度寻找裤腿外缘，避免旧高度重复撑出鼓包。
                var raised = new Vector3(rest.x, height + rise, rest.z);
                float raisedPressure = Mathf.Max(0f, RequiredRadius(raised) - referenceRadius);
                pressure = Mathf.Lerp(pressure, raisedPressure, lift);
            }
            float room = Mathf.Min(pressure, .35f);
            float waist = 1f - Smooth(.94f, 1.12f, height);
            float scale = 1f + waist * room / Mathf.Max(.035f, radiusInPattern);
            var reshaped = new Vector3(rest.x * scale, height + rise, Center + (rest.z - Center) * scale);
            var world = restToWorld.MultiplyPoint3x4(reshaped);
            if (falling)
            {
                float step = Mathf.InverseLerp(1.092f, .211f, height);
                bool aboveKnee = step < .56f;
                float mix = aboveKnee ? step / .56f : (step - .56f) / .44f;
                var thighLine = Vector3.Lerp(hips.position, knees, step);
                var calfLine = Vector3.Lerp(knees, heels, step);
                var area = Vector3.Lerp(thighLine, calfLine, step);
                var gap = aboveKnee ? Vector3.Lerp(across * .17f, nearbyKnees, mix) :
                    Vector3.Lerp(nearbyKnees, nearbyHeels, mix);
                float lateralGap = .5f * Mathf.Abs(Vector3.Dot(gap, across));
                float bootMargin = Mathf.Lerp(.12f, .077f, step);
                float width = Mathf.Max(lateralGap + bootMargin, Mathf.Lerp(.155f, .24f, step));
                float cover = area.y + .5f * Mathf.Abs(gap.y) + Mathf.Lerp(.15f, .074f, step);
                float outerLow = floor + .008f;
                float halfHeight = .5f * (Mathf.Max(outerLow + .08f, cover) - outerLow);
                float denominator = Mathf.Max(.025f, referenceRadius);
                // 用原轮廓占比铺成一个有厚度的椭圆截面。内返在截面里面，与外袍不共面。
                float lateral = rest.x / denominator;
                float front = (rest.z - Center) / denominator;
                float thickness = denominator - radiusInPattern;
                var settled = area + across * (width * lateral) + alongFloor * (.045f * front);
                settled.y = outerLow + halfHeight * (1 + front) + .15f * thickness;
                float weight = lay * Smooth(.13f, .51f, step);
                world = Vector3.Lerp(world, settled, weight);
                // 地面约束从外层至内返带入原厚度，避免压到同一深度。
                world.y = Mathf.Max(floor + .004f + .60f * thickness, world.y);
                reshaped = worldToRest.MultiplyPoint3x4(world);
            }
            float delta = Vector3.Distance(rest, reshaped);
            MaximumDisplacementM = Mathf.Max(MaximumDisplacementM, delta);
            MinimumDrapedHeightM = Mathf.Min(MinimumDrapedHeightM, world.y - floor);
            if (delta > .001f)
                CorrectedVertices++;
            changed[i] = restToMesh.MultiplyPoint3x4(reshaped);
        }
        output.SetVertices(changed);
        if (CorrectedVertices > 0) output.RecalculateNormals();
        else output.SetNormals(original.normals);
        output.RecalculateBounds();
    }

    static (int, int) Section(Vector3 point) =>
        (Mathf.RoundToInt(point.y * 1000f), Mathf.RoundToInt(Sector(point) * 100f) % (Sectors * 100));

    void PrepareClearance(Matrix4x4 worldToRest)
    {
        trousers.BakeMesh(bakedTrousers);
        bakedTrousers.GetVertices(samples);
        var toRest = worldToRest * trousers.localToWorldMatrix;
        for (int i = 0; i < samples.Count; i++)
            samples[i] = toRest.MultiplyPoint3x4(samples[i]);
        Array.Clear(radius, 0, radius.Length);
        foreach (var point in samples)
            Accumulate(point);
        for (int i = 0; i < trouserTriangles.Length; i += 3)
            Accumulate((samples[trouserTriangles[i]] + samples[trouserTriangles[i + 1]] +
                        samples[trouserTriangles[i + 2]]) / 3f);
        for (int row = 0; row < Rows; row++)
        for (int col = 0; col < Sectors; col++)
        {
            float sum = 0f;
            for (int dy = -2; dy <= 2; dy++)
            for (int da = -2; da <= 2; da++)
                sum += radius[Mathf.Clamp(row + dy, 0, Rows - 1), (col + da + Sectors) % Sectors];
            spread[row, col] = .70f * radius[row, col] + .30f * sum / 25f;
        }
    }

    void Accumulate(Vector3 point)
    {
        float level = (point.y - Bottom) / (Top - Bottom) * (Rows - 1);
        if (level < -2f || level >= Rows + 1f) return;
        float reach = Radial(point);
        float angle = Sector(point);
        int middle = Mathf.RoundToInt(level);
        int aim = Mathf.RoundToInt(angle);
        for (int dy = -4; dy <= 4; dy++)
        {
            int row = middle + dy;
            if (row < 0 || row >= Rows) continue;
            float rowDistance = row - level;
            for (int da = -6; da <= 6; da++)
            {
                int col = (aim + da + Sectors) % Sectors;
                float angularDistance = (aim + da - angle) * .68f;
                float margin = .039f - .020f * Mathf.Sqrt(rowDistance * rowDistance + angularDistance * angularDistance);
                radius[row, col] = Mathf.Max(radius[row, col], reach + margin);
            }
        }
    }

    float RequiredRadius(Vector3 point)
    {
        float height = Mathf.Clamp((point.y - Bottom) / (Top - Bottom) * (Rows - 1), 0f, Rows - 1.00001f);
        float azimuth = Sector(point);
        int row = Mathf.FloorToInt(height);
        int col = Mathf.Min(Mathf.FloorToInt(azimuth), Sectors - 1);
        int right = (col + 1) % Sectors;
        return Mathf.Lerp(Mathf.Lerp(spread[row, col], spread[row, right], azimuth - col),
            Mathf.Lerp(spread[row + 1, col], spread[row + 1, right], azimuth - col), height - row);
    }

    static float Sector(Vector3 point) => Mathf.Repeat(Mathf.Atan2(point.x, point.z - Center) / Tau, 1f) * Sectors;
    static float Radial(Vector3 point) => new Vector2(point.x, point.z - Center).magnitude;
    static float Smooth(float a, float b, float value) => Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(a, b, value));

    public void Restore()
    {
        output.SetVertices(original.vertices);
        output.SetNormals(original.normals);
        output.bounds = original.bounds;
    }

    public void Dispose()
    {
        if (cloth) cloth.sharedMesh = original;
        Object.Destroy(output);
        Object.Destroy(bakedTrousers);
    }
}

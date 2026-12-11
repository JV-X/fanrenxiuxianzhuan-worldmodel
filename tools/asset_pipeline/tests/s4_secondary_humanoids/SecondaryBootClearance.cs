using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

internal sealed class SecondaryBootClearance : IDisposable
{
    const float MinY = .23f;
    const float MaxY = 1.15f;
    const float MinX = -.54f;
    const float MaxX = .54f;
    const int Columns = 28;
    const int Rows = 28;
    const float FrontMarginM = .018f;
    readonly Transform facing;
    readonly SkinnedMeshRenderer gown;
    readonly SkinnedMeshRenderer boots;
    readonly int[] dressTriangles;
    readonly float[] trouserMask;
    readonly Mesh baked = new();
    readonly Mesh appearance;
    readonly GameObject display;
    readonly List<Vector3> dressPoints = new();
    readonly List<Vector3> bootPoints = new();
    readonly List<int>[] bins = new List<int>[Columns * Rows];
    public int CorrectedVertices { get; private set; }
    public float MaxCorrectionM { get; private set; }

    public SecondaryBootClearance(Transform facing, SkinnedMeshRenderer gown, SkinnedMeshRenderer boots)
    {
        this.facing = facing;
        this.gown = gown;
        this.boots = boots;
        dressTriangles = gown.sharedMesh.triangles;
        var pattern = facing.worldToLocalMatrix * boots.localToWorldMatrix;
        var points = boots.sharedMesh.vertices;
        trouserMask = new float[points.Length];
        for (int vertex = 0; vertex < points.Length; vertex++)
        {
            float height = pattern.MultiplyPoint3x4(points[vertex]).y;
            trouserMask[vertex] = Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.306f, .550f, height));
        }
        for (int index = 0; index < bins.Length; index++) bins[index] = new List<int>();
        appearance = Object.Instantiate(boots.sharedMesh);
        appearance.MarkDynamic();
        display = new GameObject(boots.name + " 前裙净空");
        display.transform.SetParent(boots.transform, false);
        display.AddComponent<MeshFilter>().sharedMesh = appearance;
        display.AddComponent<MeshRenderer>().sharedMaterials = boots.sharedMaterials;
        display.SetActive(false);
    }

    public void Apply()
    {
        CorrectedVertices = 0;
        MaxCorrectionM = 0f;
        gown.BakeMesh(baked);
        baked.GetVertices(dressPoints);
        var gownToFacing = facing.worldToLocalMatrix * gown.localToWorldMatrix;
        for (int index = 0; index < dressPoints.Count; index++)
            dressPoints[index] = gownToFacing.MultiplyPoint3x4(dressPoints[index]);
        BinDressTriangles();

        boots.BakeMesh(baked);
        baked.GetVertices(bootPoints);
        var toFacing = facing.worldToLocalMatrix * boots.localToWorldMatrix;
        var toBoots = toFacing.inverse;
        for (int index = 0; index < bootPoints.Count; index++)
        {
            float mask = trouserMask[index];
            if (mask == 0f) continue;
            var point = toFacing.MultiplyPoint3x4(bootPoints[index]);
            if (point.y < MinY || point.y > MaxY || point.x < MinX || point.x > MaxX) continue;
            float cloth = FrontAt(point);
            float amount = Mathf.Max(0f, point.z - cloth + FrontMarginM) * mask;
            if (amount <= .001f) continue;
            point.z -= amount;
            bootPoints[index] = toBoots.MultiplyPoint3x4(point);
            CorrectedVertices++;
            MaxCorrectionM = Mathf.Max(MaxCorrectionM, amount);
        }
        if (CorrectedVertices == 0)
        {
            Restore();
            return;
        }
        appearance.SetVertices(bootPoints);
        appearance.SetNormals(baked.normals);
        appearance.RecalculateBounds();
        boots.enabled = false;
        display.SetActive(true);
    }

    void BinDressTriangles()
    {
        foreach (var bin in bins) bin.Clear();
        for (int index = 0; index < dressTriangles.Length; index += 3)
        {
            var a = dressPoints[dressTriangles[index]];
            var b = dressPoints[dressTriangles[index + 1]];
            var c = dressPoints[dressTriangles[index + 2]];
            float high = Mathf.Max(a.y, Mathf.Max(b.y, c.y));
            float low = Mathf.Min(a.y, Mathf.Min(b.y, c.y));
            if (high < MinY || low > MaxY) continue;
            int fromX = Column(Mathf.Min(a.x, Mathf.Min(b.x, c.x)));
            int toX = Column(Mathf.Max(a.x, Mathf.Max(b.x, c.x)));
            for (int row = Row(low); row <= Row(high); row++)
                for (int col = fromX; col <= toX; col++)
                    bins[row * Columns + col].Add(index);
        }
    }

    float FrontAt(Vector3 point)
    {
        float farthest = float.PositiveInfinity;
        float front = float.NegativeInfinity;
        foreach (int index in bins[Row(point.y) * Columns + Column(point.x)])
        {
            var a = dressPoints[dressTriangles[index]];
            var b = dressPoints[dressTriangles[index + 1]] - a;
            var c = dressPoints[dressTriangles[index + 2]] - a;
            var delta = point - a;
            float determinant = b.x * c.y - b.y * c.x;
            if (Mathf.Abs(determinant) < 1e-7f) continue;
            float u = (delta.x * c.y - delta.y * c.x) / determinant;
            float v = (b.x * delta.y - b.y * delta.x) / determinant;
            if (u < 0f || v < 0f || u + v > 1f) continue;
            float depth = a.z + u * b.z + v * c.z;
            front = Mathf.Max(front, depth);
            farthest = Mathf.Min(farthest, depth);
        }
        return front - farthest >= .05f ? front : float.PositiveInfinity;
    }

    static int Column(float x) => Mathf.Min(Columns - 1, (int)(Columns * Mathf.InverseLerp(MinX, MaxX, x)));
    static int Row(float y) => Mathf.Min(Rows - 1, (int)(Rows * Mathf.InverseLerp(MinY, MaxY, y)));

    public bool ReplaceVisible(SkinnedMeshRenderer part, List<Vector3> points)
    {
        if (part != boots || !display.activeSelf) return false;
        appearance.GetVertices(points);
        return true;
    }

    public void SetDiagnosticVisibility(bool visible)
    {
        if (!boots.enabled) display.GetComponent<MeshRenderer>().enabled = visible;
    }

    public void Restore()
    {
        CorrectedVertices = 0;
        MaxCorrectionM = 0f;
        boots.enabled = true;
        display.SetActive(false);
    }

    public void Dispose()
    {
        Restore();
        Object.Destroy(display);
        Object.Destroy(appearance);
        Object.Destroy(baked);
    }
}

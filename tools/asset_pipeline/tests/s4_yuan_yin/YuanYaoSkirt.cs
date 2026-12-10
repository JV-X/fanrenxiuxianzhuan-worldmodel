using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

/// <summary>在布娃娃落地时，让长裙下摆跟随膝脚的落地方向。</summary>
public sealed class YuanYaoSkirt : IDisposable
{
    readonly SkinnedMeshRenderer source;
    readonly GameObject visible;
    readonly Mesh posed = new();
    readonly List<Vector3> vertices = new();
    readonly float[] lowerSkirtWeight;

    public SkinnedMeshRenderer Source => source;
    public Mesh PosedMesh { get; }
    public bool Draped => visible.activeSelf;

    public YuanYaoSkirt(Transform rig, SkinnedMeshRenderer source)
    {
        this.source = source;
        source.BakeMesh(posed);
        var referenceFrame = rig.worldToLocalMatrix * source.localToWorldMatrix;
        lowerSkirtWeight = posed.vertices.Select(point =>
        {
            float height = referenceFrame.MultiplyPoint3x4(point).y;
            return 1f - Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(.29f, .93f, height));
        }).ToArray();

        PosedMesh = Object.Instantiate(source.sharedMesh);
        PosedMesh.MarkDynamic();
        visible = new GameObject(source.name + " draped surface");
        visible.transform.SetParent(source.transform, false);
        visible.AddComponent<MeshFilter>().sharedMesh = PosedMesh;
        visible.AddComponent<MeshRenderer>().sharedMaterials = source.sharedMaterials;
        Restore();
    }

    public void Apply(FallSkirtPose drape)
    {
        source.BakeMesh(posed);
        posed.GetVertices(vertices);
        var toWorld = source.localToWorldMatrix;
        var fromWorld = toWorld.inverse;
        for (int i = 0; i < vertices.Count; i++)
        {
            float weight = lowerSkirtWeight[i];
            if (weight <= 0) continue;
            var world = toWorld.MultiplyPoint3x4(vertices[i]);
            vertices[i] = fromWorld.MultiplyPoint3x4(drape.Apply(world, weight));
        }
        PosedMesh.SetVertices(vertices);
        PosedMesh.RecalculateNormals();
        PosedMesh.RecalculateBounds();
        source.enabled = false;
        visible.SetActive(true);
    }

    public void Restore()
    {
        source.enabled = true;
        visible.SetActive(false);
    }

    public void Dispose()
    {
        Restore();
        Object.Destroy(visible);
        Object.Destroy(PosedMesh);
        Object.Destroy(posed);
    }
}

public readonly struct FallSkirtPose
{
    readonly float pelvisY, hemY, groundHeight, settled;

    public FallSkirtPose(float pelvisY, float feetY, float groundHeight)
    {
        this.pelvisY = pelvisY;
        this.groundHeight = groundHeight;
        hemY = Mathf.Max(feetY + .075f, groundHeight + .10f);
        settled = 1f - Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(.23f, .65f, pelvisY - groundHeight));
    }

    public Vector3 Apply(Vector3 world, float weight)
    {
        var upper = Mathf.Lerp(pelvisY + .13f, hemY, weight);
        var fabric = settled * Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(0f, .55f, weight));
        world.y -= Mathf.Max(0f, world.y - upper) * (fabric * .92f);
        world.y = Mathf.Max(world.y, groundHeight + .006f * weight);
        return world;
    }
}

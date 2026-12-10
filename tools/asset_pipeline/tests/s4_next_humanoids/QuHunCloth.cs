using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

/// <summary>曲魂衣片的地面接触，仅在布娃娃开始后改动可见网格。</summary>
public sealed class QuHunCloth : IDisposable
{
    sealed class ClothPart
    {
        public SkinnedMeshRenderer source;
        public GameObject display;
        public Mesh rendered;
    }

    readonly ClothPart[] parts;
    readonly Mesh pose = new();
    readonly List<Vector3> vertices = new();

    public QuHunCloth(SkinnedMeshRenderer[] skins)
    {
        parts = skins.Where(part => part.name is "QuHun_Body" or "QuHun_InnerSkirt" or "QuHun_OuterApron" or "QuHun_BackDrape")
            .Select(part => new ClothPart { source = part }).ToArray();
        if (parts.Length != 4) throw new InvalidOperationException("曲魂缺少布面部件。");
    }

    public void ApplyFloor(float ground)
    {
        foreach (var part in parts)
        {
            part.source.BakeMesh(pose);
            pose.GetVertices(vertices);
            var toWorld = part.source.localToWorldMatrix;
            var fromWorld = toWorld.inverse;
            var changed = false;
            for (var index = 0; index < vertices.Count; index++)
            {
                var point = toWorld.MultiplyPoint3x4(vertices[index]);
                if (point.y >= ground) continue;
                changed = true;
                point.y = ground;
                vertices[index] = fromWorld.MultiplyPoint3x4(point);
            }
            if (!changed)
            {
                Restore(part);
                continue;
            }
            if (!part.display)
            {
                part.rendered = Object.Instantiate(part.source.sharedMesh);
                part.rendered.MarkDynamic();
                part.display = new GameObject(part.source.name + " floor contact");
                part.display.transform.SetParent(part.source.transform, false);
                part.display.AddComponent<MeshFilter>().sharedMesh = part.rendered;
                part.display.AddComponent<MeshRenderer>().sharedMaterials = part.source.sharedMaterials;
            }
            part.rendered.SetVertices(vertices);
            part.rendered.RecalculateNormals();
            part.rendered.RecalculateBounds();
            part.source.enabled = false;
            part.display.SetActive(true);
        }
    }

    public Mesh FindVisible(SkinnedMeshRenderer source)
    {
        foreach (var part in parts)
            if (part.source == source && part.display && part.display.activeSelf)
                return part.rendered;
        return null;
    }

    static void Restore(ClothPart part)
    {
        part.source.enabled = true;
        if (part.display) part.display.SetActive(false);
    }

    public void Restore()
    {
        foreach (var part in parts) Restore(part);
    }

    public void Dispose()
    {
        Restore();
        foreach (var part in parts)
        {
            if (part.display) Object.Destroy(part.display);
            if (part.rendered) Object.Destroy(part.rendered);
        }
        Object.Destroy(pose);
    }
}

using System;
using System.Collections.Generic;
using UnityEngine;
using Object = UnityEngine.Object;

/// <summary>按王蝉双腿及靴尖的当前外轮廓调整奔跑时的下袍，保留衣袖原蒙皮。</summary>
internal sealed class WangChanRobeFit : IDisposable
{
    static readonly float[] Heights = { .14f, .26f, .37f, .48f, .59f, .70f, .81f, .92f };
    readonly SkinnedMeshRenderer cloth, pants;
    readonly Transform hips, rig;
    readonly Matrix4x4 hipFromRest;
    readonly Mesh data, posed = new(), legMesh = new();
    readonly GameObject surface;
    readonly Vector3[] rest, restNormals, output, outputNormals;
    readonly float[] lowerRobe;
    readonly Vector4[] neutral = new Vector4[Heights.Length], fitted = new Vector4[Heights.Length];
    readonly List<int> trouserIndices = new();
    readonly List<Vector3> points = new(), clothPose = new(), legPose = new(), clothNormals = new();
    public Mesh Current => data;
    public SkinnedMeshRenderer Source => cloth;

    public WangChanRobeFit(Transform rig, Transform hips, SkinnedMeshRenderer cloth, SkinnedMeshRenderer pants)
    {
        this.cloth = cloth;
        this.pants = pants;
        this.hips = hips;
        this.rig = rig;
        hipFromRest = hips.worldToLocalMatrix * rig.localToWorldMatrix;
        cloth.BakeMesh(posed);
        rest = posed.vertices;
        var bindFrame = rig.worldToLocalMatrix * cloth.localToWorldMatrix;
        for (var i = 0; i < rest.Length; i++) rest[i] = bindFrame.MultiplyPoint3x4(rest[i]);
        restNormals = posed.normals;
        output = new Vector3[rest.Length];
        outputNormals = new Vector3[rest.Length];
        lowerRobe = new float[rest.Length];
        var bones = cloth.bones;
        var weights = cloth.sharedMesh.boneWeights;
        bool IsSleeve(int index) => bones[index].name.Contains("Arm") || bones[index].name.Contains("Sleeve") || bones[index].name.Contains("Hand");
        float Sleeves(BoneWeight weight) =>
            (IsSleeve(weight.boneIndex0) ? weight.weight0 : 0) + (IsSleeve(weight.boneIndex1) ? weight.weight1 : 0)
            + (IsSleeve(weight.boneIndex2) ? weight.weight2 : 0) + (IsSleeve(weight.boneIndex3) ? weight.weight3 : 0);
        for (int i = 0; i < rest.Length; i++)
        {
            restNormals[i] = bindFrame.MultiplyVector(restNormals[i]).normalized;
            var sleeve = 1 - Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.07f, .45f, Sleeves(weights[i])));
            lowerRobe[i] = sleeve * (1 - Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.78f, .94f, rest[i].y)));
        }
        for (int i = 0; i < Heights.Length; i++) neutral[i] = Fit(i, rest, false);
        pants.BakeMesh(legMesh);
        legMesh.GetVertices(legPose);
        var neutralLeg = rig.worldToLocalMatrix * pants.localToWorldMatrix;
        for (int i = 0; i < legPose.Count; i++)
        {
            var y = neutralLeg.MultiplyPoint3x4(legPose[i]).y;
            if (y > -.03f && y < .94f) trouserIndices.Add(i);
        }
        data = Object.Instantiate(cloth.sharedMesh);
        data.MarkDynamic();
        surface = new GameObject("Wang Chan moving robe");
        surface.transform.SetParent(cloth.transform, false);
        surface.AddComponent<MeshFilter>().sharedMesh = data;
        surface.AddComponent<MeshRenderer>().sharedMaterials = cloth.sharedMaterials;
        surface.SetActive(false);
    }

    public void Apply(float influence)
    {
        cloth.enabled = influence <= 0;
        surface.SetActive(influence > 0);
        if (influence <= 0) return;
        var frame = hips.localToWorldMatrix * hipFromRest;
        var fromWorld = frame.inverse;
        var toCloth = cloth.worldToLocalMatrix * frame;
        var toWorld = cloth.localToWorldMatrix;
        var toLocal = toWorld.inverse;
        pants.BakeMesh(legMesh);
        legMesh.GetVertices(legPose);
        points.Clear();
        var legToFrame = fromWorld * pants.localToWorldMatrix;
        foreach (var index in trouserIndices)
        {
            var point = legToFrame.MultiplyPoint3x4(legPose[index]);
            if (point.y > .15f) points.Add(point);
        }
        for (int i = 0; i < Heights.Length; i++) fitted[i] = Fit(i, points, true);
        cloth.BakeMesh(posed);
        posed.GetVertices(clothPose);
        posed.GetNormals(clothNormals);
        var hasFloor = Physics.Raycast(rig.position + Vector3.up, Vector3.down, out var floor, 2f, 1 << 8);
        for (int i = 0; i < rest.Length; i++)
        {
            var p = rest[i];
            var old = Sample(neutral, p.y);
            var target = Sample(fitted, p.y);
            var amount = influence * lowerRobe[i];
            var xScale = target.z / old.z;
            var zScale = target.w / old.w;
            var next = new Vector3(target.x + (p.x - old.x) * xScale, p.y,
                target.y + (p.z - old.y) * zScale);
            output[i] = Vector3.Lerp(clothPose[i], toCloth.MultiplyPoint3x4(next), amount);
            var world = toWorld.MultiplyPoint3x4(output[i]);
            if (amount > 0 && hasFloor && world.y < floor.point.y + .005f)
            {
                world.y = Mathf.Lerp(world.y, floor.point.y + .005f, amount);
                output[i] = toLocal.MultiplyPoint3x4(world);
            }
            var normal = restNormals[i];
            normal = toCloth.MultiplyVector(new Vector3(normal.x / xScale, normal.y, normal.z / zScale)).normalized;
            outputNormals[i] = Vector3.Lerp(clothNormals[i], normal, amount).normalized;
        }
        data.SetVertices(output);
        data.SetNormals(outputNormals);
        data.RecalculateBounds();
    }

    Vector4 Fit(int row, IReadOnlyList<Vector3> samples, bool posedFit)
    {
        var height = Heights[row];
        var old = neutral[row];
        var minX = posedFit ? old.x - old.z : float.PositiveInfinity;
        var maxX = posedFit ? old.x + old.z : float.NegativeInfinity;
        var minZ = posedFit ? old.y - old.w : float.PositiveInfinity;
        var maxZ = posedFit ? old.y + old.w : float.NegativeInfinity;
        var margin = posedFit ? .033f : 0;
        foreach (var p in samples)
        {
            if ((!posedFit && Mathf.Abs(p.x) > .34f) || Mathf.Abs(p.y - height) > (posedFit ? .12f : .07f)) continue;
            minX = Mathf.Min(minX, p.x - margin);
            maxX = Mathf.Max(maxX, p.x + margin);
            minZ = Mathf.Min(minZ, p.z - margin);
            maxZ = Mathf.Max(maxZ, p.z + margin);
        }
        var cx = (minX + maxX) * .5f;
        var cz = (minZ + maxZ) * .5f;
        var rx = Mathf.Max(.04f, (maxX - minX) * .5f);
        var rz = Mathf.Max(.04f, (maxZ - minZ) * .5f);
        var scale = 1f;
        if (posedFit)
        {
            foreach (var p in samples)
            {
                if (Mathf.Abs(p.y - height) > .12f) continue;
                var x = (Mathf.Abs(p.x - cx) + margin) / rx;
                var z = (Mathf.Abs(p.z - cz) + margin) / rz;
                scale = Mathf.Max(scale, Mathf.Sqrt(x * x + z * z));
            }
        }
        return new Vector4(cx, cz, rx * scale, rz * scale);
    }

    static Vector4 Sample(Vector4[] rows, float height)
    {
        var row = 0;
        while (row < Heights.Length - 2 && height > Heights[row + 1]) row++;
        return Vector4.Lerp(rows[row], rows[row + 1], Mathf.InverseLerp(Heights[row], Heights[row + 1], height));
    }

    public void Dispose()
    {
        cloth.enabled = true;
        Object.Destroy(surface);
        Object.Destroy(data);
        Object.Destroy(posed);
        Object.Destroy(legMesh);
    }
}

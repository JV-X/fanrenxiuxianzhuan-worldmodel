using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

/// <summary>按双腿当前轮廓撑起连续七段袍面，给赤脚与裙摆分别留出空间。</summary>
public sealed class YinYueSpiritRobe : IDisposable
{
    static readonly float[] Heights = { .070f, .102f, .184f, .335f, .505f, .700f, .927f };
    static readonly float[] Width = { .264f, .258f, .246f, .216f, .185f, .150f, .127f };
    static readonly float[] Depth = { .161f, .155f, .147f, .139f, .130f, .118f, .104f };
    static readonly float[] Centre = { -.021f, -.017f, -.011f, -.008f, -.008f, -.007f, .009f };
    const float Allowance = .030f;
    const float CalfSampleSpan = .125f;
    const float BareFootClearance = .075f;

    readonly Transform hips;
    readonly Matrix4x4 rigFromHipsRest, rigFromRobeRest;
    readonly SkinnedMeshRenderer source;
    readonly (SkinnedMeshRenderer mesh, bool shin)[] legParts;
    readonly Mesh skinPose = new(), shinPose = new();
    readonly List<Vector3> calf = new();
    readonly List<Vector3> shinVertices = new();
    readonly Vector3[] reference, result;
    readonly Vector4[] profiles = new Vector4[Heights.Length];
    readonly GameObject display;

    public Mesh PosedMesh { get; }
    public SkinnedMeshRenderer Source => source;

    public YinYueSpiritRobe(Transform rig, Transform hips, SkinnedMeshRenderer[] parts)
    {
        this.hips = hips;
        rigFromHipsRest = hips.worldToLocalMatrix * rig.localToWorldMatrix;
        source = parts.Single(part => part.name == "YinYueSpirit_AnkleRobe");
        legParts = parts
            .Where(part => part.name.Contains("_Shin_") || part.name.Contains("_BareFoot_") || part.name.Contains("_Toe_"))
            .Select(part => (part, part.name.Contains("_Shin_"))).ToArray();
        if (legParts.Count(part => part.shin) != 2 || legParts.Length != 14)
            throw new InvalidOperationException("器灵缺少双腿、赤脚或脚趾避让样本。");
        rigFromRobeRest = rig.worldToLocalMatrix * source.localToWorldMatrix;
        source.BakeMesh(skinPose);
        reference = skinPose.vertices.Select(point => rigFromRobeRest.MultiplyPoint3x4(point)).ToArray();
        result = new Vector3[reference.Length];
        PosedMesh = Object.Instantiate(source.sharedMesh);
        PosedMesh.name = source.name + " 关卡 B 动态袍面";
        PosedMesh.MarkDynamic();
        display = new GameObject(source.name + " dynamic surface");
        display.transform.SetParent(source.transform, false);
        display.AddComponent<MeshFilter>().sharedMesh = PosedMesh;
        display.AddComponent<MeshRenderer>().sharedMaterials = source.sharedMaterials;
        source.enabled = false;
    }

    public void Apply(float groundHeight, FallSkirtPose? drape = null)
    {
        var clothFrame = hips.localToWorldMatrix * rigFromHipsRest;
        var toCloth = clothFrame.inverse;
        var robeFromWorld = source.worldToLocalMatrix;
        var fromCloth = robeFromWorld * clothFrame;
        calf.Clear();
        foreach (var (mesh, shin) in legParts)
        {
            mesh.BakeMesh(shinPose);
            shinPose.GetVertices(shinVertices);
            var fromPart = toCloth * mesh.localToWorldMatrix;
            foreach (var point in shinVertices)
            {
                var sample = fromPart.MultiplyPoint3x4(point);
                if (shin || sample.y > BareFootClearance) calf.Add(sample);
            }
        }
        for (var row = 0; row < Heights.Length; row++)
            profiles[row] = FitProfile(row);

        source.BakeMesh(skinPose);
        var pose = skinPose.vertices;
        var robeToWorld = source.localToWorldMatrix;
        for (var index = 0; index < reference.Length; index++)
        {
            var point = reference[index];
            var profile = ProfileAt(point.y, profiles);
            var pattern = PatternAt(point.y);
            var weight = 1f - Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.77f, .97f, point.y));
            if (weight > 0)
            {
                var spread = new Vector3(profile.x + point.x * profile.z / pattern.z, point.y,
                    profile.y + (point.z - pattern.y) * profile.w / pattern.w);
                result[index] = Vector3.LerpUnclamped(pose[index], fromCloth.MultiplyPoint3x4(spread), weight);
            }
            else result[index] = pose[index];

            var footClearance = .008f * weight;
            var world = robeToWorld.MultiplyPoint3x4(result[index]);
            if (drape.HasValue && weight > 0)
            {
                world = drape.Value.Apply(world, weight);
                result[index] = robeFromWorld.MultiplyPoint3x4(world);
            }
            if (world.y < groundHeight + footClearance)
            {
                world.y = groundHeight + footClearance;
                result[index] = robeFromWorld.MultiplyPoint3x4(world);
            }
        }
        PosedMesh.SetVertices(result);
        PosedMesh.RecalculateNormals();
        PosedMesh.RecalculateBounds();
    }

    Vector4 FitProfile(int row)
    {
        var height = Heights[row];
        var centre = Centre[row];
        var width = Width[row];
        var depth = Depth[row];
        var xMin = -width;
        var xMax = width;
        var zMin = centre - depth;
        var zMax = centre + depth;
        foreach (var point in calf)
        {
            if (Mathf.Abs(point.y - height) > CalfSampleSpan) continue;
            xMin = Mathf.Min(xMin, point.x - Allowance);
            xMax = Mathf.Max(xMax, point.x + Allowance);
            zMin = Mathf.Min(zMin, point.z - Allowance);
            zMax = Mathf.Max(zMax, point.z + Allowance);
        }
        var middleX = (xMin + xMax) * .5f;
        var middleZ = (zMin + zMax) * .5f;
        var radiusX = (xMax - xMin) * .5f;
        var radiusZ = (zMax - zMin) * .5f;
        var scale = 1f;
        foreach (var point in calf)
        {
            if (Mathf.Abs(point.y - height) > CalfSampleSpan) continue;
            var x = (Mathf.Abs(point.x - middleX) + Allowance) / radiusX;
            var z = (Mathf.Abs(point.z - middleZ) + Allowance) / radiusZ;
            scale = Mathf.Max(scale, Mathf.Sqrt(x * x + z * z));
        }
        return new Vector4(middleX, middleZ, radiusX * scale, radiusZ * scale);
    }

    static (int row, float fraction) RowAt(float height)
    {
        var row = 0;
        while (row < Heights.Length - 2 && height > Heights[row + 1]) row++;
        return (row, Mathf.InverseLerp(Heights[row], Heights[row + 1], height));
    }

    static Vector4 ProfileAt(float height, Vector4[] profile)
    {
        var (row, fraction) = RowAt(height);
        return Vector4.Lerp(profile[row], profile[row + 1], fraction);
    }

    static Vector4 PatternAt(float height)
    {
        var (row, fraction) = RowAt(height);
        return new Vector4(0, Mathf.Lerp(Centre[row], Centre[row + 1], fraction),
            Mathf.Lerp(Width[row], Width[row + 1], fraction), Mathf.Lerp(Depth[row], Depth[row + 1], fraction));
    }

    public void Dispose()
    {
        source.enabled = true;
        Object.Destroy(display);
        Object.Destroy(PosedMesh);
        Object.Destroy(skinPose);
        Object.Destroy(shinPose);
    }
}

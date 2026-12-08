using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

// 使用实际蒙皮三角面。旧合壳按材质和静姿高度分区，独立袍保留完整三角面。
public sealed class CandidateContacts
{
    public readonly struct Count
    {
        public readonly int left, right, newLeft, newRight;
        public readonly int front, rear, side;
        public Count(int left, int right, int newLeft, int newRight, int front, int rear, int side)
        {
            this.left = left;
            this.right = right;
            this.newLeft = newLeft;
            this.newRight = newRight;
            this.front = front; this.rear = rear; this.side = side;
        }
    }

    readonly struct Triangle
    {
        public readonly int a, b, c, id, region;
        public readonly bool left;
        public Triangle(int a, int b, int c, int id, bool left, int region)
        {
            this.a = a; this.b = b; this.c = c; this.id = id; this.left = left; this.region = region;
        }
    }

    readonly struct Posed
    {
        public readonly Triangle triangle;
        public readonly Vector3 a, b, c, minimum, maximum;
        public Posed(Triangle triangle, Vector3[] points)
        {
            this.triangle = triangle;
            a = points[triangle.a];
            b = points[triangle.b];
            c = points[triangle.c];
            minimum = Vector3.Min(a, Vector3.Min(b, c));
            maximum = Vector3.Max(a, Vector3.Max(b, c));
        }
    }

    readonly SkinnedMeshRenderer mesh, robe;
    readonly Mesh scratch;
    readonly int[] seams;
    readonly Triangle[] skirt, legs;
    readonly HashSet<long> rest = new();
    public readonly Count restCount;
    public int SkirtCount => skirt.Length;
    public int LeftLegCount => legs.Count(triangle => triangle.left);
    public int RightLegCount => legs.Length - LeftLegCount;

    public CandidateContacts(SkinnedMeshRenderer mesh, SkinnedMeshRenderer robe, Animator body, Mesh scratch)
    {
        this.mesh = mesh;
        this.robe = robe;
        this.scratch = scratch;
        var points = CrowdClothProbe.BakeWorld(mesh, scratch);
        float origin = points.Min(point => point.y);
        float height = points.Max(point => point.y) - origin;
        bool leftIsNegative = body.GetBoneTransform(HumanBodyBones.LeftFoot).position.x <
                              body.GetBoneTransform(HumanBodyBones.RightFoot).position.x;
        var originX = body.GetBoneTransform(HumanBodyBones.Hips).position.x;
        var hips = body.GetBoneTransform(HumanBodyBones.Hips).position;
        var foot = body.GetBoneTransform(HumanBodyBones.LeftFoot).position;
        var toe = body.GetBoneTransform(HumanBodyBones.LeftToes).position;
        var forward = Vector3.ProjectOnPlane(toe - foot, Vector3.up).normalized;

        // glTF 经法线和贴图坐标拆点。识别同位接缝用于排除衣裤接起来的相邻面。
        var canonical = new Dictionary<(int, int, int), int>();
        seams = new int[points.Length];
        for (int i = 0; i < points.Length; i++)
        {
            var point = points[i] * 100000;
            var key = (Mathf.RoundToInt(point.x), Mathf.RoundToInt(point.y), Mathf.RoundToInt(point.z));
            if (!canonical.TryGetValue(key, out var index))
                canonical.Add(key, index = i);
            seams[i] = index;
        }

        var hems = new List<Triangle>();
        var pants = new List<Triangle>();
        var id = 0;
        Read(mesh, points, false);
        if (robe)
            Read(robe, CrowdClothProbe.BakeWorld(robe, scratch), true);

        skirt = hems.ToArray();
        legs = pants.ToArray();
        if (SkirtCount < 80 || LeftLegCount < 80 || RightLegCount < 80)
            throw new InvalidOperationException("衣摆、左腿和右腿的实际网格三角面识别不足。");
        restCount = Sample(true);

        void Read(SkinnedMeshRenderer renderer, Vector3[] source, bool allCloth)
        {
            var materials = renderer.sharedMaterials;
            for (int part = 0; part < renderer.sharedMesh.subMeshCount; part++)
            {
                string material = materials[part].name;
                bool isCloth = material.EndsWith("_ochre", StringComparison.Ordinal)
                    || material.EndsWith("_linen", StringComparison.Ordinal);
                bool isLeg = material.EndsWith("_pants", StringComparison.Ordinal)
                    || material.EndsWith("_boots", StringComparison.Ordinal);
                int[] indices = renderer.sharedMesh.GetIndices(part);
                for (int k = 0; k < indices.Length; k += 3, id++)
                {
                    var (a, b, c) = (indices[k], indices[k + 1], indices[k + 2]);
                    var center = (source[a] + source[b] + source[c]) / 3;
                    bool left = leftIsNegative == (center.x < originX);
                    float depth = Vector3.Dot(center - hips, forward);
                    int region = depth > .034f ? 0 : depth < -.034f ? 1 : 2;
                    var triangle = new Triangle(a, b, c, id, left, region);
                    float fraction = (center.y - origin) / height;
                    if (allCloth || !robe && isCloth && fraction >= .385f && fraction <= .605f &&
                        Mathf.Abs(center.x - originX) < height * .14f)
                        hems.Add(triangle);
                    else if (isLeg)
                        pants.Add(triangle);
                }
            }
        }
    }

    public Count Sample() => Sample(false);

    Count Sample(bool bindPose)
    {
        var points = CrowdClothProbe.BakeWorld(mesh, scratch);
        var posedLegs = legs.Select(triangle => new Posed(triangle, points)).ToArray();
        var skirtPoints = robe ? CrowdClothProbe.BakeWorld(robe, scratch) : points;
        Array.Sort(posedLegs, (first, second) => first.minimum.x.CompareTo(second.minimum.x));
        int left = 0, right = 0, newLeft = 0, newRight = 0, front = 0, rear = 0, side = 0;
        foreach (var source in skirt)
        {
            var a = new Posed(source, skirtPoints);
            foreach (var b in posedLegs)
            {
                if (b.minimum.x > a.maximum.x)
                    break;
                if (b.maximum.x < a.minimum.x || b.maximum.y < a.minimum.y || b.minimum.y > a.maximum.y ||
                    b.maximum.z < a.minimum.z || b.minimum.z > a.maximum.z ||
                    !robe && SharesCorner(source, b.triangle) || !Intersects(a, b))
                    continue;
                long key = ((long)source.id << 32) | (uint)b.triangle.id;
                if (bindPose)
                    rest.Add(key);
                bool added = !rest.Contains(key);
                if (added)
                {
                    if (source.region == 0) front++;
                    else if (source.region == 1) rear++;
                    else side++;
                }
                if (b.triangle.left)
                {
                    left++;
                    newLeft += added ? 1 : 0;
                }
                else
                {
                    right++;
                    newRight += added ? 1 : 0;
                }
            }
        }
        return new Count(left, right, newLeft, newRight, front, rear, side);
    }

    bool SharesCorner(Triangle a, Triangle b) => Shares(a.a, b) || Shares(a.b, b) || Shares(a.c, b);
    bool Shares(int index, Triangle other) =>
        seams[index] == seams[other.a] || seams[index] == seams[other.b] || seams[index] == seams[other.c];

    static bool Intersects(Posed a, Posed b)
    {
        var ae0 = a.b - a.a;
        var ae1 = a.c - a.b;
        var ae2 = a.a - a.c;
        var be0 = b.b - b.a;
        var be1 = b.c - b.b;
        var be2 = b.a - b.c;
        var an = Vector3.Cross(ae0, ae1);
        var bn = Vector3.Cross(be0, be1);
        if (an.sqrMagnitude < 1e-18f || bn.sqrMagnitude < 1e-18f ||
            Separates(an, a, b) || Separates(bn, a, b))
            return false;
        if (Separates(Vector3.Cross(ae0, be0), a, b) ||
            Separates(Vector3.Cross(ae0, be1), a, b) ||
            Separates(Vector3.Cross(ae0, be2), a, b) ||
            Separates(Vector3.Cross(ae1, be0), a, b) ||
            Separates(Vector3.Cross(ae1, be1), a, b) ||
            Separates(Vector3.Cross(ae1, be2), a, b) ||
            Separates(Vector3.Cross(ae2, be0), a, b) ||
            Separates(Vector3.Cross(ae2, be1), a, b) ||
            Separates(Vector3.Cross(ae2, be2), a, b))
            return false;

        // 共面三角形还要在面内比对边的法线，排除仅包围盒接触。
        return !(Separates(Vector3.Cross(an, ae0), a, b) ||
            Separates(Vector3.Cross(an, ae1), a, b) ||
            Separates(Vector3.Cross(an, ae2), a, b) ||
            Separates(Vector3.Cross(bn, be0), a, b) ||
            Separates(Vector3.Cross(bn, be1), a, b) ||
            Separates(Vector3.Cross(bn, be2), a, b));
    }

    static bool Separates(Vector3 axis, Posed a, Posed b)
    {
        float squared = axis.sqrMagnitude;
        if (squared < 1e-24f)
            return false;
        // 用局部原点投影，避免平移后的浮点误差影响几何门槛。
        var zero = a.a;
        float ap = Vector3.Dot(axis, a.b - zero);
        float aq = Vector3.Dot(axis, a.c - zero);
        float bp = Vector3.Dot(axis, b.a - zero);
        float bq = Vector3.Dot(axis, b.b - zero);
        float br = Vector3.Dot(axis, b.c - zero);
        float epsilon = Mathf.Sqrt(squared) * .00001f;
        return Mathf.Max(0, Mathf.Max(ap, aq)) < Mathf.Min(bp, Mathf.Min(bq, br)) - epsilon ||
            Mathf.Max(bp, Mathf.Max(bq, br)) < Mathf.Min(0, Mathf.Min(ap, aq)) - epsilon;
    }
}

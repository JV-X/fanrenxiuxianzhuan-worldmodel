using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

/// <summary>保持原动力链，使用天澜实际姿势下的蒙皮分区拟合碰撞体。</summary>
public sealed class TianlanFittedColliders : IDisposable
{
    const float AdjacentWeight = .22f;
    const float WeldCell = .00001f;
    const MeshColliderCookingOptions Cooking = MeshColliderCookingOptions.EnableMeshCleaning |
        MeshColliderCookingOptions.WeldColocatedVertices | MeshColliderCookingOptions.UseFastMidphase;

    readonly List<Collider> colliders = new();
    readonly List<Mesh> hulls = new();
    public Collider[] Shapes => colliders.ToArray();
    public float MaximumSupportDeficitM { get; private set; }
    public float MaximumSupportExcessM { get; private set; }
    public int FallbackBoxes { get; private set; }

    public static TianlanFittedColliders Create(S0Ragdoll actor, SkinnedMeshRenderer[] skins, Mesh scratch)
    {
        var set = new TianlanFittedColliders();
        var bodies = actor.bodies.ToDictionary(body => body.transform);
        var covered = new HashSet<Transform>();
        try
        {
            foreach (var skin in skins)
            {
                skin.BakeMesh(scratch);
                var vertices = scratch.vertices;
                var source = skin.sharedMesh;
                var weights = source.boneWeights;
                var skinBones = skin.bones;
                if (vertices.Length != weights.Length)
                    throw new InvalidOperationException("天澜皮肤顶点与骨权重数量不符");
                var parts = ComponentIds(source);
                var patches = new Dictionary<(Transform, int), List<Vector3>>();
                for (var i = 0; i < vertices.Length; i++)
                {
                    var world = skin.transform.TransformPoint(vertices[i]);
                    var item = weights[i];
                    AddPatch(item.boneIndex0, parts[i], world);
                    if (item.weight1 >= AdjacentWeight)
                        AddPatch(item.boneIndex1, parts[i], world);
                }

                void AddPatch(int boneIndex, int component, Vector3 world)
                {
                    var bone = skinBones[boneIndex];
                    if (!bodies.ContainsKey(bone))
                        throw new InvalidOperationException("皮肤分区没有对应的动力刚体");
                    if (!patches.TryGetValue((bone, component), out var points))
                        patches.Add((bone, component), points = new List<Vector3>());
                    points.Add(bone.InverseTransformPoint(world));
                }

                foreach (var patch in patches)
                {
                    var bone = patch.Key.Item1;
                    set.Fit(bone, patch.Value);
                    covered.Add(bone);
                }
            }
            if (covered.Count != bodies.Count)
                throw new InvalidOperationException("天澜动力链存在未由皮肤覆盖的刚体");
            foreach (var shape in actor.shapes)
                shape.enabled = false;
            for (var i = 0; i < set.colliders.Count; i++)
            for (var j = i + 1; j < set.colliders.Count; j++)
                Physics.IgnoreCollision(set.colliders[i], set.colliders[j]);
            return set;
        }
        catch
        {
            set.Dispose();
            throw;
        }
    }

    static int[] ComponentIds(Mesh mesh)
    {
        var vertices = mesh.vertices;
        var parents = Enumerable.Range(0, vertices.Length).ToArray();
        var welded = new Dictionary<Vector3Int, int>();

        int Root(int i)
        {
            while (parents[i] != i)
            {
                parents[i] = parents[parents[i]];
                i = parents[i];
            }
            return i;
        }

        void Join(int a, int b)
        {
            var first = Root(a);
            var second = Root(b);
            parents[Math.Max(first, second)] = Math.Min(first, second);
        }

        for (var i = 0; i < vertices.Length; i++)
        {
            var point = vertices[i] / WeldCell;
            var key = new Vector3Int(Mathf.RoundToInt(point.x), Mathf.RoundToInt(point.y), Mathf.RoundToInt(point.z));
            if (!welded.TryAdd(key, i))
                Join(i, welded[key]);
        }
        for (var slot = 0; slot < mesh.subMeshCount; slot++)
        {
            var faces = mesh.GetIndices(slot);
            for (var i = 0; i < faces.Length; i += 3)
            {
                Join(faces[i], faces[i + 1]);
                Join(faces[i], faces[i + 2]);
            }
        }
        return parents.Select((_, i) => Root(i)).ToArray();
    }

    static IEnumerable<Vector3> Directions(int count, float shift)
    {
        yield return Vector3.left;
        yield return Vector3.right;
        yield return Vector3.up;
        yield return Vector3.down;
        yield return Vector3.forward;
        yield return Vector3.back;
        for (var i = 0; i < count; i++)
        {
            var height = 1f - (i + .5f) / count * 2f;
            var radius = Mathf.Sqrt(1f - height * height);
            var phase = i * 2.399963f + shift;
            yield return new Vector3(radius * Mathf.Cos(phase), height, radius * Mathf.Sin(phase));
        }
    }

    static Vector3 Extremum(List<Vector3> vertices, Vector3 direction)
    {
        var best = vertices[0];
        var value = Vector3.Dot(best, direction);
        for (var i = 1; i < vertices.Count; i++)
        {
            var score = Vector3.Dot(vertices[i], direction);
            if (score > value)
            {
                best = vertices[i];
                value = score;
            }
        }
        return best;
    }

    void Fit(Transform bone, List<Vector3> points)
    {
        var support = Directions(76, 0).Select(direction => Extremum(points, direction)).Distinct().ToArray();
        var size = new Bounds(points[0], Vector3.zero);
        foreach (var point in points)
            size.Encapsulate(point);
        if (support.Length < 8 || Math.Min(size.size.x, Math.Min(size.size.y, size.size.z)) < .002f)
        {
            var box = bone.gameObject.AddComponent<BoxCollider>();
            box.center = size.center;
            box.size = Vector3.Max(size.size, Vector3.one * .002f);
            box.contactOffset = .005f;
            colliders.Add(box);
            FallbackBoxes++;
            foreach (var direction in Directions(43, .39f))
            {
                var localExtent = new Vector3(Mathf.Abs(direction.x), Mathf.Abs(direction.y), Mathf.Abs(direction.z));
                var outer = Vector3.Dot(box.center, direction) + Vector3.Dot(box.size * .5f, localExtent);
                MeasureSupport(bone, points, direction, outer);
            }
            return;
        }

        var triangles = new List<int>();
        for (var i = 1; i < support.Length - 1; i++)
        {
            triangles.Add(0);
            triangles.Add(i);
            triangles.Add(i + 1);
        }
        var mesh = new Mesh { name = bone.name + " 天澜贴形皮肤包络", vertices = support, triangles = triangles.ToArray() };
        hulls.Add(mesh);
        Physics.BakeMesh(mesh.GetEntityId(), true, Cooking);
        var collider = bone.gameObject.AddComponent<MeshCollider>();
        collider.cookingOptions = Cooking;
        collider.convex = true;
        collider.sharedMesh = mesh;
        collider.contactOffset = .005f;
        colliders.Add(collider);

        foreach (var direction in Directions(43, .39f))
        {
            var outer = support.Max(point => Vector3.Dot(point, direction));
            MeasureSupport(bone, points, direction, outer);
        }
    }

    void MeasureSupport(Transform bone, List<Vector3> points, Vector3 direction, float colliderRadius)
    {
        var skinRadius = Vector3.Dot(Extremum(points, direction), direction);
        var delta = (colliderRadius - skinRadius) * bone.TransformVector(direction).magnitude;
        MaximumSupportDeficitM = Mathf.Max(MaximumSupportDeficitM, -delta);
        MaximumSupportExcessM = Mathf.Max(MaximumSupportExcessM, delta);
    }

    public static void TuneBeforeRelease(IEnumerable<Rigidbody> bodies)
    {
        foreach (var body in bodies)
        {
            body.solverIterations = 18;
            body.solverVelocityIterations = 10;
            var joint = body.GetComponent<ConfigurableJoint>();
            if (!joint || !body.name.StartsWith("Spine_", StringComparison.Ordinal))
                continue;
            var spineIndex = int.Parse(body.name.Substring("Spine_".Length));
            // 粗颈和主躯干比细尾更容易折到一起。角度围绕释放姿态计算。
            var swing = Mathf.Lerp(9f, 22f, Mathf.Clamp01((8f - spineIndex) / 6f));
            if (spineIndex >= 20 && spineIndex <= 22)
                swing = 3f;
            var twist = swing * .8f;
            joint.lowAngularXLimit = new SoftJointLimit { limit = -twist };
            joint.highAngularXLimit = new SoftJointLimit { limit = twist };
            joint.angularYLimit = joint.angularZLimit = new SoftJointLimit { limit = swing };
            joint.projectionMode = JointProjectionMode.None;
            joint.rotationDriveMode = RotationDriveMode.Slerp;
            joint.slerpDrive = new JointDrive { positionSpring = 14f, positionDamper = 4f, maximumForce = 28f };
        }
    }

    public static void DampOnLanding(IEnumerable<Rigidbody> bodies)
    {
        foreach (var body in bodies)
        {
            body.linearDamping = 4.6f;
            body.angularDamping = 8.0f;
        }
    }

    public void Dispose()
    {
        foreach (var collider in colliders)
            if (collider)
            {
                collider.enabled = false;
                ReleaseObject(collider);
            }
        foreach (var mesh in hulls)
            if (mesh)
                ReleaseObject(mesh);
    }

    static void ReleaseObject(UnityEngine.Object item)
    {
        if (Application.isPlaying)
            UnityEngine.Object.Destroy(item);
        else
            UnityEngine.Object.DestroyImmediate(item);
    }
}

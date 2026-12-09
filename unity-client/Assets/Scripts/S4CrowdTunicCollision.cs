using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

public sealed class S4CrowdTunicCollision : IDisposable
{
    static readonly HashSet<string> FitBones = new() {
        "Hips", "Left_UpperLeg", "Right_UpperLeg", "Left_UpperArm", "Right_UpperArm", "Chest", "Head"
    };
    const MeshColliderCookingOptions Cooking = MeshColliderCookingOptions.EnableMeshCleaning |
        MeshColliderCookingOptions.WeldColocatedVertices | MeshColliderCookingOptions.UseFastMidphase;

    readonly Collider[] shapes;
    readonly List<(int slot, Collider capsule, Rigidbody body, CollisionDetectionMode mode, MeshCollider collider, Mesh mesh)> fitted = new();
    public int Count => fitted.Count;

    S4CrowdTunicCollision(Collider[] shapes) => this.shapes = shapes;

    public static S4CrowdTunicCollision Fit(S0Ragdoll ragdoll, SkinnedMeshRenderer skin)
    {
        if (!skin || skin.name != "S4_Base")
            throw new ArgumentException("短衣贴形需要有效的 S4_Base 蒙皮与受击刚体。");
        return FitSections(ragdoll, new[] { skin }, fullBody: false);
    }

    public static S4CrowdTunicCollision FitFullBody(S0Ragdoll ragdoll, SkinnedMeshRenderer skin) =>
        FitFullBody(ragdoll, new[] { skin });

    public static S4CrowdTunicCollision FitFullBody(S0Ragdoll ragdoll, IReadOnlyList<SkinnedMeshRenderer> skins) =>
        FitSections(ragdoll, skins, fullBody: true);

    static S4CrowdTunicCollision FitSections(S0Ragdoll ragdoll, IReadOnlyList<SkinnedMeshRenderer> skins, bool fullBody)
    {
        if (ragdoll == null || skins.Count == 0 || skins.Any(skin => !skin || !skin.sharedMesh || !skin.sharedMesh.isReadable))
            throw new ArgumentException("蒙皮贴形需要可读网格和受击刚体。");
        var bodies = ragdoll.bodies.Select(body => body.transform).ToHashSet();
        var sections = bodies.Where(bone => fullBody || FitBones.Contains(bone.name))
            .ToDictionary(bone => bone, _ => new List<Vector3>());
        if (!fullBody && sections.Count != FitBones.Count)
            throw new InvalidOperationException("短衣缺少肩、胸、髋、大腿或头部刚体。");

        var fit = new S4CrowdTunicCollision(ragdoll.shapes);
        var posed = new Mesh();
        try
        {
            foreach (var skin in skins)
            {
                skin.BakeMesh(posed);
                var vertices = posed.vertices;
                var weights = skin.sharedMesh.boneWeights;
                var owners = skin.bones.Select(bone => {
                    while (bone && !bodies.Contains(bone)) bone = bone.parent;
                    return bone;
                }).ToArray();
                for (int i = 0; i < vertices.Length; i++)
                {
                    var owner = owners[weights[i].boneIndex0];
                    if (owner && sections.TryGetValue(owner, out var samples))
                        samples.Add(owner.InverseTransformPoint(skin.transform.TransformPoint(vertices[i])));
                }
            }
            for (int slot = 0; slot < fit.shapes.Length; slot++)
            {
                var original = fit.shapes[slot];
                if (sections.TryGetValue(original.transform, out var samples))
                    fit.Replace(slot, samples);
            }
            for (int a = 0; a < fit.shapes.Length; a++)
            for (int b = a + 1; b < fit.shapes.Length; b++)
                Physics.IgnoreCollision(fit.shapes[a], fit.shapes[b]);
            return fit;
        }
        catch
        {
            fit.Dispose();
            throw;
        }
        finally { Release(posed); }
    }

    void Replace(int slot, List<Vector3> samples)
    {
        var capsule = shapes[slot];
        var body = capsule.attachedRigidbody;
        if (!body) throw new InvalidOperationException($"原碰撞体缺少刚体：{capsule.name}");
        if (samples.Count < 8) throw new InvalidOperationException($"蒙皮贴形样本不足：{capsule.name}");
        var support = new HashSet<Vector3>();
        const int rays = 94;
        for (int i = 0; i < rays; i++)
        {
            float y = 1f - (i + .5f) / rays * 2f;
            float ring = Mathf.Sqrt(1f - y * y), angle = i * 2.399963f;
            var direction = new Vector3(Mathf.Cos(angle) * ring, y, Mathf.Sin(angle) * ring);
            float best = float.NegativeInfinity;
            var tip = Vector3.zero;
            foreach (var sample in samples)
            {
                float distance = Vector3.Dot(sample, direction);
                if (distance <= best) continue;
                best = distance;
                tip = sample;
            }
            support.Add(tip);
        }
        if (support.Count < 8) throw new InvalidOperationException($"蒙皮贴形样本不足：{capsule.name}");

        var vertices = support.ToArray();
        var triangles = new int[(vertices.Length - 2) * 3];
        for (int i = 0; i < vertices.Length - 2; i++)
        {
            triangles[i * 3 + 1] = i + 1;
            triangles[i * 3 + 2] = i + 2;
        }
        // 用与 S0 凸体相同的取样方向和烹饪设置提取凸包。
        var mesh = new Mesh { name = capsule.name + " 蒙皮贴形", vertices = vertices, triangles = triangles };
        var collider = capsule.gameObject.AddComponent<MeshCollider>();
        fitted.Add((slot, capsule, body, body.collisionDetectionMode, collider, mesh));
        Physics.BakeMesh(mesh.GetEntityId(), true, Cooking);
        collider.cookingOptions = Cooking;
        collider.convex = true;
        collider.sharedMesh = mesh;
        capsule.enabled = false;
        body.collisionDetectionMode = CollisionDetectionMode.ContinuousSpeculative;
        shapes[slot] = collider;
    }

    public void Dispose()
    {
        foreach (var item in fitted)
        {
            if (item.collider) item.collider.enabled = false;
            if (item.capsule) item.capsule.enabled = true;
            if (item.body) item.body.collisionDetectionMode = item.mode;
            shapes[item.slot] = item.capsule;
            Release(item.collider);
            Release(item.mesh);
        }
        fitted.Clear();
    }

    static void Release(Object item)
    {
        if (!item) return;
        if (Application.isPlaying) Object.Destroy(item);
        else Object.DestroyImmediate(item);
    }
}

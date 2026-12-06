using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed class S0Ragdoll : IDisposable
{
    static readonly string[] HumanBones = {
        "Hips", "Pelvis", "Spine", "Chest", "Head",
        "LeftUpperArm", "LeftLowerArm", "RightUpperArm", "RightLowerArm",
        "LeftUpperLeg", "LeftLowerLeg", "RightUpperLeg", "RightLowerLeg"
    };

    readonly List<(Transform bone, Vector3 position, Quaternion rotation, int layer)> bindPose = new();
    readonly List<Component> physicsComponents = new();
    readonly Animator[] animators;
    readonly List<Mesh> colliderMeshes = new();
    public Rigidbody[] bodies { get; private set; }
    public Rigidbody mainBody { get; private set; }
    public Collider[] shapes { get; private set; }
    public float[] sectionRadiiMetres { get; private set; }

    S0Ragdoll(Transform actor)
    {
        animators = actor.GetComponentsInChildren<Animator>();
    }

    public static void PlaceForDrop(Transform actor, Transform anchor, bool longChain)
    {
        actor.position = anchor.position;
        if (longChain)
            actor.rotation = anchor.rotation;
    }

    public static S0Ragdoll Create(Transform actor, bool longChain)
    {
        var skins = actor.GetComponentsInChildren<SkinnedMeshRenderer>();
        var allBones = skins.SelectMany(skin => skin.bones).Where(bone => bone).Distinct().ToHashSet();
        var animator = actor.GetComponentInChildren<Animator>();
        HashSet<Transform> humanoid = null;
        if (!longChain && animator && animator.avatar && animator.avatar.isHuman)
        {
            var mapped = new[] { HumanBodyBones.Hips, HumanBodyBones.Spine, HumanBodyBones.Chest,
                HumanBodyBones.Head, HumanBodyBones.LeftUpperArm, HumanBodyBones.LeftLowerArm,
                HumanBodyBones.RightUpperArm, HumanBodyBones.RightLowerArm, HumanBodyBones.LeftUpperLeg,
                HumanBodyBones.LeftLowerLeg, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg };
            humanoid = mapped.Select(animator.GetBoneTransform).Where(bone => bone).ToHashSet();
        }

        var selected = actor.GetComponentsInChildren<Transform>()
            .Where(bone => allBones.Contains(bone) &&
                (longChain || (humanoid?.Contains(bone) ?? IsHumanBone(bone.name))))
            .ToArray();
        if (selected.Length < 3 || selected.Any(bone => bone.GetComponent<Rigidbody>()))
            return null;

        var ragdoll = new S0Ragdoll(actor);
        var sections = longChain ? MeasureSkinSections(skins, selected) : new Dictionary<Transform, SkinSection>();
        foreach (var animatorComponent in ragdoll.animators)
            animatorComponent.enabled = false;

        var bodiesByBone = new Dictionary<Transform, Rigidbody>();
        var colliders = new List<Collider>();
        var radii = new List<float>();
        foreach (var bone in selected)
        {
            ragdoll.bindPose.Add((bone, bone.localPosition, bone.localRotation, bone.gameObject.layer));
            bone.gameObject.layer = 2;
            var body = bone.gameObject.AddComponent<Rigidbody>();
            ragdoll.physicsComponents.Add(body);
            body.mass = longChain ? 1.4f : 2.2f;
            body.linearDamping = 0.2f;
            body.angularDamping = 0.5f;
            body.collisionDetectionMode = CollisionDetectionMode.ContinuousDynamic;
            bodiesByBone.Add(bone, body);

            sections.TryGetValue(bone, out var section);
            var radius = section?.radius ?? (longChain ? .10f : .07f);
            var collider = section == null ? null : ragdoll.AddConvexBoneCollider(bone, section);
            if (!collider)
                collider = AddBoneCollider(bone, radius);
            ragdoll.physicsComponents.Add(collider);
            colliders.Add(collider);
            radii.Add(radius);

            var parent = bone.parent;
            while (parent && !bodiesByBone.ContainsKey(parent))
                parent = parent.parent;
            if (parent)
            {
                var joint = bone.gameObject.AddComponent<ConfigurableJoint>();
                ragdoll.physicsComponents.Add(joint);
                joint.connectedBody = bodiesByBone[parent];
                joint.xMotion = joint.yMotion = joint.zMotion = ConfigurableJointMotion.Locked;
                joint.angularXMotion = joint.angularYMotion = joint.angularZMotion = ConfigurableJointMotion.Limited;
                joint.lowAngularXLimit = new SoftJointLimit { limit = -40 };
                joint.highAngularXLimit = new SoftJointLimit { limit = 40 };
                joint.angularYLimit = joint.angularZLimit = new SoftJointLimit { limit = 35 };
                joint.projectionMode = JointProjectionMode.PositionAndRotation;
                joint.projectionDistance = 0.08f;
                joint.projectionAngle = 15f;
            }
        }
        for (var i = 0; i < colliders.Count; i++)
            for (var j = i + 1; j < colliders.Count; j++)
                Physics.IgnoreCollision(colliders[i], colliders[j]);
        ragdoll.bodies = bodiesByBone.Values.ToArray();
        ragdoll.shapes = colliders.ToArray();
        ragdoll.sectionRadiiMetres = radii.ToArray();
        ragdoll.mainBody = ragdoll.bodies.FirstOrDefault(body => longChain ? body.name == "Spine_13"
            : body.name.EndsWith("Hips", StringComparison.OrdinalIgnoreCase));
        if (!ragdoll.mainBody)
            ragdoll.mainBody = ragdoll.bodies[0];
        return ragdoll;
    }

    sealed class SkinSection
    {
        internal readonly List<Vector3> points = new();
        internal readonly List<float> radialDistances = new();
        internal float radius;
    }

    static Dictionary<Transform, SkinSection> MeasureSkinSections(SkinnedMeshRenderer[] skins, Transform[] bones)
    {
        var ordered = bones.Where(bone => bone.name.StartsWith("Spine_", StringComparison.Ordinal)).ToArray();
        var sections = ordered.ToDictionary(bone => bone, _ => new SkinSection());
        if (sections.Count == 0)
            return sections;

        var axes = ordered.ToDictionary(bone => bone, bone => bone.childCount > 0
            ? (bone.GetChild(0).position - bone.position).normalized : bone.up);
        var baked = new Mesh();
        foreach (var skin in skins.Where(value => value.sharedMesh && value.sharedMesh.isReadable))
        {
            skin.BakeMesh(baked);
            var points = baked.vertices;
            var weights = skin.sharedMesh.boneWeights;
            var skinBones = skin.bones;
            var toWorld = skin.localToWorldMatrix;
            for (var vertex = 0; vertex < Mathf.Min(points.Length, weights.Length); vertex++)
            {
                var weight = weights[vertex];
                var point = toWorld.MultiplyPoint3x4(points[vertex]);
                AddPoint(weight.boneIndex0, weight.weight0);
                AddPoint(weight.boneIndex1, weight.weight1);
                AddPoint(weight.boneIndex2, weight.weight2);
                AddPoint(weight.boneIndex3, weight.weight3);

                void AddPoint(int index, float influence)
                {
                    if (influence < .08f || index >= skinBones.Length)
                        return;
                    var bone = skinBones[index];
                    if (!bone || !sections.TryGetValue(bone, out var section))
                        return;
                    section.points.Add(bone.InverseTransformPoint(point));
                    if (influence >= .45f)
                        section.radialDistances.Add(Vector3.ProjectOnPlane(point - bone.position, axes[bone]).magnitude);
                }
            }
        }
        if (Application.isPlaying)
            UnityEngine.Object.Destroy(baked);
        else
            UnityEngine.Object.DestroyImmediate(baked);

        foreach (var section in sections.Values)
        {
            var radii = section.radialDistances;
            radii.Sort();
            // 取实测截面的中高分位，避开角、尾鳍和单个附肢尖端。
            section.radius = radii.Count < 8 ? .10f : Mathf.Clamp(radii[Mathf.RoundToInt((radii.Count - 1) * .66f)], .055f, .62f);
        }
        return sections;
    }

    Collider AddConvexBoneCollider(Transform bone, SkinSection section)
    {
        if (section.points.Count < 8)
            return null;
        var support = new HashSet<Vector3>();
        const int directions = 94;
        for (var index = 0; index < directions; index++)
        {
            var height = 1f - (index + .5f) / directions * 2f;
            var circleRadius = Mathf.Sqrt(1f - height * height);
            var angle = index * 2.399963f;
            var direction = new Vector3(Mathf.Cos(angle) * circleRadius, height, Mathf.Sin(angle) * circleRadius);
            var best = float.NegativeInfinity;
            var tip = Vector3.zero;
            foreach (var vertex in section.points)
            {
                var dot = Vector3.Dot(vertex, direction);
                if (dot <= best)
                    continue;
                best = dot;
                tip = vertex;
            }
            support.Add(tip);
        }
        if (support.Count < 8)
            return null;

        // 凸体烹饪提取这些支撑点。顶点保持在该节蒙皮空间内，包含受该骨骼支撑的爪和鳍。
        var vertices = support.ToArray();
        var triangles = new int[(vertices.Length - 2) * 3];
        for (var index = 0; index < vertices.Length - 2; index++)
        {
            triangles[index * 3 + 1] = index + 1;
            triangles[index * 3 + 2] = index + 2;
        }
        var hull = new Mesh { name = bone.name + " 蒙皮凸体", vertices = vertices, triangles = triangles };
        const MeshColliderCookingOptions cooking = MeshColliderCookingOptions.EnableMeshCleaning |
            MeshColliderCookingOptions.WeldColocatedVertices | MeshColliderCookingOptions.UseFastMidphase;
        Physics.BakeMesh(hull.GetEntityId(), true, cooking);
        var collider = bone.gameObject.AddComponent<MeshCollider>();
        collider.cookingOptions = cooking;
        collider.convex = true;
        collider.sharedMesh = hull;
        colliderMeshes.Add(hull);
        return collider;
    }

    static void ReleaseMesh(Mesh mesh)
    {
        if (Application.isPlaying)
            UnityEngine.Object.Destroy(mesh);
        else
            UnityEngine.Object.DestroyImmediate(mesh);
    }

    static bool IsHumanBone(string name)
    {
        var normalized = new string(name.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
        return HumanBones.Any(part => normalized.EndsWith(part.ToLowerInvariant(), StringComparison.Ordinal));
    }

    static CapsuleCollider AddBoneCollider(Transform bone, float worldRadius)
    {
        var collider = bone.gameObject.AddComponent<CapsuleCollider>();
        var scale = bone.lossyScale;
        var largestAxis = Mathf.Max(Mathf.Abs(scale.x), Mathf.Abs(scale.y), Mathf.Abs(scale.z), 0.001f);
        var radius = worldRadius / largestAxis;
        var direction = bone.childCount > 0 ? bone.GetChild(0).localPosition : Vector3.up * radius;
        var absolute = new Vector3(Mathf.Abs(direction.x), Mathf.Abs(direction.y), Mathf.Abs(direction.z));
        collider.direction = absolute.x >= absolute.y && absolute.x >= absolute.z ? 0 : absolute.y >= absolute.z ? 1 : 2;
        var center = Vector3.zero;
        center[collider.direction] = direction[collider.direction] * 0.5f;
        collider.center = center;
        collider.radius = radius;
        collider.height = Mathf.Abs(direction[collider.direction]) + radius * 2;
        return collider;
    }

    public void Dispose()
    {
        foreach (var component in physicsComponents.AsEnumerable().Reverse())
        {
            if (!component)
                continue;
            if (component is Rigidbody body)
                body.isKinematic = true;
            if (component is Collider collider)
                collider.enabled = false;
            if (Application.isPlaying)
                UnityEngine.Object.Destroy(component);
            else
                UnityEngine.Object.DestroyImmediate(component);
        }

        foreach (var (bone, position, rotation, layer) in bindPose)
        {
            bone.localPosition = position;
            bone.localRotation = rotation;
            bone.gameObject.layer = layer;
        }
        foreach (var animator in animators)
            animator.enabled = true;
        foreach (var mesh in colliderMeshes)
            ReleaseMesh(mesh);
    }
}

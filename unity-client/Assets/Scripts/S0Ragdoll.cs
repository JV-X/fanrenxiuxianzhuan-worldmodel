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
    public Rigidbody[] bodies { get; private set; }

    S0Ragdoll(Transform actor)
    {
        animators = actor.GetComponentsInChildren<Animator>();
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
        foreach (var animatorComponent in ragdoll.animators)
            animatorComponent.enabled = false;

        var bodiesByBone = new Dictionary<Transform, Rigidbody>();
        var colliders = new List<CapsuleCollider>();
        var bodyRadius = longChain ? 0.10f : 0.07f;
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

            var collider = AddBoneCollider(bone, bodyRadius);
            ragdoll.physicsComponents.Add(collider);
            colliders.Add(collider);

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
        return ragdoll;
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
    }
}

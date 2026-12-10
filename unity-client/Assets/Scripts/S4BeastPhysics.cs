using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed class S4BeastPhysics
{
    public Rigidbody Main { get; private set; }
    public Rigidbody[] Bodies { get; private set; }
    public Collider[] Shapes { get; private set; }
    public S4BeastContact[] Contacts { get; private set; }

    public static S4BeastPhysics Release(S4BeastActor actor, Mesh scratch)
    {
        if (actor.id == "mo-jiao")
        {
            var dragon = S0Ragdoll.Create(actor.model.transform, true)
                ?? throw new InvalidOperationException("墨蛟未能从当前蒙皮创建动力学链。");
            return Observe(dragon.mainBody, dragon.bodies, dragon.shapes);
        }

        var sections = MeasureSections(actor, scratch);
        var bodies = new Dictionary<Transform, Rigidbody>();
        var shapes = new List<Collider>();
        // 蛛类脚尖细长。沿骨轴缩短碰撞盒会让脚尖先进入坡面，尤其在躯干侧倒时。
        var fengXi = actor.id.StartsWith("feng-xi-", StringComparison.Ordinal);
        var colliderFit = actor.feet.Length == 8 || fengXi ? .98f : .82f;
        var bones = actor.model.GetComponentsInChildren<Transform>().Where(sections.ContainsKey);
        foreach (var bone in bones)
        {
            var points = sections[bone];
            if (points.Count < 8)
                continue;
            var bounds = new Bounds(points[0], Vector3.zero);
            foreach (var point in points)
                bounds.Encapsulate(point);
            var box = bone.gameObject.AddComponent<BoxCollider>();
            box.center = bounds.center;
            box.size = Vector3.Max(bounds.size * colliderFit, Vector3.one * .045f);
            shapes.Add(box);

            var body = bone.gameObject.AddComponent<Rigidbody>();
            body.mass = Mathf.Clamp(bounds.size.magnitude, .22f, 2.6f);
            body.linearDamping = .55f;
            body.angularDamping = 1.2f;
            body.solverIterations = 14;
            body.solverVelocityIterations = 8;
            body.collisionDetectionMode = CollisionDetectionMode.ContinuousSpeculative;
            bodies.Add(bone, body);
            var parent = bone.parent;
            while (parent && !bodies.ContainsKey(parent))
                parent = parent.parent;
            if (!parent)
                continue;

            var joint = bone.gameObject.AddComponent<ConfigurableJoint>();
            joint.connectedBody = bodies[parent];
            joint.xMotion = joint.yMotion = joint.zMotion = ConfigurableJointMotion.Locked;
            joint.angularXMotion = joint.angularYMotion = joint.angularZMotion = ConfigurableJointMotion.Limited;
            joint.lowAngularXLimit = new SoftJointLimit { limit = -33f };
            joint.highAngularXLimit = new SoftJointLimit { limit = 33f };
            joint.angularYLimit = joint.angularZLimit = new SoftJointLimit { limit = 35f };
            joint.projectionMode = JointProjectionMode.PositionAndRotation;
            joint.projectionDistance = .06f;
            joint.projectionAngle = 15f;
        }
        for (var i = 0; i < shapes.Count; i++)
        for (var j = i + 1; j < shapes.Count; j++)
            Physics.IgnoreCollision(shapes[i], shapes[j]);
        return Observe(bodies[actor.MainBone], bodies.Values.ToArray(), shapes.ToArray());
    }

    static Dictionary<Transform, List<Vector3>> MeasureSections(S4BeastActor actor, Mesh scratch)
    {
        var points = actor.Bones.ToDictionary(bone => bone, _ => new List<Vector3>());
        foreach (var skin in actor.Skins)
        {
            skin.BakeMesh(scratch);
            var vertices = scratch.vertices;
            var weights = skin.sharedMesh.boneWeights;
            var bones = skin.bones;
            for (var index = 0; index < Mathf.Min(vertices.Length, weights.Length); index++)
            {
                // Unity 按降序提供权重，取主要负责当前表面点的关节。
                var bone = bones[weights[index].boneIndex0];
                points[bone].Add(bone.InverseTransformPoint(skin.transform.TransformPoint(vertices[index])));
            }
        }
        return points;
    }

    static S4BeastPhysics Observe(Rigidbody main, Rigidbody[] bodies, Collider[] shapes)
    {
        return new S4BeastPhysics
        {
            Main = main,
            Bodies = bodies,
            Shapes = shapes,
            Contacts = bodies.Select(body => body.gameObject.AddComponent<S4BeastContact>()).ToArray()
        };
    }

    public void DampAfterLanding()
    {
        foreach (var body in Bodies)
        {
            body.linearDamping = 1.8f;
            body.angularDamping = 2.2f;
        }
    }
}

public sealed class S4BeastContact : MonoBehaviour
{
    public Collider projectile;
    public int GroundTouches { get; private set; }
    public float ImpactSpeed { get; private set; }
    public Vector3 ImpactPoint { get; private set; }

    void OnCollisionEnter(Collision collision)
    {
        if (projectile && collision.collider == projectile && collision.contactCount > 0)
        {
            ImpactSpeed = collision.relativeVelocity.magnitude;
            ImpactPoint = collision.GetContact(0).point;
        }
        CountGround(collision);
    }

    void OnCollisionStay(Collision collision) => CountGround(collision);

    void CountGround(Collision collision)
    {
        if (collision.collider.gameObject.layer == S4BeastTrial.FloorLayer && collision.contactCount > 0)
            GroundTouches++;
    }
}

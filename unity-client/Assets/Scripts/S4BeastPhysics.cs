using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed class S4BeastPhysics
{
    static PhysicsMaterial wingSlide;
    public Rigidbody Main { get; private set; }
    public Rigidbody[] Bodies { get; private set; }
    public Collider[] Shapes { get; private set; }
    public S4BeastContact[] Contacts { get; private set; }

    public static S4BeastPhysics Release(S4BeastActor actor, Mesh scratch,
        Dictionary<string, List<Vector3>> fallReference = null)
    {
        if (actor.id == "mo-jiao")
        {
            var dragon = S0Ragdoll.Create(actor.model.transform, true)
                ?? throw new InvalidOperationException("墨蛟未能从当前蒙皮创建动力学链。");
            return Observe(dragon.mainBody, dragon.bodies, dragon.shapes);
        }

        var sections = fallReference == null ? MeasureSections(actor, scratch)
            : actor.Bones.ToDictionary(bone => bone, bone => fallReference[bone.name]);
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
            var appendage = fengXi && bone != actor.MainBone && bone.name != "Head";
            if (fengXi && bone.name != "Head")
                AddSegmentShapes(bone, points, bounds, shapes, appendage);
            else
                AddBox(bone, bounds, colliderFit, shapes);

            var body = bone.gameObject.AddComponent<Rigidbody>();
            body.mass = Mathf.Clamp(bounds.size.magnitude, .22f, 2.6f);
            if (fengXi)
                body.mass = bone == actor.MainBone ? 7.2f : appendage ? body.mass * .14f : .55f;
            body.linearDamping = .55f;
            body.angularDamping = appendage ? 2f : 1.2f;
            body.solverIterations = fengXi ? 22 : 14;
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
            var twist = appendage ? 83f : 33f;
            var swing = appendage ? 125f : 35f;
            joint.lowAngularXLimit = new SoftJointLimit { limit = -twist };
            joint.highAngularXLimit = new SoftJointLimit { limit = twist };
            joint.angularYLimit = joint.angularZLimit = new SoftJointLimit { limit = swing };
            if (appendage)
            {
                var damping = new JointDrive { positionDamper = .8f, maximumForce = 1.2f };
                joint.angularXDrive = damping;
                joint.angularYZDrive = damping;
            }
            joint.projectionMode = JointProjectionMode.PositionAndRotation;
            joint.projectionDistance = .06f;
            joint.projectionAngle = 15f;
        }
        for (var i = 0; i < shapes.Count; i++)
        for (var j = i + 1; j < shapes.Count; j++)
            if (shapes[i].transform != shapes[j].transform)
                Physics.IgnoreCollision(shapes[i], shapes[j]);
        return Observe(bodies[actor.MainBone], bodies.Values.ToArray(), shapes.ToArray());
    }

    static void AddSegmentShapes(Transform bone, List<Vector3> points, Bounds bounds, List<Collider> shapes,
        bool appendage)
    {
        // 贴合翼与尾翎的弯曲轮廓，避免整段包围盒把空的翼下空间当成支撑面。
        var size = bounds.size;
        var axis = size.x >= size.y && size.x >= size.z ? 0 : size.y >= size.z ? 1 : 2;
        var min = bounds.min[axis];
        var length = size[axis];
        if (length <= Mathf.Epsilon)
        {
            AddBox(bone, bounds, .98f, shapes);
            return;
        }
        var rows = appendage ? 3 : 5;
        var columns = appendage ? 1 : 3;
        var crossAxis = axis == 0 ? 1 : 0;
        var crossMin = bounds.min[crossAxis];
        var crossLength = Mathf.Max(size[crossAxis], .001f);
        var sections = new Bounds[rows * columns];
        var occupied = new bool[sections.Length];
        foreach (var point in points)
        {
            var row = Mathf.Clamp(Mathf.FloorToInt((point[axis] - min) * rows / length), 0, rows - 1);
            var column = Mathf.Clamp(Mathf.FloorToInt((point[crossAxis] - crossMin) * columns / crossLength), 0, columns - 1);
            var index = row * columns + column;
            if (!occupied[index])
            {
                sections[index] = new Bounds(point, Vector3.zero);
                occupied[index] = true;
            }
            else
                sections[index].Encapsulate(point);
        }
        for (var index = 0; index < sections.Length; index++)
            if (occupied[index])
            {
                var box = AddBox(bone, sections[index], appendage ? .98f : 1.02f, shapes);
                if (appendage)
                {
                    if (!wingSlide)
                        wingSlide = new PhysicsMaterial("Feng Xi wings and tail")
                        {
                            dynamicFriction = .08f,
                            staticFriction = .12f,
                            frictionCombine = PhysicsMaterialCombine.Minimum,
                        };
                    box.sharedMaterial = wingSlide;
                }
            }
    }

    static BoxCollider AddBox(Transform bone, Bounds bounds, float fit, List<Collider> shapes)
    {
        var box = bone.gameObject.AddComponent<BoxCollider>();
        box.center = bounds.center;
        box.size = Vector3.Max(bounds.size * fit, Vector3.one * .045f);
        shapes.Add(box);
        return box;
    }

    internal static Dictionary<Transform, List<Vector3>> MeasureSections(S4BeastActor actor, Mesh scratch)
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

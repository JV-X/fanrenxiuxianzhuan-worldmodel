using System;
using System.Collections.Generic;
using UnityEngine;

/// <summary>紫灵双袖下的长披帛和窄飘带使用各自的柔性骨链。</summary>
public sealed class S4ZiLingStreamers
{
    const int Segments = 7;
    readonly Transform facing;
    readonly Chain[] chains;

    public S4ZiLingStreamers(Transform facing, Transform rig)
    {
        this.facing = facing;
        var bones = new Dictionary<string, Transform>();
        foreach (var node in rig.GetComponentsInChildren<Transform>())
            if (node.name.StartsWith("Left_Streamer_", StringComparison.Ordinal) ||
                node.name.StartsWith("Right_Streamer_", StringComparison.Ordinal) ||
                node.name.StartsWith("Left_Ribbon_", StringComparison.Ordinal) ||
                node.name.StartsWith("Right_Ribbon_", StringComparison.Ordinal))
                bones.Add(node.name, node);
        chains = new[]
        {
            new Chain("Left_Streamer", bones, facing, 1),
            new Chain("Right_Streamer", bones, facing, -1),
            new Chain("Left_Ribbon", bones, facing, 1),
            new Chain("Right_Ribbon", bones, facing, -1),
        };
    }

    public void Apply(float dt, float floorY, bool falling)
    {
        foreach (var chain in chains) chain.Apply(facing, dt, floorY, falling);
    }

    public void Reset()
    {
        foreach (var chain in chains) chain.Reset();
    }

    sealed class Chain
    {
        // 保留布面厚度和离地余量。末梢接地时，骨段以原长度沿地面弯出。
        const float FloorMargin = .060f;
        readonly Transform[] bones = new Transform[Segments];
        readonly Quaternion[] localRest = new Quaternion[Segments];
        readonly Quaternion[] facingRest = new Quaternion[Segments];
        readonly Vector3[] restAxis = new Vector3[Segments];
        readonly Vector3[] armAxis = new Vector3[Segments];
        readonly Vector3[] points = new Vector3[Segments + 1];
        readonly float[] lengths = new float[Segments];
        readonly Vector3 outward;
        readonly Transform arm;
        bool initialized;
        Quaternion previousFacing;

        public Chain(string prefix, Dictionary<string, Transform> nodes, Transform facing, int sign)
        {
            for (var index = 0; index < Segments; index++)
                bones[index] = nodes[$"{prefix}_{index}"];
            var tip = nodes[$"{prefix}_{Segments}"];
            arm = bones[0].parent;
            outward = facing.InverseTransformDirection(
                Vector3.ProjectOnPlane(bones[0].position - arm.parent.position, Vector3.up)).normalized;
            if (outward.sqrMagnitude < .5f)
                outward = Vector3.right * sign;
            for (var index = 0; index < Segments; index++)
            {
                var bone = bones[index];
                var next = index + 1 < Segments ? bones[index + 1] : tip;
                var segment = next.position - bone.position;
                localRest[index] = bone.localRotation;
                facingRest[index] = Quaternion.Inverse(facing.rotation) * bone.rotation;
                lengths[index] = segment.magnitude;
                restAxis[index] = facing.InverseTransformDirection(segment.normalized);
                armAxis[index] = arm.InverseTransformDirection(segment.normalized);
            }
        }

        public void Apply(Transform facing, float dt, float floorY, bool falling)
        {
            var anchor = bones[0].position;
            var anchorMotion = initialized ? Vector3.Distance(points[0], anchor) : 0;
            if (anchorMotion > .8f || Quaternion.Angle(previousFacing, facing.rotation) > 70f)
                initialized = false;
            previousFacing = facing.rotation;
            points[0] = anchor;
            var outside = facing.TransformDirection(outward);
            var drag = Mathf.Exp(-(falling ? 16f : 11f) * Mathf.Clamp(dt, .001f, .1f));

            for (var index = 0; index < Segments; index++)
            {
                var root = points[index];
                var rest = facing.TransformDirection(restAxis[index]);
                var attachment = index == 0 ? (falling ? .18f : .52f) : index == 1 ? .13f : 0f;
                var target = Vector3.Slerp(rest, arm.TransformDirection(armAxis[index]), attachment);
                var lag = initialized ? points[index + 1] - root : target * lengths[index];
                var axis = Vector3.Slerp(target, lag.normalized, drag);
                var height = floorY + FloorMargin;
                var length = lengths[index];
                if (root.y + axis.y * length < height)
                {
                    var vertical = Mathf.Clamp((height - root.y) / length, -.98f, .85f);
                    var across = Vector3.ProjectOnPlane(axis, Vector3.up);
                    var preferred = Vector3.ProjectOnPlane(rest, Vector3.up).normalized + outside * .85f;
                    var slide = (across + preferred * .45f).normalized;
                    axis = slide * Mathf.Sqrt(1 - vertical * vertical) + Vector3.up * vertical;
                }
                points[index + 1] = root + axis * length;

                var reference = facing.rotation * facingRest[index];
                if (index == 0)
                    reference = Quaternion.Slerp(reference, arm.rotation * localRest[0], attachment);
                var referenceAxis = reference * (Quaternion.Inverse(facingRest[index]) * restAxis[index]);
                bones[index].rotation = Quaternion.FromToRotation(referenceAxis, axis) * reference;
            }
            initialized = true;
        }

        public void Reset()
        {
            for (var index = 0; index < Segments; index++)
                bones[index].localRotation = localRest[index];
            initialized = false;
        }
    }
}

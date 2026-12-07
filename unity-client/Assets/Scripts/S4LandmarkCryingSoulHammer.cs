using System;
using System.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

internal sealed class S4LandmarkCryingSoulHammer
{
    public const int Damage = 24;
    public const float HeadOffset = .27f;
    public readonly SphereCollider Palm, Head;
    public readonly CapsuleCollider Handle;
    public readonly Rigidbody Body;
    public bool Held => Body.transform.parent == Palm.transform;
    public bool Spent { get; private set; }

    S4LandmarkCryingSoulHammer(SphereCollider palm, SphereCollider head, CapsuleCollider handle, Rigidbody body)
    {
        Palm = palm;
        Head = head;
        Handle = handle;
        Body = body;
    }

    public float ContactDepth => Overlap(Palm, Handle, out var depth) ? depth : 0;
    public Vector3 GripPoint => Handle.transform.TransformPoint(Handle.center);
    public Vector3 HeadPoint => Head.transform.TransformPoint(Head.center);

    public static (Vector3 handle, Quaternion rotation, Vector3 target, Vector3 dropTarget) Calibrate(
        GameObject model, AnimationClip clip, Transform hand, Vector3 palmOffset)
    {
        const float step = 1f / 24;
        var axis = Quaternion.Euler(78, 0, 21);
        clip.SampleAnimation(model, 12 * step);
        var grip = hand.TransformPoint(palmOffset);
        var rotation = hand.rotation * axis;
        clip.SampleAnimation(model, 35 * step);
        var target = hand.TransformPoint(palmOffset) + hand.rotation * axis * (Vector3.up * HeadOffset);
        clip.SampleAnimation(model, 20 * step);
        var drop = hand.TransformPoint(palmOffset) + hand.rotation * axis * (Vector3.up * HeadOffset) - Vector3.up * .24f;
        return (grip, rotation, target, drop);
    }

    public void IgnorePhysicalContacts(Collider other)
    {
        Physics.IgnoreCollision(Head, other);
        Physics.IgnoreCollision(Handle, other);
    }

    public bool TryGrip(bool requested)
    {
        if (!requested || Held || ContactDepth <= 0)
            return false;
        Body.isKinematic = true;
        Body.useGravity = false;
        Body.transform.SetParent(Palm.transform, true);
        Spent = false;
        return true;
    }

    public void Release()
    {
        if (!Held)
            return;
        Body.transform.SetParent(null, true);
        Body.isKinematic = false;
        Body.useGravity = true;
    }

    public bool TryHit(Receiver receiver, Vector3 previous, bool attackRequested, float dt, out bool contact)
    {
        var difference = HeadPoint - previous;
        var speed = difference.magnitude / dt;
        var trace = speed > .02f ? Physics.SphereCastAll(previous, Head.radius, difference.normalized,
            difference.magnitude, Physics.AllLayers, QueryTriggerInteraction.Ignore) : Array.Empty<RaycastHit>();
        var crossed = trace.FirstOrDefault(hit => hit.collider == receiver.Collider);
        contact = crossed.collider || Overlap(Head, receiver.Collider, out _);
        if (!contact || !Held || Spent || !attackRequested || speed < .15f)
            return false;
        Spent = true;
        var at = crossed.collider ? crossed.point : receiver.Collider.ClosestPoint(HeadPoint);
        receiver.TakeHit(difference.normalized, at);
        return true;
    }

    static bool Overlap(Collider first, Collider second, out float depth) => Physics.ComputePenetration(
        first, first.transform.position, first.transform.rotation, second, second.transform.position,
        second.transform.rotation, out _, out depth);

    public sealed class Receiver
    {
        public readonly Rigidbody Body;
        public readonly SphereCollider Collider;
        readonly MeshRenderer face;
        readonly Material hitMaterial;
        public int Health { get; private set; } = 100;
        public Vector3 ImpulsePoint { get; private set; }

        public Receiver(Rigidbody body, SphereCollider collider, MeshRenderer face, Material hitMaterial)
        {
            Body = body;
            Collider = collider;
            this.face = face;
            this.hitMaterial = hitMaterial;
        }

        public void TakeHit(Vector3 direction, Vector3 at)
        {
            Health -= Damage;
            ImpulsePoint = at;
            Body.AddForceAtPosition(direction * .35f, at, ForceMode.Impulse);
            if (face)
                face.sharedMaterial = hitMaterial;
        }
    }

    public static S4LandmarkCryingSoulHammer Create(SphereCollider palm, Vector3 position, Quaternion rotation, Material[] mats)
    {
        var root = new GameObject("Gold patterned hammer");
        root.transform.SetPositionAndRotation(position, rotation);
        var body = root.AddComponent<Rigidbody>();
        body.isKinematic = true;
        body.useGravity = false;
        body.mass = .18f;
        var handle = root.AddComponent<CapsuleCollider>();
        handle.radius = .016f;
        handle.height = .105f;
        var strike = new GameObject("Hammer head volume");
        strike.transform.SetParent(root.transform, false);
        strike.transform.localPosition = Vector3.up * HeadOffset;
        var head = strike.AddComponent<SphereCollider>();
        head.radius = .115f;
        if (mats != null)
        {
            Part(root.transform, PrimitiveType.Cylinder, "Dark shaft", Vector3.up * .081f, new Vector3(.030f, .191f, .030f), mats[1]);
            for (var index = 0; index < 9; index++)
                Part(root.transform, PrimitiveType.Cylinder, "Gold shaft wrap", Vector3.up * (-.08f + index * .034f), new Vector3(.033f, .003f, .033f), mats[0])
                    .transform.localRotation = Quaternion.Euler(0, 0, index % 2 == 0 ? 24 : -24);
            var centerpiece = Part(strike.transform, PrimitiveType.Cylinder, "Gold hammer crown", Vector3.zero, new Vector3(.19f, .105f, .19f), mats[0]);
            centerpiece.transform.localRotation = Quaternion.Euler(0, 0, 90);
            for (var side = -1; side <= 1; side += 2)
            {
                Part(strike.transform, PrimitiveType.Sphere, "Indigo inset", Vector3.right * (.105f * side), new Vector3(.020f, .13f, .13f), mats[1]);
                Part(strike.transform, PrimitiveType.Sphere, "Gold rim center", Vector3.right * (.114f * side), new Vector3(.013f, .06f, .06f), mats[0]);
            }
        }
        return new S4LandmarkCryingSoulHammer(palm, head, handle, body);
    }

    public static Receiver CreateTarget(Vector3 position, Material[] mats)
    {
        var node = new GameObject("Hammer target volume");
        node.transform.position = position;
        var body = node.AddComponent<Rigidbody>();
        body.useGravity = false;
        body.mass = .45f;
        body.linearDamping = 1.6f;
        var radius = node.AddComponent<SphereCollider>();
        radius.radius = .10f;
        var face = mats == null ? null : Part(node.transform, PrimitiveType.Sphere, "Target stone body",
            Vector3.zero, Vector3.one * .20f, mats[2]).GetComponent<MeshRenderer>();
        return new Receiver(body, radius, face, mats?[4]);
    }

    public static GameObject Part(Transform parent, PrimitiveType shape, string name, Vector3 position, Vector3 scale, Material mat)
    {
        var mesh = GameObject.CreatePrimitive(shape);
        mesh.name = name;
        mesh.transform.SetParent(parent, false);
        mesh.transform.localPosition = position;
        mesh.transform.localScale = scale;
        mesh.GetComponent<MeshRenderer>().sharedMaterial = mat;
        Object.DestroyImmediate(mesh.GetComponent<Collider>());
        return mesh;
    }

    public static Material[] CreateMaterials(Shader includedShader)
    {
        var colors = new[] { new Color(.79f, .48f, .10f), new Color(.11f, .095f, .20f),
            new Color(.33f, .41f, .54f), new Color(.20f, .24f, .30f), new Color(.94f, .24f, .09f) };
        return colors.Select(color =>
        {
            // 沿用模型已经收入 Player 的 glTF 着色器和默认纹理。
            var material = new Material(includedShader) { color = color };
            material.SetFloat("metallicFactor", .15f);
            material.SetFloat("roughnessFactor", .65f);
            return material;
        }).ToArray();
    }

}

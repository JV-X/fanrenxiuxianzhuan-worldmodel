using System;
using System.Linq;
using UnityEngine;

public sealed partial class CryingSoulCheck
{
    sealed class HammerInteraction
    {
        public const int Damage = 24;
        public readonly SphereCollider Palm, Head;
        public readonly CapsuleCollider Handle;
        public readonly Rigidbody Body;
        public bool Held => Body.transform.parent == Palm.transform;
        public bool Spent { get; private set; }

        public HammerInteraction(SphereCollider palm, SphereCollider head, CapsuleCollider handle, Rigidbody body)
        {
            Palm = palm;
            Head = head;
            Handle = handle;
            Body = body;
        }

        public float ContactDepth => Overlap(Palm, Handle, out var depth) ? depth : 0;
        public Vector3 GripPoint => Handle.transform.TransformPoint(Handle.center);
        public Vector3 HeadPoint => Head.transform.TransformPoint(Head.center);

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

        public bool TryHit(HammerReceiver receiver, Vector3 previous, bool attackRequested, float dt, out bool contact)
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
    }

    sealed class HammerReceiver
    {
        public readonly Rigidbody Body;
        public readonly SphereCollider Collider;
        readonly MeshRenderer face;
        readonly Material hitMaterial;
        public int Health { get; private set; } = 100;
        public Vector3 ImpulsePoint { get; private set; }

        public HammerReceiver(Rigidbody body, SphereCollider collider, MeshRenderer face, Material hitMaterial)
        {
            Body = body;
            Collider = collider;
            this.face = face;
            this.hitMaterial = hitMaterial;
        }

        public void TakeHit(Vector3 direction, Vector3 at)
        {
            Health -= HammerInteraction.Damage;
            ImpulsePoint = at;
            Body.AddForceAtPosition(direction * .35f, at, ForceMode.Impulse);
            if (face)
                face.sharedMaterial = hitMaterial;
        }
    }
}

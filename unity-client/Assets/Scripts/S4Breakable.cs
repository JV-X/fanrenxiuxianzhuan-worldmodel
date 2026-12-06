using System;
using UnityEngine;

public sealed class S4Breakable : MonoBehaviour
{
    public enum BreakageState
    {
        Intact,
        Burning,
        Fractured,
        BurningFractured
    }

    [Serializable]
    public sealed class DebrisPiece
    {
        public Rigidbody body;
        public Collider collider;
        public LODGroup intactLod;
        public LODGroup burningLod;
        public GameObject flame;
        public bool IsBurning { get; set; }
    }

    [SerializeField] Collider solidCollider;
    [SerializeField] LODGroup intactVisual;
    [SerializeField] LODGroup burningVisual;
    [SerializeField] GameObject intactFire;
    [SerializeField] DebrisPiece[] pieces = Array.Empty<DebrisPiece>();
    [SerializeField, Min(.05f)] float spreadRadius = .85f;

    float nextSpread;
    float releaseShardCollisions = float.PositiveInfinity;

    public BreakageState State { get; private set; }
    public Collider IntactCollider => solidCollider;
    public LODGroup IntactLod => intactVisual;
    public LODGroup BurningLod => burningVisual;
    public GameObject IntactFire => intactFire;
    public DebrisPiece[] Pieces => pieces;
    public event Action<S4Breakable, Rigidbody> Ignited;

    public int VisibleFlames
    {
        get
        {
            if (intactFire.activeInHierarchy)
                return 1;
            var count = 0;
            foreach (var piece in pieces)
                if (piece.flame.activeInHierarchy)
                    count++;
            return count;
        }
    }

    public void Configure(Collider collider, LODGroup intact, LODGroup burning,
        GameObject fire, DebrisPiece[] debris, float fireRadius)
    {
        solidCollider = collider;
        intactVisual = intact;
        burningVisual = burning;
        intactFire = fire;
        pieces = debris;
        spreadRadius = fireRadius;
        UpdateVisibility();
    }

    public bool Ignite() => Ignite(null, null, null);

    public bool IgniteAt(Collider target) => target && Ignite(null, null, target);

    bool Ignite(S4Breakable source, Rigidbody debris, Collider target)
    {
        if (State == BreakageState.Burning)
            return false;
        if (State == BreakageState.Intact)
        {
            if (target && target != solidCollider)
                return false;
            State = BreakageState.Burning;
        }
        else
        {
            var changed = false;
            foreach (var piece in pieces)
            {
                if (piece.IsBurning || (target && piece.collider != target))
                    continue;
                piece.IsBurning = true;
                changed = true;
            }
            if (!changed)
                return false;
            State = BreakageState.BurningFractured;
        }
        UpdateVisibility();
        Ignited?.Invoke(source, debris);
        return true;
    }

    public bool Shatter(Vector3 direction, float impactSpeed)
    {
        if (pieces.Length == 0 || State == BreakageState.Fractured || State == BreakageState.BurningFractured)
            return false;
        var center = solidCollider.bounds.center;
        var burning = State == BreakageState.Burning;
        State = burning ? BreakageState.BurningFractured : BreakageState.Fractured;
        foreach (var piece in pieces)
            piece.IsBurning = burning;
        UpdateVisibility();
        IgnoreShardCollisions(true);
        releaseShardCollisions = Time.fixedTime + .14f;
        nextSpread = Time.fixedTime + .1f;

        direction = Vector3.ProjectOnPlane(direction, Vector3.up).normalized;
        foreach (var piece in pieces)
        {
            var outward = Vector3.ProjectOnPlane(piece.body.position - center, Vector3.up).normalized;
            piece.body.AddForce(direction * impactSpeed + outward * 1.25f + Vector3.up * 1.65f,
                ForceMode.VelocityChange);
            var spin = Vector3.Cross(Vector3.up, outward + direction) * 2.4f;
            piece.body.angularVelocity = Vector3.ClampMagnitude(spin, piece.body.maxAngularVelocity);
        }
        return true;
    }

    void UpdateVisibility()
    {
        var broken = State == BreakageState.Fractured || State == BreakageState.BurningFractured;
        var burning = State == BreakageState.Burning || State == BreakageState.BurningFractured;
        solidCollider.enabled = !broken;
        intactVisual.gameObject.SetActive(!broken && !burning);
        burningVisual.gameObject.SetActive(!broken && burning);
        intactFire.SetActive(!broken && burning);
        foreach (var piece in pieces)
        {
            piece.intactLod.gameObject.SetActive(!piece.IsBurning);
            piece.burningLod.gameObject.SetActive(piece.IsBurning);
            piece.flame.SetActive(piece.IsBurning);
            piece.body.gameObject.SetActive(broken);
        }
    }

    void IgnoreShardCollisions(bool ignored)
    {
        for (var i = 0; i < pieces.Length; i++)
            for (var j = i + 1; j < pieces.Length; j++)
                Physics.IgnoreCollision(pieces[i].collider, pieces[j].collider, ignored);
    }

    void FixedUpdate()
    {
        var now = Time.fixedTime;
        if (now >= releaseShardCollisions)
        {
            IgnoreShardCollisions(false);
            releaseShardCollisions = float.PositiveInfinity;
        }
        if (State != BreakageState.BurningFractured || now < nextSpread)
            return;
        nextSpread = now + .10f;
        foreach (var piece in pieces)
        {
            if (!piece.IsBurning)
                continue;
            foreach (var hit in Physics.OverlapSphere(piece.collider.bounds.center, spreadRadius, ~0, QueryTriggerInteraction.Ignore))
            {
                var neighbor = hit.GetComponentInParent<S4Breakable>();
                if (neighbor && hit != piece.collider)
                    neighbor.Ignite(this, piece.body, hit);
            }
        }
    }
}

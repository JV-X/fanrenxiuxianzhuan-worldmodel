using UnityEngine;

public sealed partial class S4LandmarkCryingSoul
{
    public bool hammerEnabled;
    public Collider hammerVisitor;
    internal S4LandmarkCryingSoulHammer hammer { get; private set; }
    internal S4LandmarkCryingSoulHammer.Receiver hammerTarget { get; private set; }
    internal float GripTime { get; private set; }
    internal float GripDepth { get; private set; }
    internal float HitTime { get; private set; }
    internal float ReleasedAt { get; private set; }
    internal int HitCount { get; private set; }
    internal int HeadContactSamples { get; private set; }
    Material[] hammerMaterials;
    Vector3 lastHead;

    void PrepareHammer()
    {
        var level = levels[0];
        hammerMaterials ??= S4LandmarkCryingSoulHammer.CreateMaterials(level.skin.sharedMaterials[0].shader);
        var placement = S4LandmarkCryingSoulHammer.Calibrate(level.model, level.clip, level.hand, level.palm.center);
        ResetPose();
        hammer = S4LandmarkCryingSoulHammer.Create(level.palm, placement.handle, placement.rotation, hammerMaterials);
        hammerTarget = S4LandmarkCryingSoulHammer.CreateTarget(placement.target, hammerMaterials);
        hammer.IgnorePhysicalContacts(hammerTarget.Collider);
        foreach (var candidate in levels)
            hammer.IgnorePhysicalContacts(candidate.palm);
        if (hammerVisitor)
        {
            hammer.IgnorePhysicalContacts(hammerVisitor);
            Physics.IgnoreCollision(hammerTarget.Collider, hammerVisitor);
        }
        Physics.SyncTransforms();
        lastHead = hammer.HeadPoint;
    }

    void AdvanceHammer(float step)
    {
        Physics.SyncTransforms();
        var depth = hammer.ContactDepth;
        if (GripTime == 0 && hammer.TryGrip(elapsed <= 16f / 24f))
        {
            GripTime = elapsed;
            GripDepth = depth;
        }
        if (elapsed >= 1.9999f)
            ReleaseHammer();
        if (hammer.TryHit(hammerTarget, lastHead, elapsed is >= 1.04f and <= 2.17f, step, out var contact))
        {
            HitTime = elapsed;
            HitCount++;
        }
        if (contact)
            HeadContactSamples++;
        lastHead = hammer.HeadPoint;
    }

    public bool ReleaseHammer()
    {
        if (hammer == null || !hammer.Held)
            return false;
        hammer.Release();
        ReleasedAt = elapsed;
        return true;
    }

    void ClearHammer()
    {
        if (hammer != null)
        {
            hammer.Body.gameObject.SetActive(false);
            hammerTarget.Body.gameObject.SetActive(false);
            Destroy(hammer.Body.gameObject);
            Destroy(hammerTarget.Body.gameObject);
            hammer = null;
            hammerTarget = null;
        }
        GripTime = GripDepth = HitTime = ReleasedAt = 0;
        HitCount = HeadContactSamples = 0;
    }
}

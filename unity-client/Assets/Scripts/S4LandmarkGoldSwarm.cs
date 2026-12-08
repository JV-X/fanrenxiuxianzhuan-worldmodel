using System;
using UnityEngine;

public sealed class S4LandmarkGoldSwarm : MonoBehaviour
{
    [Serializable]
    public sealed class Level
    {
        public GameObject instance;
        public AnimationClip gather, dash;
        public GoldSwarmInputs.Level source;
        [NonSerialized] public Transform[] bodies, wings;
        [NonSerialized] public GoldSwarmDust dust;
    }

    public const float TriggerRadius = 3.5f;
    public const float ClipSeconds = 4f;
    public Level[] levels;
    public Material dustMaterial;
    public Transform origin;
    public string scope;
    public int ActiveLod { get; private set; } = -1;
    public float Age { get; private set; }
    public bool Playing => ActiveLod >= 0;
    public bool Dashing => Age >= ClipSeconds;
    public bool Ready(Vector3 feet)
    {
        var offset = feet - transform.position;
        return Mathf.Abs(offset.y) < 1f && new Vector2(offset.x, offset.z).sqrMagnitude <= TriggerRadius * TriggerRadius;
    }

    public bool TryBegin(Vector3 feet, Transform view)
    {
        if (Playing || !Ready(feet))
            return false;
        Sample(view);
        return true;
    }

    public void Advance(float seconds, Transform view)
    {
        if (!Playing)
            return;
        Age += seconds;
        if (Age >= 2 * ClipSeconds - .0001f)
        {
            ResetSwarm();
            return;
        }
        Sample(view);
    }

    public void ResetSwarm()
    {
        if (Playing)
            SetVisible(ActiveLod, false);
        ActiveLod = -1;
        Age = 0;
    }

    void Sample(Transform view)
    {
        var range = Vector3.Distance(view.position, origin.position);
        var lod = range <= 13f ? 0 : range <= 21f ? 1 : 2;
        if (ActiveLod != lod)
        {
            if (Playing)
                SetVisible(ActiveLod, false);
            ActiveLod = lod;
        }
        var level = levels[lod];
        if (level.dust == null)
        {
            (level.bodies, level.wings) = GoldSwarmMotionCheck.Bind(level.instance, level.source.count);
            level.dust = new GoldSwarmDust(level.bodies, dustMaterial);
        }

        SetVisible(lod, true);
        var clip = Dashing ? level.dash : level.gather;
        level.dust.Sample(level.instance, clip, Age - (Dashing ? ClipSeconds : 0), view);
    }

    void SetVisible(int index, bool visible)
    {
        var level = levels[index];
        level.instance.SetActive(visible);
        level.dust.Visible = visible;
    }

    void OnDestroy()
    {
        foreach (var level in levels)
            level.dust?.Dispose();
    }
}

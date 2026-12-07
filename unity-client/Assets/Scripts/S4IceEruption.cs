using System;
using UnityEngine;

[DisallowMultipleComponent]
public sealed class S4IceEruption : MonoBehaviour
{
    public const float Duration = 1.6f;

    struct Fragment
    {
        public Transform node;
        public MeshRenderer renderer;
        public Vector3 position, scale, direction;
        public Quaternion rotation;
        public float distance, spin;
        public bool stone;
    }

    Fragment[] fragments;
    float elapsed;
    public bool IsPlaying { get; private set; }

    void Awake() => Bind();
    void Update() => Advance(Time.deltaTime);
    void OnDisable() => StopEffect();

    public void Bind()
    {
        if (fragments != null)
            return;
        var burst = Array.Find(GetComponentsInChildren<Transform>(true), node => node.name == "BurstOrigin");
        if (!burst)
            throw new InvalidOperationException("乾蓝冰焰爆散件缺少 BurstOrigin 挂点");
        var meshes = burst.GetComponentsInChildren<MeshRenderer>(true);
        fragments = new Fragment[meshes.Length];
        for (var i = 0; i < meshes.Length; i++)
        {
            var node = meshes[i].transform;
            var stone = node.name.StartsWith("StoneChip", StringComparison.Ordinal);
            var direction = node.localPosition.normalized;
            fragments[i] = new Fragment {
                node = node, renderer = meshes[i], position = node.localPosition,
                rotation = node.localRotation, scale = node.localScale, direction = direction,
                stone = stone, distance = (stone ? 1.05f : 1.7f) + .3f * Mathf.Abs(direction.x),
                spin = direction.z >= 0 ? 176f : -213f
            };
        }
        StopEffect();
    }

    public void Play()
    {
        Bind();
        StopEffect();
        IsPlaying = true;
        foreach (var bit in fragments)
            bit.renderer.enabled = true;
    }

    public void Advance(float deltaSeconds)
    {
        if (!IsPlaying)
            return;
        elapsed = Mathf.Clamp(elapsed + Mathf.Max(0f, deltaSeconds), 0f, Duration);
        if (elapsed >= Duration)
        {
            StopEffect();
            return;
        }
        var t = elapsed / Duration;
        var travel = 1 - (1 - t) * (1 - t);
        var shrink = 1 - Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(.58f, 1f, t));
        foreach (var bit in fragments)
        {
            var lift = bit.stone ? .58f * t - .85f * t * t : 0f;
            bit.node.localPosition = bit.position + bit.direction * (bit.distance * travel) + Vector3.up * lift;
            if (bit.stone)
                bit.node.localRotation = bit.rotation * Quaternion.AngleAxis(bit.spin * t, new Vector3(.4f, 1f, .25f));
            bit.node.localScale = bit.scale * shrink;
        }
    }

    public void StopEffect()
    {
        IsPlaying = false;
        elapsed = 0f;
        if (fragments == null)
            return;
        foreach (var bit in fragments)
        {
            bit.renderer.enabled = false;
            bit.node.localPosition = bit.position;
            bit.node.localRotation = bit.rotation;
            bit.node.localScale = bit.scale;
        }
    }
}

using System;
using UnityEngine;
using UnityEngine.Rendering;

[DisallowMultipleComponent]
public sealed class S4HuanglingDing : MonoBehaviour
{
    public const float Duration = 2.8f;
    const int Filaments = 20, Samples = 24, Motes = 152;
    [SerializeField] Material lightMaterial;
    readonly Vector3[] points = new Vector3[Samples];
    readonly ParticleSystem.Particle[] specks = new ParticleSystem.Particle[Motes];
    readonly LineRenderer[] ribbons = new LineRenderer[Filaments];
    Transform effectAnchor;
    GameObject field;
    ParticleSystem gold;
    Vector3 restPosition, restScale;
    float elapsed;

    public bool IsPlaying { get; private set; }

    public void Bind(Material material)
    {
        if (!material)
            throw new ArgumentNullException(nameof(material));
        lightMaterial = material;
        if (field)
        {
            foreach (var ribbon in ribbons)
                ribbon.sharedMaterial = material;
            gold.GetComponent<ParticleSystemRenderer>().sharedMaterial = material;
            return;
        }
        effectAnchor = Array.Find(GetComponentsInChildren<Transform>(true), t => t.name == "TripodVfx");
        if (!effectAnchor)
            throw new InvalidOperationException("黄灵鼎缺少 TripodVfx 挂点");
        field = new GameObject("HuanglingField");
        field.layer = gameObject.layer;
        field.transform.SetParent(effectAnchor, false);
        for (var i = 0; i < ribbons.Length; i++)
        {
            var node = new GameObject($"JadeFilament{i:00}") { layer = gameObject.layer };
            node.transform.SetParent(field.transform, false);
            var line = node.AddComponent<LineRenderer>();
            line.useWorldSpace = false;
            line.positionCount = Samples;
            line.sharedMaterial = material;
            line.shadowCastingMode = ShadowCastingMode.Off;
            line.receiveShadows = false;
            line.widthCurve = new AnimationCurve(new Keyframe(0, .16f), new Keyframe(.26f, 1f), new Keyframe(1, .035f));
            line.startColor = Color.Lerp(new Color(.06f, .91f, .44f, .84f), new Color(.09f, .76f, 1f, .85f), (i % 5) / 4f);
            line.endColor = new Color(.17f, .88f, .70f, .10f);
            ribbons[i] = line;
        }
        gold = field.AddComponent<ParticleSystem>();
        gold.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
        var main = gold.main;
        main.playOnAwake = false;
        main.maxParticles = Motes;
        main.simulationSpace = ParticleSystemSimulationSpace.Local;
        main.scalingMode = ParticleSystemScalingMode.Hierarchy;
        var emission = gold.emission;
        emission.enabled = false;
        gold.GetComponent<ParticleSystemRenderer>().sharedMaterial = material;
        field.SetActive(false);
    }

    public void Play()
    {
        if (!field)
            Bind(lightMaterial);
        StopEffect();
        restPosition = transform.localPosition;
        restScale = transform.localScale;
        elapsed = 0f;
        field.SetActive(true);
        IsPlaying = true;
        Advance(0);
    }

    void Update() => Advance(Time.deltaTime);
    void OnDisable() => StopEffect();

    public void Advance(float deltaSeconds)
    {
        if (!IsPlaying)
            return;
        elapsed += Mathf.Max(0f, deltaSeconds);
        if (elapsed >= Duration)
        {
            StopEffect();
            return;
        }
        var rise = Mathf.SmoothStep(0, 1, elapsed / .83f);
        var release = 1 - Mathf.SmoothStep(0, 1, Mathf.InverseLerp(2.05f, Duration, elapsed));
        var amount = rise * release;
        transform.localPosition = restPosition + Vector3.up * (.18f * restScale.y * amount);
        transform.localScale = restScale * (1f + .62f * amount);
        var spread = .07f + .39f * amount;
        for (var i = 0; i < ribbons.Length; i++)
        {
            var phase = Mathf.PI * 2f * i / Filaments;
            ribbons[i].widthMultiplier = (.009f + .0028f * (i % 5)) * amount;
            for (var j = 0; j < Samples; j++)
            {
                var u = j / (float)(Samples - 1);
                var angle = phase + .46f * Mathf.Sin(u * 7f + phase - elapsed * 2.4f) * u;
                var radius = .10f + u * spread;
                points[j] = new Vector3(radius * Mathf.Cos(angle), -.085f + u * (.12f * Mathf.Sin(phase * 3 + u * 4 - elapsed)),
                    radius * Mathf.Sin(angle));
            }
            ribbons[i].SetPositions(points);
        }
        for (var i = 0; i < specks.Length; i++)
        {
            var stream = i % 3;
            var u = Mathf.Repeat(i * .618034f + elapsed * (.43f + .07f * stream), 1f);
            var phase = stream * Mathf.PI * 2f / 3f + .37f * Mathf.Sin(5f * u - elapsed) + .09f * Mathf.Sin(i * 1.37f);
            var radius = .11f + u * spread;
            var height = -.065f + .11f * u * Mathf.Cos(phase * 2 + u * 3) + .013f * Mathf.Cos(i * 2.2f);
            specks[i].position = new Vector3(radius * Mathf.Cos(phase), height, radius * Mathf.Sin(phase));
            specks[i].startColor = new Color(1, .58f + .33f * u, .10f, amount);
            specks[i].startSize = (.004f + .004f * Mathf.Abs(Mathf.Sin(i * 1.73f))) * amount;
            specks[i].startLifetime = specks[i].remainingLifetime = 10f;
        }
        gold.SetParticles(specks, specks.Length);
    }

    public void StopEffect()
    {
        if (!IsPlaying)
            return;
        IsPlaying = false;
        gold.Clear(false);
        field.SetActive(false);
        transform.localPosition = restPosition;
        transform.localScale = restScale;
    }
}

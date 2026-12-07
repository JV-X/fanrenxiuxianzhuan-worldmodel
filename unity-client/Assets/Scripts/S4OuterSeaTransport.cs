using System;
using UnityEngine;

[DisallowMultipleComponent]
public sealed class S4OuterSeaTransport : MonoBehaviour
{
    public const float Duration = 2.4f;
    static readonly string[] RingNames = { "OuterRingPivot", "MiddleRingPivot", "InnerRingPivot" };
    static readonly float[] RingAngles = { 47f, -81f, 123f };

    readonly Transform[] rings = new Transform[3];
    readonly Quaternion[] restRotations = new Quaternion[3];
    Transform beam;
    Renderer[] lights;
    Vector3 restScale;
    float elapsed;

    public Transform ArrivalPoint { get; private set; }
    public bool IsActive { get; private set; }

    void Awake() => Bind();
    void Update() => Advance(Time.deltaTime);
    void OnDisable() => StopEffect();

    public void Bind()
    {
        if (lights != null)
            return;

        var parts = GetComponentsInChildren<Transform>(true);
        Transform Find(string label) => Array.Find(parts, node => node.name == label)
            ?? throw new InvalidOperationException($"传送阵台缺少挂点 {label}");

        ArrivalPoint = Find("ArrivalPoint");
        beam = Find("BeamOrigin");
        restScale = beam.localScale;
        for (var i = 0; i < rings.Length; i++)
        {
            rings[i] = Find(RingNames[i]);
            restRotations[i] = rings[i].localRotation;
        }
        lights = beam.GetComponentsInChildren<Renderer>(true);
        StopEffect();
    }

    public void Activate()
    {
        Bind();
        StopEffect();
        IsActive = true;
        SetPulse(0f);
        foreach (var light in lights)
            light.enabled = true;
    }

    public void Advance(float deltaSeconds)
    {
        if (!IsActive)
            return;
        elapsed += Mathf.Max(0f, deltaSeconds);
        if (elapsed >= Duration)
            StopEffect();
        else
            SetPulse(Mathf.Sin(Mathf.PI * elapsed / Duration));
    }

    void SetPulse(float amount)
    {
        var radius = Mathf.SmoothStep(.025f, 1f, amount);
        beam.localScale = Vector3.Scale(restScale, new Vector3(radius, Mathf.Lerp(.05f, 1f, amount), radius));
        for (var i = 0; i < rings.Length; i++)
            rings[i].localRotation = restRotations[i] * Quaternion.AngleAxis(RingAngles[i] * amount, Vector3.up);
    }

    public void StopEffect()
    {
        IsActive = false;
        elapsed = 0f;
        if (lights == null)
            return;
        foreach (var light in lights)
            light.enabled = false;
        beam.localScale = restScale;
        for (var i = 0; i < rings.Length; i++)
            rings[i].localRotation = restRotations[i];
    }
}

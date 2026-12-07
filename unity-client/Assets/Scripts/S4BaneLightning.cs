using UnityEngine;
using UnityEngine.Rendering;

[DisallowMultipleComponent]
public sealed class S4BaneLightning : MonoBehaviour
{
    const int NetMeridians = 9;
    const int NetParallels = 6;
    const int NetSamples = 36;
    const int BoltSamples = 17;
    const int ForkCount = 5;
    const float BoltSeconds = .24f;
    const float EndSeconds = 1.45f;

    [SerializeField] Material lightMaterial;
    [SerializeField, Min(.1f)] float netRadius = 1.15f;
    LineRenderer[] tendrils;
    LineRenderer[] net;
    readonly Vector3[] backbone = new Vector3[BoltSamples];
    Transform caster;
    Transform captive;
    float start;

    public void Play(Transform launch, Transform target, Material material = null)
    {
        if (!launch || !target || (!material && !lightMaterial))
            throw new System.ArgumentException("辟邪神雷需要发射挂点、目标变换与光效材质");
        caster = launch;
        captive = target;
        if (material)
            lightMaterial = material;
        tendrils ??= MakeGroup("Bolt", ForkCount + 1);
        net ??= MakeGroup("Net", NetMeridians + NetParallels);
        foreach (var line in tendrils)
            line.sharedMaterial = lightMaterial;
        foreach (var line in net)
            line.sharedMaterial = lightMaterial;
        start = Time.time;
        Sample(0f);
    }

    void Update()
    {
        if (tendrils != null)
            Sample(Time.time - start);
    }

    public void Sample(float seconds)
    {
        if (tendrils == null)
            return;
        var bolt = caster && captive && seconds >= 0 && seconds < BoltSeconds;
        var cage = caster && captive && seconds >= BoltSeconds && seconds < EndSeconds;
        foreach (var line in tendrils)
            line.enabled = bolt;
        foreach (var line in net)
            line.enabled = cage;
        if (bolt)
            ShowBolt(seconds);
        if (cage)
            ShowNet(seconds);
    }

    LineRenderer[] MakeGroup(string label, int count)
    {
        var lines = new LineRenderer[count];
        for (var i = 0; i < lines.Length; i++)
        {
            var node = new GameObject($"Lightning{label}{i}");
            node.transform.SetParent(transform, false);
            node.layer = gameObject.layer;
            var line = node.AddComponent<LineRenderer>();
            line.sharedMaterial = lightMaterial;
            line.useWorldSpace = true;
            line.shadowCastingMode = ShadowCastingMode.Off;
            line.receiveShadows = false;
            line.startColor = new Color(1f, .94f, .64f);
            line.endColor = new Color(1f, .78f, .32f);
            lines[i] = line;
        }
        return lines;
    }

    void ShowBolt(float time)
    {
        var origin = caster.position;
        var destination = captive.position;
        var offset = destination - origin;
        var axis = offset.sqrMagnitude > .0001f ? offset.normalized : caster.forward;
        var across = Vector3.Cross(axis, Mathf.Abs(axis.y) > .9f ? Vector3.right : Vector3.up).normalized;
        var vertical = Vector3.Cross(axis, across);
        var tick = Mathf.FloorToInt(34f * time);
        for (var i = 0; i < backbone.Length; i++)
        {
            var t = (float)i / (backbone.Length - 1);
            var noise = across * Variation(i, tick) + vertical * Variation(i + 32, tick);
            backbone[i] = Vector3.Lerp(origin, destination, t) + noise * (Mathf.Sin(Mathf.PI * t) * .26f);
        }
        SetLine(tendrils[0], backbone.Length, .068f, .042f, false);
        tendrils[0].SetPositions(backbone);
        for (var branch = 0; branch < ForkCount; branch++)
        {
            var first = 2 + branch * 2;
            var side = (branch % 2 == 0 ? 1 : -1) * across + .48f * vertical;
            var line = tendrils[branch + 1];
            const int points = 8;
            SetLine(line, points, .041f, .008f, false);
            for (var p = 0; p < points; p++)
            {
                var fraction = (float)p / (points - 1);
                line.SetPosition(p, backbone[first] + fraction *
                    (axis * .62f + side * (.28f + .64f * fraction) + vertical * (.24f * Variation(p + branch, tick))));
            }
        }
    }

    void ShowNet(float time)
    {
        var tick = Mathf.FloorToInt(21f * time);
        var elapsed = time - BoltSeconds;
        var center = captive.position;
        var radius = netRadius * Mathf.Lerp(1.15f, 1f, Mathf.Clamp01(4f * elapsed));
        var width = Mathf.Lerp(.035f, .008f, Mathf.InverseLerp(.72f, EndSeconds, time));
        for (var strand = 0; strand < net.Length; strand++)
        {
            var line = net[strand];
            SetLine(line, NetSamples, width, width, true);
            var meridian = strand < NetMeridians;
            var longitude = strand * Mathf.PI / NetMeridians + .15f * time;
            var latitude = Mathf.PI * ((strand - NetMeridians + 1f) / (NetParallels + 1f) - .5f);
            for (var index = 0; index < NetSamples; index++)
            {
                var angle = 2f * Mathf.PI * index / NetSamples;
                var direction = meridian
                    ? new Vector3(Mathf.Cos(longitude) * Mathf.Cos(angle), Mathf.Sin(angle), Mathf.Sin(longitude) * Mathf.Cos(angle))
                    : new Vector3(Mathf.Cos(latitude) * Mathf.Cos(angle), Mathf.Sin(latitude), Mathf.Cos(latitude) * Mathf.Sin(angle));
                var crackle = 1f + .044f * Variation(index + strand * NetSamples, tick);
                line.SetPosition(index, center + direction * (radius * crackle));
            }
        }
    }

    static float Variation(int point, int tick)
    {
        var x = Mathf.Sin(point * 252.871f + tick * 68.233f) * 43758.547f;
        return 2f * (x - Mathf.Floor(x)) - 1f;
    }

    static void SetLine(LineRenderer line, int count, float first, float last, bool loop)
    {
        line.loop = loop;
        line.positionCount = count;
        line.startWidth = first;
        line.endWidth = last;
    }
}

using System;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class GoldSwarmDust : IDisposable
{
    public const int FlecksPerInsect = 24;
    public const int RenderLayer = 28;
    const float Tau = 2 * Mathf.PI;
    readonly Transform[] insects;
    readonly Vector3[] now, older, positions, origins;
    readonly Color[] colors;
    readonly GameObject root;
    readonly Mesh mesh;
    readonly MeshRenderer meshRenderer;

    public float SourceErrorM { get; private set; }
    public float MaxFleckDistanceM { get; private set; }
    public float MeanTailDepthM { get; private set; }
    public int MovingSources { get; private set; }
    public int Flecks => origins.Length;

    public bool Visible
    {
        get => meshRenderer.enabled;
        set => meshRenderer.enabled = value;
    }

    public GoldSwarmDust(Transform[] insects, Material material)
    {
        this.insects = insects;
        now = new Vector3[insects.Length];
        older = new Vector3[insects.Length];
        origins = new Vector3[insects.Length * FlecksPerInsect];
        positions = new Vector3[origins.Length * 4];
        colors = new Color[positions.Length];
        var uv = new Vector2[positions.Length];
        var indices = new int[origins.Length * 6];
        for (var i = 0; i < origins.Length; i++)
        {
            var vertex = i * 4;
            uv[vertex] = Vector2.zero;
            uv[vertex + 1] = Vector2.right;
            uv[vertex + 2] = Vector2.one;
            uv[vertex + 3] = Vector2.up;
            var face = i * 6;
            indices[face] = vertex;
            indices[face + 1] = vertex + 2;
            indices[face + 2] = vertex + 1;
            indices[face + 3] = vertex;
            indices[face + 4] = vertex + 3;
            indices[face + 5] = vertex + 2;
        }

        root = new GameObject("虫群亮尘") { layer = RenderLayer };
        mesh = new Mesh { name = "虫群亮尘批次" };
        mesh.MarkDynamic();
        mesh.vertices = positions;
        mesh.uv = uv;
        mesh.SetTriangles(indices, 0);
        root.AddComponent<MeshFilter>().sharedMesh = mesh;
        meshRenderer = root.AddComponent<MeshRenderer>();
        meshRenderer.sharedMaterial = material;
        meshRenderer.shadowCastingMode = ShadowCastingMode.Off;
        meshRenderer.receiveShadows = false;
    }

    public void Sample(GameObject model, AnimationClip clip, float seconds, Transform view)
    {
        const float spacing = 1f / 24f;
        var time = Mathf.Repeat(seconds, clip.length);
        clip.SampleAnimation(model, Mathf.Repeat(time - spacing, clip.length));
        for (var i = 0; i < insects.Length; i++)
            older[i] = insects[i].position;
        clip.SampleAnimation(model, time);
        for (var i = 0; i < insects.Length; i++)
            now[i] = insects[i].position;

        var dash = clip.name == "dash";
        MovingSources = 0;
        SourceErrorM = 0;
        MaxFleckDistanceM = 0;
        MeanTailDepthM = 0;
        for (var i = 0; i < insects.Length; i++)
        {
            var traveled = now[i] - older[i];
            var speed = traveled.magnitude / spacing;
            if (speed > .04f)
                MovingSources++;
            var movement = traveled.normalized;
            var flow = Vector3.ProjectOnPlane(movement, view.forward);
            if (flow.sqrMagnitude < .001f)
                flow = view.right;
            flow.Normalize();
            var across = Vector3.Cross(view.forward, flow);
            for (var j = 0; j < FlecksPerInsect; j++)
            {
                var k = i * FlecksPerInsect + j;
                var age = Mathf.Repeat(k * .618033989f + time * .75f, 1);
                var angle = Tau * k * .75487766f + time * Mathf.PI;
                var jitter = Mathf.Sqrt(Mathf.Repeat(k * .56984029f, 1f));
                var shell = (dash ? .17f : .23f) * jitter * (.37f + .63f * age);
                var drift = flow * (shell * Mathf.Sin(angle)) + across * (shell * Mathf.Cos(angle))
                    + view.forward * (.10f * Signed(k, .317837f));
                var tail = Mathf.Min(speed * (dash ? .11f : .08f), dash ? .55f : .30f) * age;
                origins[k] = now[i];
                var particle = origins[k] + drift - movement * tail;
                MaxFleckDistanceM = Mathf.Max(MaxFleckDistanceM, Vector3.Distance(particle, insects[i].position));
                SourceErrorM = Mathf.Max(SourceErrorM, Vector3.Distance(origins[k], insects[i].position));
                MeanTailDepthM += tail;
                var size = .008f + .023f * Mathf.Repeat(k * .41421356f, 1f);
                var longSide = size * (dash ? 1.65f + Mathf.Min(speed * .30f, 2.8f) : 1.2f + .9f * jitter);
                var brightness = (.45f + .5f * Mathf.Sin(Mathf.PI * age)) * (.60f + .52f * jitter);
                var tint = Color.Lerp(new Color(1.31f, .43f, .043f, brightness),
                    new Color(1.23f, .94f, .37f, brightness), Mathf.Repeat(k * .39981f, 1f));
                WriteFleck(k, particle, flow * longSide, across * size, tint);
            }
        }
        MeanTailDepthM /= Flecks;
        mesh.vertices = positions;
        mesh.colors = colors;
        mesh.RecalculateBounds();
    }

    static float Signed(int seed, float step) => 2 * Mathf.Repeat(seed * step, 1f) - 1;

    void WriteFleck(int index, Vector3 point, Vector3 longSide, Vector3 shortSide, Color tint)
    {
        var i = index * 4;
        positions[i] = point - longSide - shortSide;
        positions[i + 1] = point + longSide - shortSide;
        positions[i + 2] = point + longSide + shortSide;
        positions[i + 3] = point - longSide + shortSide;
        colors[i] = colors[i + 1] = colors[i + 2] = colors[i + 3] = tint;
    }

    public void Dispose()
    {
        UnityEngine.Object.Destroy(mesh);
        UnityEngine.Object.Destroy(root);
    }
}

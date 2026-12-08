using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;

[DisallowMultipleComponent]
public sealed class S4LandmarkXutianIce : MonoBehaviour
{
    const int StreamCount = 7, PetalCount = 9, RiseCount = 3, Segments = 26, Shards = 126;
    const int RibbonVertices = (StreamCount + PetalCount + RiseCount) * (Segments + 1) * 2;
    readonly Vector3[] positions = new Vector3[RibbonVertices + Shards * 24];
    readonly Color[] colors = new Color[RibbonVertices + Shards * 24];
    static readonly int Phase = Shader.PropertyToID("_Phase");
    static readonly Vector3[] CrystalPoints =
    {
        new(0, .63f, 0), new(0, -.37f, 0), new(.28f, -.04f, 0),
        new(.02f, .12f, .25f), new(-.24f, .02f, 0), new(-.03f, -.07f, -.18f)
    };
    static readonly int[] CrystalFaces =
    {
        0, 3, 2, 0, 4, 3, 0, 5, 4, 0, 2, 5, 1, 2, 3, 1, 3, 4, 1, 4, 5, 1, 5, 2
    };
    Mesh mesh;
    MeshRenderer meshRenderer;
    MaterialPropertyBlock parameters;

    public bool Visible => meshRenderer && meshRenderer.enabled;
    public int VisibleShards => Visible ? Shards : 0;

    public void Initialize(Material material)
    {
        meshRenderer = gameObject.AddComponent<MeshRenderer>();
        meshRenderer.sharedMaterial = material;
        meshRenderer.shadowCastingMode = ShadowCastingMode.Off;
        meshRenderer.receiveShadows = false;
        meshRenderer.enabled = false;
        parameters = new MaterialPropertyBlock();
        mesh = new Mesh { name = "Xutian ice and flowing fire" };
        mesh.MarkDynamic();
        gameObject.AddComponent<MeshFilter>().sharedMesh = mesh;
        var triangles = new List<int>();
        var coordinates = new Vector2[positions.Length];
        for (var ribbon = 0; ribbon < StreamCount + PetalCount + RiseCount; ribbon++)
        {
            for (var section = 0; section <= Segments; section++)
            {
                var index = RibbonIndex(ribbon, section);
                var progress = section / (float)Segments;
                coordinates[index] = new Vector2(progress, 0f);
                coordinates[index + 1] = new Vector2(progress, 1f);
                if (section < Segments)
                    triangles.AddRange(new[] { index, index + 2, index + 1, index + 1, index + 2, index + 3 });
            }
        }
        for (var index = RibbonVertices; index < positions.Length; index++)
        {
            coordinates[index] = new Vector2(0f, 2f);
            triangles.Add(index);
        }
        mesh.vertices = positions;
        mesh.uv = coordinates;
        mesh.SetTriangles(triangles, 0);
        mesh.bounds = new Bounds(new Vector3(0f, 4f, 0f), new Vector3(26f, 16f, 26f));
    }

    public void Draw(bool visible, float phase, float confinement, float rise, float release, Vector3 dingPosition)
    {
        meshRenderer.enabled = visible;
        if (!visible)
            return;

        var amount = Mathf.SmoothStep(.10f, 1f, confinement) * (1f - .82f * release);
        var captureRadius = Mathf.Lerp(2.34f, 1.03f, confinement);
        var ding = transform.InverseTransformPoint(dingPosition);
        for (var ribbon = 0; ribbon < StreamCount + PetalCount + RiseCount; ribbon++)
        {
            var petal = ribbon >= StreamCount && ribbon < StreamCount + PetalCount;
            var lifting = ribbon >= StreamCount + PetalCount;
            var rotation = ribbon * 2.399963f + phase * (petal ? -.66f : 1.16f);
            var brightness = .82f + .17f * Mathf.Sin(ribbon * 4.13f);
            var tint = petal ? new Color(.42f, .16f, 1.12f, .47f * amount)
                : new Color(.11f + .07f * brightness, .96f + .25f * brightness, 1.76f, .71f * amount);
            if (lifting)
                tint.a = .30f * amount * Mathf.SmoothStep(0, 1, rise * 1.6f);
            for (var section = 0; section <= Segments; section++)
            {
                var u = section / (float)Segments;
                var angle = rotation + u * (petal ? 1.22f : 2.09f)
                    + .19f * Mathf.Sin(u * 8.1f - phase * 3.0f + ribbon * .93f);
                var direction = new Vector3(Mathf.Cos(angle), 0, Mathf.Sin(angle));
                var across = new Vector3(-direction.z, 0, direction.x);
                var taper = Mathf.Pow(Mathf.Max(0, Mathf.Sin(Mathf.PI * u)), .64f);
                var radius = petal ? captureRadius * (.35f + .98f * u) : captureRadius * (1.08f - .87f * u);
                var height = petal ? .14f + Mathf.Pow(u, 2.2f) * (.54f + .57f * brightness)
                    : .29f + u * (2.27f + .62f * brightness);
                var center = direction * radius + Vector3.up * height;
                var width = taper * (petal ? .56f : .49f) * brightness;
                if (lifting)
                {
                    center = Vector3.Lerp(Vector3.up * .65f, ding - Vector3.up * .76f, u)
                        + direction * (.22f + .65f * taper);
                    width *= .74f;
                }
                var index = RibbonIndex(ribbon, section);
                positions[index] = center - across * width;
                positions[index + 1] = center + across * width;
                colors[index] = tint;
                colors[index + 1] = tint;
            }
        }
        DrawCrystals(phase, captureRadius, rise, amount);
        mesh.vertices = positions;
        mesh.colors = colors;
        meshRenderer.GetPropertyBlock(parameters);
        parameters.SetFloat(Phase, phase);
        meshRenderer.SetPropertyBlock(parameters);
    }

    void DrawCrystals(float phase, float captureRadius, float rise, float amount)
    {
        for (var crystal = 0; crystal < Shards; crystal++)
        {
            var seed = crystal * .618034f;
            var age = Mathf.Repeat(seed + phase * (.39f + .18f * Mathf.Repeat(crystal * .7519f, 1f)), 1f);
            var angle = crystal * 2.399963f + age * 1.83f + phase * .54f;
            var depth = Mathf.Repeat(crystal * .21773f, 1f);
            var radius = (.68f + 2.62f * age) * (.52f + .61f * depth) + .50f * captureRadius;
            var center = new Vector3(Mathf.Cos(angle) * radius,
                .26f + age * (1.28f + 2.94f * depth + 2.14f * rise),
                Mathf.Sin(angle) * radius);
            var turn = Quaternion.Euler(crystal * 23.71f + phase * 172f, crystal * 32.4f, phase * 119f + crystal * 17.24f);
            var scale = .045f + .155f * depth * depth;
            var opacity = Mathf.Sin(Mathf.PI * age) * (amount * .86f);
            for (var corner = 0; corner < CrystalFaces.Length; corner++)
            {
                var vertex = RibbonVertices + crystal * CrystalFaces.Length + corner;
                var facing = (corner / 3 % 4) / 3f;
                positions[vertex] = center + turn * CrystalPoints[CrystalFaces[corner]] * scale;
                colors[vertex] = Color.Lerp(new Color(.28f, .78f, 1.54f, opacity),
                    new Color(.96f, 1.42f, 1.65f, opacity), facing);
            }
        }
    }

    static int RibbonIndex(int ribbon, int section) => (ribbon * (Segments + 1) + section) * 2;
    void OnDestroy() => Destroy(mesh);
}

using System.Collections.Generic;
using UnityEngine;

public sealed class S4LandmarkLuoyunEffects : MonoBehaviour
{
    public Material lightMaterial;
    const int Points = 52;
    readonly Vector3[] vertices = new Vector3[Points];
    readonly List<LineRenderer> curtain = new();
    readonly List<LineRenderer> core = new();
    readonly List<LineRenderer> branches = new();
    readonly List<LineRenderer> skyRings = new();
    readonly List<LineRenderer> stoneRings = new();

    public int FlowCount => curtain.Count;
    public int PillarCount => Enabled(core);
    public int BranchCount => Enabled(branches);
    public int SkyRingCount => Enabled(skyRings);
    public int DaisRingCount => Enabled(stoneRings);
    public float ActiveHeight { get; private set; }
    public float ActiveSpread { get; private set; }
    public Vector3 FirstWaterPoint => curtain[0].GetPosition(Points - 2);

    static int Enabled(List<LineRenderer> lines) => lines.FindAll(line => line.enabled).Count;

    public void Prepare()
    {
        Color water = new Color(.41f, .70f, .81f, .45f);
        for (var index = 0; index < 36; index++)
        {
            var line = CreateLine("Water curtain", water, .025f + .076f * (.5f + .5f * Mathf.Sin(index * 4.4f)));
            line.useWorldSpace = false;
            curtain.Add(line);
        }
        for (var index = 0; index < 17; index++)
            core.Add(CreateLine("Sky pillar", index % 5 == 0 ? new Color(.72f, .93f, 1f, .87f)
                : new Color(.25f, .75f, .99f, .60f), index == 2 ? .9f : .15f + .039f * index));
        for (var index = 0; index < 78; index++)
        {
            var color = index % 8 == 0 ? new Color(.93f, .82f, .19f, .71f)
                : Color.Lerp(new Color(.24f, .97f, .49f, .65f), new Color(.34f, .77f, 1f, .66f), (index % 7) / 7f);
            branches.Add(CreateLine("Branch stream", color, index % 7 == 0 ? .73f : .15f + .03f * (index % 6)));
        }
        for (var index = 0; index < 9; index++)
            skyRings.Add(CreateLine("Sky ring", index % 4 == 0 ? new Color(.97f, .78f, .24f, .75f)
                : new Color(.21f, .95f, .79f, .75f), .26f + .067f * index));
        for (var index = 0; index < 6; index++)
            stoneRings.Add(CreateLine("Dais light", new Color(.30f, .93f, .72f, .58f), .062f + .012f * index));
    }

    public void Water(float time)
    {
        for (var index = 0; index < curtain.Count; index++)
        {
            var left = index < curtain.Count / 2;
            var x = (left ? 7.23f : -7.80f) + (index % (curtain.Count / 2) - 8.5f) * .085f;
            var z = left ? -8.47f : -14.42f;
            var top = left ? 6.12f : 7.65f;
            for (var step = 0; step < Points; step++)
            {
                var f = step / (float)(Points - 1);
                var flutter = Mathf.Sin(f * 10 + index * 3.2f - time * 11.4f);
                vertices[step] = new Vector3(x + .050f * f * flutter, Mathf.Lerp(top, -.28f, f),
                    z + f * (.30f + .23f * Mathf.Sin(index * .86f)) + .12f * f * flutter);
            }
            curtain[index].SetPositions(vertices);
        }
    }

    public void Omen(Vector3 origin, Vector3 dais, float time, float pillar, float spread, float ritual)
    {
        ActiveHeight = 0f;
        ActiveSpread = 0f;
        for (var index = 0; index < core.Count; index++)
        {
            var phase = index * 2.399f;
            var reach = Mathf.Lerp(22, 38 + Mathf.Sin(phase) * 4, spread);
            var line = core[index];
            line.enabled = pillar > .003f;
            if (!line.enabled)
                continue;
            ActiveHeight = Mathf.Max(ActiveHeight, pillar * reach);
            for (var step = 0; step < Points; step++)
            {
                var f = step / (float)(Points - 1) * pillar;
                var angle = phase + time * .68f + f * 7f;
                var radial = .29f + 1.25f * f + .36f * Mathf.Sin(phase * 3 + f * 22 + time);
                vertices[step] = origin + new Vector3(radial * Mathf.Cos(angle), f * reach, radial * Mathf.Sin(angle));
            }

            line.SetPositions(vertices);
        }

        for (var index = 0; index < branches.Count; index++)
        {
            var line = branches[index];
            line.enabled = spread > .004f;
            if (!line.enabled)
                continue;
            var phase = index * 2.399963f;
            var reach = 13f + (index % 13) * 1.9f;
            var root = 8f + (index % 7) * 2.2f;
            var height = 15f + (index % 11) * 1.74f;
            ActiveSpread = Mathf.Max(ActiveSpread, spread * spread * reach);
            for (var step = 0; step < Points; step++)
            {
                var f = step / (float)(Points - 1) * spread;
                var bend = phase + f * (.51f * Mathf.Sin(index) + .42f)
                    + .09f * Mathf.Sin(f * 26 + index * .71f + time * 2.6f);
                var r = Mathf.Pow(f, 1.88f) * reach + .46f * Mathf.Sin(f * 15 + time + index);
                var vertical = root + Mathf.Pow(f, .67f) * height
                    + 1.45f * f * Mathf.Sin(f * 16 + phase + time * 2.0f);
                vertices[step] = origin + new Vector3(Mathf.Cos(bend) * r, vertical, Mathf.Sin(bend) * r);
            }

            line.SetPositions(vertices);
        }

        for (var index = 0; index < skyRings.Count; index++)
            Ring(skyRings[index], origin + Vector3.up * (7.4f + .69f * index), pillar, 7f + index * .87f,
                1.1f, time, index * .45f);
        for (var index = 0; index < stoneRings.Count; index++)
            Ring(stoneRings[index], dais + Vector3.up * (.12f + .25f * index), ritual,
                2.7f + .24f * index, .17f, time, index * .36f);
    }

    void Ring(LineRenderer line, Vector3 center, float phase, float radius, float wave, float time, float offset)
    {
        line.enabled = phase > .003f;
        if (!line.enabled)
            return;
        for (var step = 0; step < Points; step++)
        {
            var a = step / (float)(Points - 1) * Mathf.PI * 2;
            var r = radius * Mathf.Lerp(.14f, 1f, phase) + wave * .33f * Mathf.Sin(a * 6 + time + offset);
            var dy = wave * .48f * Mathf.Sin(a * 2 + time * 1.4f + offset);
            vertices[step] = center + new Vector3(Mathf.Cos(a) * r, dy, Mathf.Sin(a) * r);
        }
        line.SetPositions(vertices);
    }

    LineRenderer CreateLine(string label, Color color, float width)
    {
        var line = new GameObject(label).AddComponent<LineRenderer>();
        line.transform.SetParent(transform, false);
        line.sharedMaterial = lightMaterial;
        line.positionCount = Points;
        line.useWorldSpace = true;
        line.widthMultiplier = width;
        line.widthCurve = new AnimationCurve(new Keyframe(0, .35f), new Keyframe(.16f, .92f),
            new Keyframe(.61f, .72f), new Keyframe(1, .07f));
        line.colorGradient = new Gradient
        {
            colorKeys = new[] { new GradientColorKey(color, 0), new GradientColorKey(color, 1) },
            alphaKeys = new[] { new GradientAlphaKey(.22f * color.a, 0), new GradientAlphaKey(color.a, .25f),
                new GradientAlphaKey(color.a, .68f), new GradientAlphaKey(0, 1) }
        };
        line.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        line.receiveShadows = false;
        return line;
    }
}

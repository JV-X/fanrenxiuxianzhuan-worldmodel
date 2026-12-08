using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class TianlanPlayerEffects : IDisposable
{
    public const string Aura = "azure-aura";
    public const string Fire = "azure-fire";
    public const string Mist = "white-mist";
    public const string Decoy = "mist-decoy";
    public const string Roar = "suppress-lightning-dodge-on-target";

    readonly Transform root, mouth, anchor;
    readonly GameObject doubleImage;
    readonly Mesh ghostMesh;
    readonly ParticleSystem fire, mist, aura;
    readonly LineRenderer[] targetArcs;
    readonly HashSet<string> active = new();
    readonly Material ghost;

    public TianlanPlayerEffects(Transform scene, Transform mouth, Transform anchor, GameObject target,
        Material particles, Material ghostMaterial, Material arc)
    {
        this.mouth = mouth;
        this.anchor = anchor;
        ghost = ghostMaterial;
        root = new GameObject("天澜施术样件").transform;
        root.SetParent(scene, false);
        fire = Emitter("口部青焰", particles, new Color(.22f, .96f, .48f, .82f),
            .26f, .44f, 4.5f, 7f, .34f, .7f, 92, 8, false, 57);
        mist = Emitter("口部白雾", particles, new Color(.93f, .96f, .98f, .37f),
            .65f, .99f, 2.5f, 4.4f, .85f, 1.4f, 65, 18, false, 71);
        aura = Emitter("周身青霞", particles, new Color(.13f, .83f, .60f, .24f),
            .37f, .71f, .15f, .55f, .8f, 1.6f, 42, 20, true, 83);
        doubleImage = new GameObject("雾中同形幻身");
        doubleImage.transform.SetParent(root, false);
        ghostMesh = new Mesh { name = "天澜幻身快照" };
        doubleImage.AddComponent<MeshFilter>().sharedMesh = ghostMesh;
        doubleImage.AddComponent<MeshRenderer>().shadowCastingMode = ShadowCastingMode.Off;
        doubleImage.SetActive(false);
        targetArcs = new LineRenderer[2];
        for (var i = 0; i < targetArcs.Length; i++)
        {
            var node = new GameObject("雷遁目标示意电弧");
            node.transform.SetParent(target.transform, false);
            var line = node.AddComponent<LineRenderer>();
            line.useWorldSpace = false;
            line.positionCount = 8;
            line.widthMultiplier = .045f;
            line.shadowCastingMode = ShadowCastingMode.Off;
            line.sharedMaterial = arc;
            for (var p = 0; p < line.positionCount; p++)
            {
                var angle = p * .87f + i * Mathf.PI;
                line.SetPosition(p, new Vector3(Mathf.Cos(angle), .55f + .19f*p, Mathf.Sin(angle)) * .57f);
            }
            targetArcs[i] = line;
        }
    }

    ParticleSystem Emitter(string label, Material material, Color color, float lifeMin, float lifeMax, float speedMin,
        float speedMax, float sizeMin, float sizeMax, int rate, float angle, bool sphere, uint seed)
    {
        var obj = new GameObject(label);
        obj.transform.SetParent(root, false);
        var ps = obj.AddComponent<ParticleSystem>();
        ps.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
        ps.useAutoRandomSeed = false;
        ps.randomSeed = seed;
        var main = ps.main;
        main.loop = true;
        main.playOnAwake = false;
        main.maxParticles = 120;
        main.simulationSpace = ParticleSystemSimulationSpace.World;
        main.startColor = color;
        main.startLifetime = new ParticleSystem.MinMaxCurve(lifeMin, lifeMax);
        main.startSpeed = new ParticleSystem.MinMaxCurve(speedMin, speedMax);
        main.startSize = new ParticleSystem.MinMaxCurve(sizeMin, sizeMax);
        var emission = ps.emission;
        emission.rateOverTime = rate;
        var shape = ps.shape;
        shape.shapeType = sphere ? ParticleSystemShapeType.Sphere : ParticleSystemShapeType.Cone;
        shape.radius = sphere ? 1 : .13f;
        shape.angle = angle;
        if (sphere)
            shape.scale = new Vector3(.6f, .5f, 3.4f);
        var colorOverLife = ps.colorOverLifetime;
        colorOverLife.enabled = true;
        var fade = new Gradient();
        fade.SetKeys(new[] { new GradientColorKey(Color.white,0), new GradientColorKey(Color.white,1) },
            new[] {new GradientAlphaKey(.25f,0),new GradientAlphaKey(1,.2f),
                new GradientAlphaKey(.62f,.65f),new GradientAlphaKey(0,1)});
        colorOverLife.color = fade;
        var size = ps.sizeOverLifetime;
        size.enabled = true;
        size.size = new ParticleSystem.MinMaxCurve(1, new AnimationCurve(
            new Keyframe(0, .52f),new Keyframe(.32f,1),new Keyframe(1, sphere ? .76f : 1.35f)));
        var renderer = ps.GetComponent<ParticleSystemRenderer>();
        renderer.sharedMaterial = material;
        renderer.shadowCastingMode = ShadowCastingMode.Off;
        return ps;
    }

    public bool IsActive(string effect) => active.Contains(effect);
    public int ParticleCount(string effect) => (effect == Fire ? fire : effect == Mist ? mist : aura).particleCount;
    public bool DecoyVisible => doubleImage.activeSelf;
    public bool TargetArcsVisible => targetArcs[0].enabled && targetArcs[1].enabled;

    public void MoveEmitters()
    {
        fire.transform.SetPositionAndRotation(mouth.position, mouth.rotation);
        mist.transform.SetPositionAndRotation(mouth.position, mouth.rotation);
        aura.transform.SetPositionAndRotation(anchor.position, anchor.rotation);
    }

    public void Set(string key, bool enabled, SkinnedMeshRenderer apparentSkin)
    {
        if (!(enabled ? active.Add(key) : active.Remove(key)))
            return;
        switch (key)
        {
            case Aura: SetEmitter(aura, enabled, 10); break;
            case Fire: SetEmitter(fire, enabled, 7); break;
            case Mist: SetEmitter(mist, enabled, 8); break;
            case Decoy:
                if (enabled)
                {
                    apparentSkin.BakeMesh(ghostMesh);
                    doubleImage.transform.SetPositionAndRotation(
                        apparentSkin.transform.position + mouth.forward * 1.35f + mouth.right * .44f,
                        apparentSkin.transform.rotation);
                    doubleImage.transform.localScale = apparentSkin.transform.lossyScale;
                    var materials = new Material[ghostMesh.subMeshCount];
                    Array.Fill(materials, ghost);
                    doubleImage.GetComponent<MeshRenderer>().sharedMaterials = materials;
                }
                doubleImage.SetActive(enabled);
                break;
            case Roar:
                foreach (var arc in targetArcs)
                    arc.enabled = !enabled;
                break;
        }
    }

    static void SetEmitter(ParticleSystem ps, bool enabled, int initial)
    {
        if (enabled)
        {
            ps.Play();
            ps.Emit(initial);
        }
        else
            ps.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
    }

    public void Clear(SkinnedMeshRenderer apparentSkin)
    {
        foreach (var key in new[] {Aura,Fire,Mist,Decoy,Roar})
            Set(key,false,apparentSkin);
    }

    public void SetRenderProbe(string cue, bool alternate)
    {
        switch (cue)
        {
            case Aura: aura.GetComponent<ParticleSystemRenderer>().forceRenderingOff = alternate; break;
            case Fire: fire.GetComponent<ParticleSystemRenderer>().forceRenderingOff = alternate; break;
            case Mist: mist.GetComponent<ParticleSystemRenderer>().forceRenderingOff = alternate; break;
            case Decoy: doubleImage.GetComponent<MeshRenderer>().forceRenderingOff = alternate; break;
            case Roar:
                foreach (var arc in targetArcs)
                    arc.enabled = alternate || !IsActive(Roar);
                break;
        }
    }

    public int HoldParticlePose(string cue, float seconds)
    {
        var emitter = cue == Fire ? fire : mist;
        if (!IsActive(cue))
            throw new InvalidOperationException("施术特效未到可见时窗。");
        emitter.Simulate(seconds, false, true, true);
        emitter.Pause(false);
        return emitter.particleCount;
    }

    public void Dispose()
    {
        UnityEngine.Object.Destroy(ghostMesh);
        if (root)
        {
            root.gameObject.SetActive(false);
            UnityEngine.Object.Destroy(root.gameObject);
        }
        foreach (var line in targetArcs)
        {
            // 退出时节点的销毁顺序由场景决定，演示靶子节点可能已经被销毁。
            if (!line)
                continue;
            line.gameObject.SetActive(false);
            UnityEngine.Object.Destroy(line.gameObject);
        }
    }
}

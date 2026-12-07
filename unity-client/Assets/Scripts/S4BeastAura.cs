using System;
using System.Linq;
using UnityEngine;

public sealed class S4BeastAura : MonoBehaviour
{
    [Serializable]
    public sealed class Anchor
    {
        public string name;
        public string bone;
        public Vector3 restUnity;
        public Vector3 halfExtentUnity;
        public Vector3 emissionRgb;
        public float density;
    }

    public ParticleSystem[] Emitters { get; private set; }
    public Transform[] Bones { get; private set; }
    public Vector3[] LocalAnchors { get; private set; }

    public void Bind(S4BeastActor actor, Anchor[] anchors, Material material)
    {
        var names = actor.Bones.ToLookup(bone => bone.name);
        Emitters = new ParticleSystem[anchors.Length];
        Bones = new Transform[anchors.Length];
        LocalAnchors = new Vector3[anchors.Length];
        for (var i = 0; i < anchors.Length; i++)
        {
            var anchor = anchors[i];
            var bone = names[anchor.bone].Single();
            var source = new GameObject(anchor.name + "-red-aura");
            source.transform.SetParent(bone, false);
            source.transform.position = actor.transform.TransformPoint(anchor.restUnity);
            source.transform.rotation = actor.transform.rotation;
            Bones[i] = bone;
            LocalAnchors[i] = source.transform.localPosition;
            var particles = source.AddComponent<ParticleSystem>();
            particles.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
            particles.useAutoRandomSeed = false;
            particles.randomSeed = 721u + (uint)i;
            var main = particles.main;
            main.loop = true;
            main.simulationSpace = ParticleSystemSimulationSpace.Local;
            main.startLifetime = new ParticleSystem.MinMaxCurve(.45f, .88f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(.12f, .34f);
            main.startSize = 1.18f * Mathf.Max(anchor.halfExtentUnity.x, anchor.halfExtentUnity.y);
            main.startColor = new Color(anchor.emissionRgb.x, anchor.emissionRgb.y, anchor.emissionRgb.z,
                                        Mathf.Clamp(anchor.density * .43f, .08f, .28f));
            var shape = particles.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = 1f;
            shape.scale = anchor.halfExtentUnity * .64f;
            var emission = particles.emission;
            emission.rateOverTime = 23f * anchor.density;
            var fade = particles.colorOverLifetime;
            fade.enabled = true;
            var tint = new Gradient();
            tint.SetKeys(new[] { new GradientColorKey(Color.white, 0f), new GradientColorKey(Color.white, 1f) },
                new[] { new GradientAlphaKey(0f, 0f), new GradientAlphaKey(1f, .25f),
                    new GradientAlphaKey(.7f, .57f), new GradientAlphaKey(0f, 1f) });
            fade.color = tint;
            var renderer = particles.GetComponent<ParticleSystemRenderer>();
            renderer.sharedMaterial = material;
            renderer.renderMode = ParticleSystemRenderMode.Billboard;
            renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            particles.Play();
            Emitters[i] = particles;
        }
    }
}

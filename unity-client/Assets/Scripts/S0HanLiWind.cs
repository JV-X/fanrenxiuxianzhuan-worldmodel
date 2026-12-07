using System;
using System.Linq;
using UnityEngine;

public sealed class S0HanLiWind
{
    public const float ProbeSeconds = 2f;
    static readonly (string name, int bones, float bend)[] Parts = {
        ("sleeve_left", 2, .24f), ("sleeve_right", 2, .24f),
        ("hem_left", 3, .32f), ("hem_right", 3, .32f), ("hair", 3, .40f),
    };

    readonly Transform actor;
    readonly (Transform[] bones, Quaternion[] rotations, Vector3[] axes)[] chains;
    public static string[] PartNames => Parts.Select(part => part.name).ToArray();
    public Vector3 WindDirection => actor.rotation * new Vector3(.52f, .04f, -.85f).normalized;
    public Transform[] Tips => chains.Select(chain => chain.bones[^1]).ToArray();

    S0HanLiWind(Transform model, Transform[][] partBones)
    {
        actor = model;
        chains = partBones.Select(bones => {
            var rotations = bones.Select(bone => bone.localRotation).ToArray();
            var axes = new Vector3[bones.Length];
            for (var i = 0; i < bones.Length - 1; i++)
                axes[i] = bones[i].InverseTransformDirection(bones[i + 1].position - bones[i].position).normalized;
            axes[^1] = bones[^1].InverseTransformDirection(bones[^1].position - bones[^2].position).normalized;
            return (bones, rotations, axes);
        }).ToArray();
    }

    public static S0HanLiWind Prepare(Transform actor, out string[] missing)
    {
        missing = PartNames;
        if (!actor)
            return null;
        var skinnedBones = actor.GetComponentsInChildren<SkinnedMeshRenderer>()
            .Where(skin => skin.sharedMesh).SelectMany(skin => skin.bones)
            .Where(bone => bone).Distinct().ToLookup(bone => bone.name);
        var chains = Parts.Select(part => Enumerable.Range(1, part.bones).Select(number =>
            skinnedBones[$"{part.name}_{number:00}"].Count() == 1
                ? skinnedBones[$"{part.name}_{number:00}"].Single() : null).ToArray()).ToArray();
        missing = Parts.Where((part, index) => chains[index].Any(bone => !bone) ||
            chains[index].Skip(1).Where((bone, link) => bone.parent != chains[index][link]).Any())
            .Select(part => part.name).ToArray();
        return missing.Length > 0 ? null : new S0HanLiWind(actor, chains);
    }

    public void Apply(float elapsed)
    {
        var envelope = Mathf.SmoothStep(0, 1, Mathf.Clamp01(elapsed * 2.5f));
        var gust = .75f + .25f * Mathf.Sin(elapsed * 5f);
        Bend(elapsed, WindDirection, envelope * gust);
    }

    public void Apply(float elapsed, Vector3 wind)
    {
        Bend(elapsed, wind.normalized, Mathf.Clamp01(wind.magnitude / 35f));
    }

    void Bend(float elapsed, Vector3 wind, float strength)
    {
        for (var part = 0; part < chains.Length; part++)
        {
            var (bones, rotations, axes) = chains[part];
            for (var link = 0; link < bones.Length; link++)
            {
                var bone = bones[link];
                bone.localRotation = rotations[link];
                var localWind = bone.InverseTransformDirection(wind);
                var ripple = 1f + .26f * Mathf.Sin(elapsed * 8f - link * 1.42f + part * .38f);
                var displaced = (axes[link] + localWind * (Parts[part].bend * (1f + .17f * link) * strength * ripple)).normalized;
                bone.localRotation = rotations[link] * Quaternion.FromToRotation(axes[link], displaced);
            }
        }
    }

    public void Restore()
    {
        foreach (var (bones, rotations, _) in chains)
            for (var i = 0; i < bones.Length; i++)
                bones[i].localRotation = rotations[i];
    }
}

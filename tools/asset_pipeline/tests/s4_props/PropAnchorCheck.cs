using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static class PropAnchorCheck
{
    const float Tolerance = 0.0001f;
    const string Lamp = "bronze-bowl-lamps-ep058";

    [Serializable]
    sealed class Anchor
    {
        public string name;
        public Vector3 position;
    }

    [Serializable]
    sealed class Model
    {
        public string asset;
        public string path;
        public string sourceSha256;
        public int lod;
        public int triangles;
        public Anchor[] anchors;
    }

    [Serializable]
    sealed class Inputs
    {
        public Model[] models;
    }

    [Serializable]
    sealed class AnchorResult
    {
        public string name;
        public Vector3 expected;
        public Vector3 actual;
        public float differenceM;
    }

    [Serializable]
    sealed class LevelResult
    {
        public string asset;
        public string sourceSha256;
        public int lod;
        public int triangles;
        public List<AnchorResult> anchors = new();
    }

    [Serializable]
    sealed class FollowResult
    {
        public int lod;
        public int physicsSteps;
        public float modelMovementM;
        public float modelRotationDegrees;
        public float totalEffectMovementM;
        public float maxAttachmentErrorM;
        public int emittedParticles;
    }

    [Serializable]
    sealed class Report
    {
        public string unity;
        public string manifestSha256;
        public bool passed;
        public List<LevelResult> levels = new();
        public List<FollowResult> follow = new();
    }

    public static void Run()
    {
        var manifest = Arg("-s4PropManifest");
        var output = Arg("-s4PropReport");
        var inputs = JsonUtility.FromJson<Inputs>(File.ReadAllText(manifest));
        var report = new Report { unity = Application.unityVersion, manifestSha256 = Sha(manifest) };
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        foreach (var asset in inputs.models.GroupBy(model => model.asset))
        {
            var levels = asset.OrderBy(model => model.lod).ToArray();
            if (!levels.Select(level => level.lod).SequenceEqual(new[] { 0, 1, 2 }))
                throw new InvalidOperationException($"道具缺档：{asset.Key}");
            var previous = int.MaxValue;
            var baseline = new Dictionary<string, Vector3>();
            foreach (var model in levels)
            {
                var instance = ImportInstance(model);
                try
                {
                    var level = Inspect(instance, model, baseline);
                    if (level.triangles >= previous)
                        throw new InvalidOperationException($"{model.asset} LOD 面数未递减");
                    previous = level.triangles;
                    report.levels.Add(level);
                    if (model.asset == Lamp)
                        report.follow.Add(CheckFlame(instance, model.lod, baseline["LampFlame"]));
                }
                finally
                {
                    UnityEngine.Object.DestroyImmediate(instance);
                }
            }
        }
        report.passed = report.levels.Count == 9 && report.levels.Sum(level => level.anchors.Count) == 15
            && report.follow.Count == 3;
        File.WriteAllText(output, JsonUtility.ToJson(report, true));
        if (!report.passed)
            throw new InvalidOperationException("道具挂点验收数量未达到三件三档、灯焰随行三档");
    }

    static string Arg(string option)
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, option);
        if (index < 0 || index + 1 >= args.Length)
            throw new InvalidOperationException($"缺少参数 {option}");
        return args[index + 1];
    }

    static string Sha(string path)
    {
        using var hash = SHA256.Create();
        return string.Concat(hash.ComputeHash(File.ReadAllBytes(path)).Select(value => value.ToString("x2")));
    }

    static GameObject ImportInstance(Model model)
    {
        if (Sha(model.path) != model.sourceSha256)
            throw new InvalidOperationException($"Unity 导入副本指纹不符：{model.path}");
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(model.path);
        if (!prefab)
            throw new InvalidOperationException($"Unity 未导入 GLB：{model.path}");
        return (GameObject)PrefabUtility.InstantiatePrefab(prefab);
    }

    static Transform FindAnchor(GameObject instance, string name)
    {
        var matches = instance.GetComponentsInChildren<Transform>(true).Where(node => node.name == name).ToArray();
        if (matches.Length != 1 || matches[0].GetComponent<MeshFilter>() || matches[0].GetComponent<Renderer>())
            throw new InvalidOperationException($"模型 {instance.name} 中的空挂点 {name} 缺失或重名");
        return matches[0];
    }

    static LevelResult Inspect(GameObject instance, Model model, Dictionary<string, Vector3> baseline)
    {
        var meshes = instance.GetComponentsInChildren<MeshFilter>(true).Where(filter => filter.sharedMesh).ToArray();
        var triangles = meshes.Sum(filter => Enumerable.Range(0, filter.sharedMesh.subMeshCount)
            .Where(index => filter.sharedMesh.GetTopology(index) == MeshTopology.Triangles)
            .Sum(index => (int)filter.sharedMesh.GetIndexCount(index) / 3));
        if (triangles != model.triangles || triangles <= 0)
            throw new InvalidOperationException($"{model.path} 面数 {triangles} 与 Blender {model.triangles} 不符");
        var level = new LevelResult {
            asset = model.asset, lod = model.lod, sourceSha256 = model.sourceSha256, triangles = triangles
        };
        foreach (var anchor in model.anchors)
        {
            var node = FindAnchor(instance, anchor.name);
            var actual = instance.transform.InverseTransformPoint(node.position);
            var difference = Vector3.Distance(actual, anchor.position);
            if (actual.sqrMagnitude <= Tolerance * Tolerance || difference > Tolerance)
                throw new InvalidOperationException($"{model.path}/{anchor.name} 位置不符 {actual} / {anchor.position}");
            if (model.lod == 0)
                baseline.Add(anchor.name, actual);
            else if (Vector3.Distance(actual, baseline[anchor.name]) > Tolerance)
                throw new InvalidOperationException($"{model.path}/{anchor.name} 跨 LOD 偏移");
            level.anchors.Add(new AnchorResult {
                name = anchor.name, expected = anchor.position, actual = actual, differenceM = difference
            });
        }
        return level;
    }

    static FollowResult CheckFlame(GameObject instance, int lod, Vector3 expected)
    {
        var node = FindAnchor(instance, "LampFlame");
        var effect = new GameObject("Flame Particle Probe");
        effect.transform.SetParent(node, false);
        var particles = effect.AddComponent<ParticleSystem>();
        particles.useAutoRandomSeed = false;
        particles.randomSeed = 52819;
        var main = particles.main;
        main.simulationSpace = ParticleSystemSimulationSpace.Local;
        main.startLifetime = 1.0f;
        main.startSpeed = .03f;
        var emission = particles.emission;
        emission.rateOverTime = 24f;

        var original = Physics.simulationMode;
        Physics.simulationMode = SimulationMode.Script;
        var root = instance.transform;
        var body = instance.AddComponent<Rigidbody>();
        body.useGravity = false;
        body.linearVelocity = new Vector3(.41f, .26f, -.31f);
        body.angularVelocity = new Vector3(.8f, 1.7f, -.3f);
        var initialModel = root.position;
        var initialRotation = root.rotation;
        var initialEffect = effect.transform.position;
        var result = new FollowResult { lod = lod };
        try
        {
            for (var frame = 0; frame < 24; frame++)
            {
                Physics.Simulate(.02f);
                result.physicsSteps++;
                result.maxAttachmentErrorM = Mathf.Max(result.maxAttachmentErrorM,
                    Vector3.Distance(effect.transform.position, root.TransformPoint(expected)));
            }
            particles.Simulate(.6f, true, true, true);
            result.emittedParticles = particles.particleCount;
            result.modelMovementM = Vector3.Distance(initialModel, root.position);
            result.modelRotationDegrees = Quaternion.Angle(initialRotation, root.rotation);
            result.totalEffectMovementM = Vector3.Distance(initialEffect, effect.transform.position);
        }
        finally
        {
            Physics.simulationMode = original;
        }
        if (result.modelMovementM < .1f || result.modelRotationDegrees < 10
            || result.totalEffectMovementM < .1f || result.maxAttachmentErrorM > Tolerance || result.emittedParticles == 0)
            throw new InvalidOperationException($"灯焰挂点未随实体移动：LOD{lod} / {JsonUtility.ToJson(result)}");
        return result;
    }
}

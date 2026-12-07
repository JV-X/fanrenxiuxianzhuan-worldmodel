using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public static class LiFeiyuCheck
{
    [Serializable]
    sealed class Report
    {
        public string unity;
        public string modelSha256;
        public bool validAvatar;
        public bool allRequired;
        public int mappedBones;
        public int skins;
        public List<Motion> motions = new();
        public List<Toe> toes = new();
        public bool passed;
    }

    [Serializable]
    sealed class Motion
    {
        public string action;
        public int frames;
        public float duration;
        public float meshMovementM;
        public float kneeTurn;
        public int edgeIssues;
        public int worstStretchedEdges;
        public int worstCompressedEdges;
        public int measuredEdges;
        public int peakStretchFrame;
        public List<Region> peakStretchRegions = new();
        public List<PartFailure> partFailures = new();
    }

    [Serializable]
    sealed class PartFailure
    {
        public string mesh;
        public int failedFrames;
        public int maxStretchedEdges;
        public int maxCompressedEdges;
        public int measuredEdges;
    }

    [Serializable]
    sealed class Region
    {
        public string part;
        public int stretchedEdges;
    }

    [Serializable]
    sealed class Toe
    {
        public string side;
        public int affectedVertices;
        public float movementM;
    }

    sealed class SkinnedPart
    {
        public SkinnedMeshRenderer skin;
        public Vector3[] neutral;
        public (int first, int second, int region, float initialLength)[] edges;
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var reportIndex = Array.IndexOf(args, "-s4LiFeiyuReport");
        if (reportIndex < 0 || reportIndex + 1 >= args.Length)
            throw new InvalidOperationException("缺少厉飞雨冷验报告路径。");
        const string path = "Assets/Character/LiFeiyu.glb";
        using var hash = SHA256.Create();
        using var file = File.OpenRead(path);
        var report = new Report { unity = Application.unityVersion,
            modelSha256 = string.Concat(hash.ComputeHash(file).Select(value => value.ToString("x2"))) };
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (!prefab)
            throw new InvalidOperationException("厉飞雨 GLB 未导入。");
        var model = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        var root = model.GetComponentsInChildren<Transform>().Single(part => part.name == "Hips").parent;
        var parts = root.GetComponentsInChildren<Transform>();
        var labels = parts.ToLookup(part => Normalize(part.name));
        var bind = parts.Select(part => (part.localPosition, part.localRotation, part.localScale)).ToArray();
        var humanMap = new Dictionary<string, Transform>();
        report.allRequired = true;
        for (var index = 0; index < HumanTrait.BoneCount; index++)
        {
            var label = HumanTrait.BoneName[index];
            var candidates = labels[Normalize(label)];
            if (candidates.Count() == 1)
                humanMap.Add(label, candidates.Single());
            else if (HumanTrait.RequiredBone(index))
                report.allRequired = false;
        }
        report.mappedBones = humanMap.Count;
        S0HumanoidPose.AlignArms(root, humanMap);
        var avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, new HumanDescription {
            human = humanMap.Select(pair => new HumanBone { humanName = pair.Key, boneName = pair.Value.name,
                limit = new HumanLimit { useDefaultValues = true } }).ToArray(),
            skeleton = parts.Select(part => new SkeletonBone { name = part.name, position = part.localPosition,
                rotation = part.localRotation, scale = part.localScale }).ToArray(),
            armStretch = .05f, legStretch = .05f, upperArmTwist = .35f, lowerArmTwist = .35f,
            upperLegTwist = .5f, lowerLegTwist = .5f
        });
        Restore();
        report.validAvatar = avatar && avatar.isHuman && avatar.isValid;
        var skins = model.GetComponentsInChildren<SkinnedMeshRenderer>();
        report.skins = skins.Length;
        if (report.validAvatar)
        {
            var animator = root.gameObject.AddComponent<Animator>();
            animator.avatar = avatar;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            var scratch = new Mesh();
            try
            {
                var geometry = skins.Select(skin => MakePart(model.transform, skin, scratch)).ToArray();
                foreach (var side in new[] { HumanBodyBones.LeftToes, HumanBodyBones.RightToes })
                {
                    Restore();
                    var node = animator.GetBoneTransform(side);
                    var foot = node.parent;
                    var direction = Vector3.Cross(Vector3.up, node.position - foot.position).normalized;
                    node.rotation = Quaternion.AngleAxis(26, direction) * node.rotation;
                    var changes = geometry.SelectMany(part => Bake(part.skin, scratch).Zip(part.neutral, Vector3.Distance)).ToArray();
                    report.toes.Add(new Toe { side = side.ToString(), affectedVertices = changes.Count(value => value > .001f),
                        movementM = changes.Max() });
                }
                foreach (var name in new[] { "walk", "run", "jump", "sword-swing" })
                {
                    Restore();
                    report.motions.Add(MeasureMotion(name, animator, scratch, geometry));
                }
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(scratch);
            }
        }
        report.passed = report.validAvatar && report.allRequired && report.skins >= 3 &&
            report.toes.Count == 2 && report.toes.All(toe => toe.affectedVertices > 40 && toe.movementM > .015f) &&
            report.motions.Count == 4 && report.motions.All(motion => motion.frames > 12 && motion.meshMovementM > .10f && motion.edgeIssues == 0);
        File.WriteAllText(args[reportIndex + 1], JsonUtility.ToJson(report, true));
        if (!report.passed)
            throw new InvalidOperationException("厉飞雨冷验部分项目未过，请查实测报告。");
        UnityEngine.Object.DestroyImmediate(avatar);
        UnityEngine.Object.DestroyImmediate(model);

        void Restore()
        {
            for (var i = 0; i < parts.Length; i++)
            {
                parts[i].SetLocalPositionAndRotation(bind[i].localPosition, bind[i].localRotation);
                parts[i].localScale = bind[i].localScale;
            }
        }
    }

    static SkinnedPart MakePart(Transform model, SkinnedMeshRenderer skin, Mesh scratch)
    {
        var neutral = Bake(skin, scratch);
        var toModel = model.worldToLocalMatrix * skin.localToWorldMatrix;
        var edges = Edges(skin.sharedMesh).Select(edge =>
        {
            var a = neutral[edge.first];
            var b = neutral[edge.second];
            return (edge.first, edge.second, RegionIndex(toModel.MultiplyPoint3x4((a + b) * .5f)),
                Vector3.Distance(a, b));
        }).Where(edge => edge.Item4 > .000001f).ToArray();
        return new SkinnedPart { skin = skin, neutral = neutral, edges = edges };
    }

    static Motion MeasureMotion(string name, Animator animator, Mesh scratch, SkinnedPart[] parts)
    {
        var path = $"Assets/Motions/{name}.fbx";
        if (AssetImporter.GetAtPath(path) is not ModelImporter importer)
            throw new InvalidOperationException($"缺少厉飞雨复用动作 {name}");
        if (importer.animationType != ModelImporterAnimationType.Human)
        {
            importer.animationType = ModelImporterAnimationType.Human;
            importer.optimizeGameObjects = false;
            importer.SaveAndReimport();
        }
        var clip = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().Single(item =>
            item.humanMotion && item.length > .08f && !item.name.StartsWith("__preview__", StringComparison.Ordinal));
        animator.Rebind();
        var knee = animator.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
        var graph = PlayableGraph.Create($"厉飞雨 {name}");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var playable = AnimationClipPlayable.Create(graph, clip);
        AnimationPlayableOutput.Create(graph, name, animator).SetSourcePlayable(playable);
        graph.Play();
        graph.Evaluate(0);
        var rest = parts.Select(part => Bake(part.skin, scratch)).ToArray();
        var kneeRest = knee.localRotation;
        var row = new Motion { action = name, duration = clip.length, frames = Mathf.CeilToInt(clip.length * 30) + 1 };
        var partStats = parts.Select(part => new PartFailure { mesh = part.skin.name, measuredEdges = part.edges.Length }).ToArray();
        row.measuredEdges = partStats.Sum(part => part.measuredEdges);
        try
        {
            for (var frame = 0; frame < row.frames; frame++)
            {
                playable.SetTime(clip.length * frame / (row.frames - 1));
                graph.Evaluate(0);
                row.kneeTurn = Mathf.Max(row.kneeTurn, Quaternion.Angle(kneeRest, knee.localRotation));
                var stretchedTotal = 0;
                var compressedTotal = 0;
                var frameFailed = false;
                var regions = new int[RegionNames.Length];
                for (var index = 0; index < parts.Length; index++)
                {
                    var part = parts[index];
                    var partStat = partStats[index];
                    var posed = Bake(part.skin, scratch);
                    row.meshMovementM = Mathf.Max(row.meshMovementM, posed.Zip(rest[index], Vector3.Distance).Max());
                    var stretched = 0;
                    var compressed = 0;
                    foreach (var (a, b, region, span) in part.edges)
                    {
                        var ratio = Vector3.Distance(posed[a], posed[b]) / span;
                        if (ratio > 1.5f)
                        {
                            stretched++;
                            regions[region]++;
                        }
                        compressed += ratio < .5f ? 1 : 0;
                    }
                    stretchedTotal += stretched;
                    compressedTotal += compressed;
                    partStat.maxStretchedEdges = Mathf.Max(partStat.maxStretchedEdges, stretched);
                    partStat.maxCompressedEdges = Mathf.Max(partStat.maxCompressedEdges, compressed);
                    if (Mathf.Max(stretched, compressed) > partStat.measuredEdges * .01f)
                    {
                        partStat.failedFrames++;
                        frameFailed = true;
                    }
                }
                if (frame == 0 || stretchedTotal > row.worstStretchedEdges)
                {
                    row.worstStretchedEdges = stretchedTotal;
                    row.peakStretchFrame = frame;
                    row.peakStretchRegions = RegionNames.Select((part, index) =>
                        new Region { part = part, stretchedEdges = regions[index] }).ToList();
                }
                row.worstCompressedEdges = Mathf.Max(row.worstCompressedEdges, compressedTotal);
                row.edgeIssues += frameFailed ? 1 : 0;
            }
        }
        finally
        {
            graph.Destroy();
        }
        row.partFailures = partStats.Where(part => part.failedFrames > 0).ToList();
        return row;
    }

    static string Normalize(string value) => new(value.Where(char.IsLetterOrDigit).Select(char.ToLowerInvariant).ToArray());

    static readonly string[] RegionNames = { "鞋靴", "袍摆与小腿", "髋腰", "手臂及手", "胸肩", "肩上及头" };

    // 按静止姿态的边中点分区。按帧测量仍使用同一组边和原阈值。
    static int RegionIndex(Vector3 point)
    {
        if (point.y < .15f) return 0;
        if (point.y < .79f) return 1;
        if (Mathf.Abs(point.x) > .21f && point.y < 1.42f) return 3;
        if (point.y < 1.12f) return 2;
        if (point.y < 1.43f) return 4;
        return 5;
    }

    static Vector3[] Bake(SkinnedMeshRenderer skin, Mesh target)
    {
        skin.BakeMesh(target);
        return target.vertices;
    }

    static HashSet<(int first, int second)> Edges(Mesh mesh)
    {
        var positions = mesh.vertices;
        var alias = new Dictionary<Vector3Int, int>();
        var reference = new int[positions.Length];
        for (var i = 0; i < positions.Length; i++)
        {
            var key = Vector3Int.RoundToInt(positions[i] * 1000000f);
            if (!alias.TryGetValue(key, out var representative))
                alias.Add(key, representative = i);
            reference[i] = representative;
        }
        var triangles = mesh.triangles;
        var unique = new HashSet<(int, int)>();
        for (var i = 0; i < triangles.Length; i += 3)
        {
            Add(triangles[i], triangles[i + 1]);
            Add(triangles[i + 1], triangles[i + 2]);
            Add(triangles[i + 2], triangles[i]);
        }
        return unique;

        void Add(int first, int second)
        {
            var a = reference[first];
            var b = reference[second];
            unique.Add((Mathf.Min(a, b), Mathf.Max(a, b)));
        }
    }
}

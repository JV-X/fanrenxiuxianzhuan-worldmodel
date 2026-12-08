using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public static class WangChanAvatarCheck
{
    const string ModelPath = "Assets/Character/WangChan.glb";
    static readonly string[] Actions = { "walk", "run", "jump", "sword-swing" };

    [Serializable]
    sealed class Report
    {
        public string unity;
        public string sourceSha256;
        public string geometrySha256;
        public string robeClipSha256;
        public string robeSourceGeometrySha256;
        public bool valid;
        public bool humanoid;
        public bool requiredBones;
        public bool realtimeRequested;
        public int mappedBones;
        public int skinnedParts;
        public float maximumArmAlignmentErrorDegrees;
        public List<ReplayEvidence> robeReplays = new();
        public List<Motion> motions = new();
        public List<Toe> toes = new();
    }

    [Serializable]
    sealed class RigReport
    {
        public Replay[] unityReplays;
    }

    [Serializable]
    sealed class Replay
    {
        public string shape;
        public BoneRotation[] bones;
    }

    [Serializable]
    sealed class BoneRotation
    {
        public string bone;
        public Vector3 axis;
        public float degrees;
    }

    [Serializable]
    sealed class ReplayEvidence
    {
        public string shape;
        public int measuredEdges;
        public int stretchedEdgesBefore;
        public int stretchedEdgesAfter;
        public int compressedEdgesAfter;
        public float fullBlendWeight;
        public float maxCorrectionM;
        public bool passed;
    }

    [Serializable]
    sealed class Toe
    {
        public string bone;
        public int shoePoints;
        public float degrees;
        public float movementM;
    }

    [Serializable]
    sealed class Motion
    {
        public string action;
        public string clip;
        public string inputSha256;
        public int frames;
        public float duration;
        public float maxClothMotionM;
        public float maxKneeRotation;
        public int measuredRobeEdges;
        public int edgeFailureFrames;
        public int maxStretchedEdges;
        public int maxCompressedEdges;
        public int realtimeFramesWithCorrection;
        public int peakCorrectedVertices;
        public float peakRealtimeDisplacementM;
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var reportArg = Array.IndexOf(args, "-s4WangChanReport");
        if (reportArg < 0 || reportArg + 1 >= args.Length)
            throw new InvalidOperationException("缺少 -s4WangChanReport");
        var geometryArg = Array.IndexOf(args, "-s4WangChanGeometry");
        var playerArg = Array.IndexOf(args, "-s4WangChanPlayer");
        var clipArg = Array.IndexOf(args, "-s4WangChanRobeClips");
        var sourceGeometryArg = Array.IndexOf(args, "-s4WangChanRobeSourceGeometry");
        if ((clipArg >= 0) != (sourceGeometryArg >= 0))
            throw new InvalidOperationException("王蝉衣袍回放需要同时提供位移包和原始烘焙几何");
        if (sourceGeometryArg >= 0 && geometryArg >= 0 &&
            Path.GetFullPath(args[sourceGeometryArg + 1]) == Path.GetFullPath(args[geometryArg + 1]))
            throw new InvalidOperationException("王蝉原始烘焙几何和回放输出路径相同");
        var rigReportPath = Path.Combine(Path.GetDirectoryName(args[reportArg + 1]), "rig-report.json");
        var evidence = JsonUtility.FromJson<RigReport>(File.ReadAllText(rigReportPath));
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        if (playerArg >= 0)
        {
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
            if (!pipeline)
                throw new InvalidOperationException("独立场缺少 URP 管线");
            GraphicsSettings.defaultRenderPipeline = pipeline;
            QualitySettings.renderPipeline = pipeline;
            AssetDatabase.ImportAsset(ModelPath, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
        }
        var source = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath);
        if (!source)
            throw new InvalidOperationException("王蝉 GLB 未导入为 Unity 对象");
        var model = (GameObject)PrefabUtility.InstantiatePrefab(source);
        var report = new Report { unity = Application.unityVersion,
            realtimeRequested = args.Contains("-s4WangChanRealtime"),
            sourceSha256 = Fingerprint(ModelPath) };
        if (report.realtimeRequested && clipArg >= 0)
            throw new InvalidOperationException("运行时修正与离线位移包须分别验收");
        var motionFingerprints = Actions.ToDictionary(action => action,
            action => Fingerprint(MotionPath(action)), StringComparer.Ordinal);
        Avatar avatar = null;
        try
        {
            var root = model.GetComponentsInChildren<Transform>().Single(node => node.name == "Hips").parent;
            var nodes = root.GetComponentsInChildren<Transform>();
            var byName = nodes.ToDictionary(node => Normalize(node.name));
            var bindings = new List<HumanBone>();
            report.requiredBones = true;
            for (var index = 0; index < HumanTrait.BoneCount; index++)
            {
                var label = HumanTrait.BoneName[index];
                if (byName.TryGetValue(Normalize(label), out var node))
                    bindings.Add(new HumanBone { humanName = label, boneName = node.name,
                        limit = new HumanLimit { useDefaultValues = true } });
                else if (HumanTrait.RequiredBone(index))
                    report.requiredBones = false;
            }
            report.mappedBones = bindings.Count;
            var rest = nodes.Select(node => (node.localPosition, node.localRotation, node.localScale)).ToArray();
            var byHuman = bindings.ToDictionary(binding => binding.humanName,
                binding => byName[Normalize(binding.boneName)]);
            try
            {
                S0HumanoidPose.AlignArms(root, byHuman);
                report.maximumArmAlignmentErrorDegrees = MaximumArmAlignmentError(root, byHuman);
                var humanoid = new HumanDescription { human = bindings.ToArray(), skeleton = nodes.Select(node =>
                    new SkeletonBone { name = node.name, position = node.localPosition, rotation = node.localRotation,
                        scale = node.localScale }).ToArray(), armStretch = .05f, legStretch = .05f,
                    upperArmTwist = .35f, lowerArmTwist = .35f, upperLegTwist = .5f, lowerLegTwist = .5f };
                avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, humanoid);
            }
            finally
            {
                Restore();
            }
            report.valid = avatar && avatar.isValid;
            report.humanoid = avatar && avatar.isHuman;
            var parts = model.GetComponentsInChildren<SkinnedMeshRenderer>();
            report.skinnedParts = parts.Length;
            if (report.valid && report.humanoid)
            {
                var animator = root.gameObject.AddComponent<Animator>();
                animator.avatar = avatar;
                animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
                var boots = parts.Single(part => part.name == "WangChan_01");
                report.toes.Add(MeasureToe(animator, root, boots, HumanBodyBones.LeftToes));
                Restore();
                report.toes.Add(MeasureToe(animator, root, boots, HumanBodyBones.RightToes));
                Restore();
                var robe = parts.Single(part => part.name == "WangChan_00");
                var neutral = Bake(robe);
                var robeEdges = Edges(robe.sharedMesh);
                var clipData = clipArg < 0 ? null : File.ReadAllBytes(args[clipArg + 1]);
                if (clipData != null)
                {
                    using var hash = SHA256.Create();
                    report.robeClipSha256 = Hex(hash.ComputeHash(clipData));
                    report.robeSourceGeometrySha256 = Fingerprint(args[sourceGeometryArg + 1]);
                }
                using var playback = clipData == null ? null : new WangChanRobePlayback(robe, model.transform,
                    clipData, report.sourceSha256, report.robeSourceGeometrySha256, motionFingerprints);
                using var geometry = MotionGeometry.Open(args, parts);
                var midpoints = args.Contains("-s4WangChanMidpoints");
                S4HanLiClothClearance realtime = null;
                if (report.realtimeRequested || playerArg >= 0)
                {
                    realtime = root.gameObject.AddComponent<S4HanLiClothClearance>();
                    realtime.ConfigureLimbWeightedRobe(animator, robe);
                }
                if (playerArg >= 0)
                {
                    BuildPlayer(model, animator, realtime, report.sourceSha256, args[playerArg + 1]);
                    return;
                }

                foreach (var replay in evidence.unityReplays ?? Array.Empty<Replay>())
                {
                    Restore();
                    report.robeReplays.Add(MeasureReplay(robe, neutral, byName, replay));
                }
                foreach (var action in Actions)
                {
                    Restore();
                    var motion = MeasureMotion(animator, robe, action, neutral, robeEdges, geometry, playback, realtime, midpoints);
                    motion.inputSha256 = motionFingerprints[action];
                    report.motions.Add(motion);
                }
            }
            if (geometryArg >= 0 && report.motions.Count == Actions.Length)
                report.geometrySha256 = Fingerprint(args[geometryArg + 1]);

            void Restore()
            {
                for (int index = 0; index < nodes.Length; index++)
                {
                    nodes[index].SetLocalPositionAndRotation(rest[index].localPosition, rest[index].localRotation);
                    nodes[index].localScale = rest[index].localScale;
                }
            }
        }
        finally
        {
            if (avatar && !AssetDatabase.Contains(avatar))
                UnityEngine.Object.DestroyImmediate(avatar);
            UnityEngine.Object.DestroyImmediate(model);
        }
        File.WriteAllText(args[reportArg + 1], JsonUtility.ToJson(report, true));
        if (!report.valid || !report.humanoid || !report.requiredBones || report.skinnedParts != 34 ||
            report.maximumArmAlignmentErrorDegrees > .1f ||
            report.toes.Count != 2 || report.toes.Any(toe => toe.shoePoints < 20 || toe.degrees < 8 || toe.movementM < .015f) ||
            report.motions.Count != 4 || report.motions.Any(motion => motion.frames < 10 || motion.maxClothMotionM < .1f))
            throw new InvalidOperationException("王蝉 Unity 冷验有未达标项目");
        if (evidence.unityReplays?.Length > 0 && (report.robeReplays.Count != 4 || report.robeReplays.Any(row => !row.passed)))
            throw new InvalidOperationException("王蝉衣袍修正关键姿态未通过边长门槛");
        if (report.realtimeRequested && report.motions.All(motion => motion.realtimeFramesWithCorrection == 0))
            throw new InvalidOperationException("王蝉运行时模式未修正任何实测顶点");
    }

    static string MotionPath(string action) => $"Assets/Motions/{action}.fbx";

    static void BuildPlayer(GameObject model, Animator animator, S4HanLiClothClearance clearance, string fingerprint,
        string path)
    {
        Directory.CreateDirectory("Assets/Realtime");
        const string avatarPath = "Assets/Realtime/WangChanAvatar.asset";
        AssetDatabase.DeleteAsset(avatarPath);
        AssetDatabase.CreateAsset(animator.avatar, avatarPath);
        var harness = model.AddComponent<WangChanRealtimePlayer>();
        harness.animator = animator;
        harness.clearance = clearance;
        harness.clips = Actions.Select(LoadMotion).ToArray();
        harness.actionNames = Actions;
        harness.sourceSha256 = fingerprint;
        var camera = new GameObject("Main Camera").AddComponent<Camera>();
        camera.tag = "MainCamera";
        camera.transform.position = new Vector3(1.1f, 1.23f, -3.2f);
        camera.transform.LookAt(new Vector3(0, .91f, 0));
        camera.fieldOfView = 41f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.19f, .23f, .28f);
        var light = new GameObject("Key").AddComponent<Light>();
        light.type = LightType.Directional;
        light.transform.rotation = Quaternion.Euler(39f, -36f, 0f);
        light.intensity = 1.45f;
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.53f, .53f, .55f);
        var floor = GameObject.CreatePrimitive(PrimitiveType.Plane);
        floor.transform.position = Vector3.down * .025f;
        var material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        material.SetColor("_BaseColor", new Color(.19f, .22f, .24f));
        AssetDatabase.DeleteAsset("Assets/Realtime/Floor.mat");
        AssetDatabase.CreateAsset(material, "Assets/Realtime/Floor.mat");
        floor.GetComponent<Renderer>().sharedMaterial = material;
        const string scenePath = "Assets/Realtime/WangChan.unity";
        EditorSceneManager.SaveScene(model.scene, scenePath);
        PlayerSettings.productName = "S4WangChan";
        PlayerSettings.runInBackground = true;
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
            scenes = new[] { scenePath }, locationPathName = path,
            target = BuildTarget.StandaloneOSX, options = BuildOptions.Development
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"王蝉 Metal 场构建失败：{build.summary.result}");
    }

    static string Hex(byte[] hash) => string.Concat(hash.Select(value => value.ToString("x2")));

    static string Fingerprint(string path)
    {
        using var hash = SHA256.Create();
        using var stream = File.OpenRead(path);
        return Hex(hash.ComputeHash(stream));
    }

    static float MaximumArmAlignmentError(Transform root, Dictionary<string, Transform> byHuman)
    {
        var maximum = 0f;
        foreach (var side in new[] { "Left", "Right" })
        {
            if (!byHuman.TryGetValue(side + "UpperArm", out var upper) ||
                !byHuman.TryGetValue(side + "LowerArm", out var lower) ||
                !byHuman.TryGetValue(side + "Hand", out var hand))
                return 180f;
            var upperAngle = Vector3.Angle(lower.position - upper.position, root.right);
            var lowerAngle = Vector3.Angle(hand.position - lower.position, root.right);
            maximum = Mathf.Max(maximum, Mathf.Min(upperAngle, 180f - upperAngle),
                Mathf.Min(lowerAngle, 180f - lowerAngle));
        }
        return maximum;
    }

    static ReplayEvidence MeasureReplay(SkinnedMeshRenderer robe, Vector3[] neutral,
        Dictionary<string, Transform> bones, Replay replay)
    {
        var mesh = robe.sharedMesh;
        var blend = mesh.GetBlendShapeIndex(replay.shape);
        if (blend < 0)
            throw new InvalidOperationException("GLB 缺衣袍修正形态 " + replay.shape);
        foreach (var rotation in replay.bones)
        {
            var bone = bones[Normalize(rotation.bone)];
            bone.rotation = Quaternion.AngleAxis(rotation.degrees, rotation.axis) * bone.rotation;
        }
        var raw = Bake(robe);
        var fullWeight = mesh.GetBlendShapeFrameWeight(blend, mesh.GetBlendShapeFrameCount(blend) - 1);
        robe.SetBlendShapeWeight(blend, fullWeight);
        var corrected = Bake(robe);
        robe.SetBlendShapeWeight(blend, 0);

        var row = new ReplayEvidence { shape = replay.shape, fullBlendWeight = fullWeight };
        var edges = Edges(mesh);
        (_, row.stretchedEdgesBefore, _) = MeasureEdges(neutral, raw, edges);
        (row.measuredEdges, row.stretchedEdgesAfter, row.compressedEdgesAfter) = MeasureEdges(neutral, corrected, edges);
        for (var index = 0; index < corrected.Length; index++)
            row.maxCorrectionM = Mathf.Max(row.maxCorrectionM, Vector3.Distance(raw[index], corrected[index]));
        row.passed = row.measuredEdges > 0 && row.maxCorrectionM > .0001f &&
            Mathf.Max(row.stretchedEdgesAfter, row.compressedEdgesAfter) <= row.measuredEdges * .01f;
        return row;
    }

    static HashSet<(int first, int second)> Edges(Mesh mesh)
    {
        // UV 缝可能拆成两个渲染顶点，按绑定位置合并索引以便沿用 Blender 边长分母。
        var vertices = mesh.vertices;
        var triangles = mesh.triangles;
        var coincident = new Dictionary<Vector3Int, int>();
        var representatives = new int[vertices.Length];
        for (var index = 0; index < vertices.Length; index++)
        {
            var quantized = Vector3Int.RoundToInt(vertices[index] * 1000000);
            if (!coincident.TryGetValue(quantized, out var source))
                coincident.Add(quantized, source = index);
            representatives[index] = source;
        }
        var edges = new HashSet<(int first, int second)>();
        for (var index = 0; index < triangles.Length; index += 3)
        {
            AddEdge(representatives[triangles[index]], representatives[triangles[index + 1]]);
            AddEdge(representatives[triangles[index + 1]], representatives[triangles[index + 2]]);
            AddEdge(representatives[triangles[index + 2]], representatives[triangles[index]]);
        }
        return edges;

        void AddEdge(int first, int second) => edges.Add((Mathf.Min(first, second), Mathf.Max(first, second)));
    }

    static (int measured, int stretches, int compressions) MeasureEdges(Vector3[] neutral, Vector3[] posed,
        IEnumerable<(int first, int second)> edges)
    {
        int measured = 0, stretches = 0, compressions = 0;
        foreach (var (first, second) in edges)
        {
            var length = Vector3.Distance(neutral[first], neutral[second]);
            if (length <= .000001f)
                continue;
            measured++;
            var ratio = Vector3.Distance(posed[first], posed[second]) / length;
            stretches += ratio > 1.5f ? 1 : 0;
            compressions += ratio < .5f ? 1 : 0;
        }
        return (measured, stretches, compressions);
    }

    static string Normalize(string name) => new(name.Where(char.IsLetterOrDigit).Select(char.ToLowerInvariant).ToArray());

    static Vector3[] Bake(SkinnedMeshRenderer mesh)
    {
        var scratch = new Mesh();
        try
        {
            mesh.BakeMesh(scratch);
            return scratch.vertices;
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(scratch);
        }
    }

    static Toe MeasureToe(Animator animator, Transform root, SkinnedMeshRenderer renderer, HumanBodyBones bone)
    {
        var toe = animator.GetBoneTransform(bone);
        if (!toe)
            throw new InvalidOperationException("Humanoid 缺少鞋尖 " + bone);
        var boneIndex = Array.IndexOf(renderer.bones, toe);
        var weights = renderer.sharedMesh.boneWeights;
        var samples = Enumerable.Range(0, weights.Length).Where(index =>
            weights[index].boneIndex0 == boneIndex && weights[index].weight0 >= .65f).ToArray();
        var initialRotation = toe.localRotation;
        var initial = Bake(renderer);
        var trait = Array.FindIndex(HumanTrait.BoneName, name => Normalize(name) == Normalize(bone.ToString()));
        var muscle = Enumerable.Range(0, 3).Select(axis => HumanTrait.MuscleFromBone(trait, axis)).First(index => index >= 0);
        using var handler = new HumanPoseHandler(animator.avatar, root);
        var pose = new HumanPose();
        handler.GetHumanPose(ref pose);
        pose.muscles[muscle] = .65f;
        handler.SetHumanPose(ref pose);
        var moved = Bake(renderer);
        return new Toe { bone = bone.ToString(), shoePoints = samples.Length,
            degrees = Quaternion.Angle(initialRotation, toe.localRotation),
            movementM = samples.Max(index => Vector3.Distance(initial[index], moved[index])) };
    }

    static AnimationClip LoadMotion(string action)
    {
        var path = MotionPath(action);
        var importer = (ModelImporter)AssetImporter.GetAtPath(path);
        if (importer.animationType != ModelImporterAnimationType.Human || importer.optimizeGameObjects)
        {
            importer.animationType = ModelImporterAnimationType.Human;
            importer.optimizeGameObjects = false;
            importer.SaveAndReimport();
        }
        return AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
            .Single(item => !item.name.StartsWith("__preview__", StringComparison.Ordinal) && item.humanMotion && item.length > .08f);
    }

    static Motion MeasureMotion(Animator animator, SkinnedMeshRenderer robe, string action,
        Vector3[] neutral, HashSet<(int first, int second)> edges, MotionGeometry geometry,
        WangChanRobePlayback playback, S4HanLiClothClearance realtime, bool midpoints)
    {
        var clip = LoadMotion(action);
        animator.Rebind();
        var knee = animator.GetBoneTransform(HumanBodyBones.LeftLowerLeg);
        var graph = PlayableGraph.Create("王蝉重定向");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var playable = AnimationClipPlayable.Create(graph, clip);
        AnimationPlayableOutput.Create(graph, action, animator).SetSourcePlayable(playable);
        graph.Play();
        graph.Evaluate(0);
        var rest = Bake(robe);
        var kneeRotation = knee.localRotation;
        var row = new Motion { action = action, clip = clip.name, duration = clip.length,
            frames = Mathf.CeilToInt(clip.length * 30) + 1 };
        if (midpoints)
            row.frames = (row.frames - 1) * 2 + 1;
        try
        {
            for (int i = 0; i < row.frames; i++)
            {
                var time = clip.length * i / (row.frames - 1);
                playable.SetTime(time);
                graph.Evaluate(0);
                if (realtime)
                {
                    realtime.Correct();
                    if (realtime.CorrectedVertices > 0)
                        row.realtimeFramesWithCorrection++;
                    row.peakCorrectedVertices = Mathf.Max(row.peakCorrectedVertices, realtime.CorrectedVertices);
                    row.peakRealtimeDisplacementM = Mathf.Max(row.peakRealtimeDisplacementM, realtime.MaxDisplacement);
                }
                var posed = playback == null ? Bake(robe) : playback.Apply(action, time, clip.length).vertices;
                geometry?.Sample(action, time, posed);
                var (measured, stretch, compression) = MeasureEdges(neutral, posed, edges);
                row.measuredRobeEdges = measured;
                row.edgeFailureFrames += Mathf.Max(stretch, compression) > measured * .01f ? 1 : 0;
                row.maxStretchedEdges = Mathf.Max(row.maxStretchedEdges, stretch);
                row.maxCompressedEdges = Mathf.Max(row.maxCompressedEdges, compression);
                for (var vertex = 0; vertex < posed.Length; vertex++)
                    row.maxClothMotionM = Mathf.Max(row.maxClothMotionM, Vector3.Distance(rest[vertex], posed[vertex]));
                row.maxKneeRotation = Mathf.Max(row.maxKneeRotation, Quaternion.Angle(kneeRotation, knee.localRotation));
            }
            return row;
        }
        finally
        {
            playback?.Clear();
            if (realtime)
                realtime.RestoreMesh();
            graph.Destroy();
        }
    }

    sealed class MotionGeometry : IDisposable
    {
        readonly BinaryWriter output;
        readonly SkinnedMeshRenderer[] parts;

        MotionGeometry(string path, SkinnedMeshRenderer[] parts)
        {
            this.parts = parts;
            output = new BinaryWriter(File.Create(path));
            output.Write(1);
            foreach (var part in parts)
            {
                var triangles = part.sharedMesh.triangles;
                output.Write(triangles.Length);
                foreach (var index in triangles)
                    output.Write(index);
                WritePoints(part, Bake(part));
            }
        }

        public static MotionGeometry Open(string[] args, SkinnedMeshRenderer[] parts)
        {
            var option = Array.IndexOf(args, "-s4WangChanGeometry");
            return option >= 0 ? new MotionGeometry(args[option + 1], new[] { "00", "01", "06", "07" }
                .Select(id => parts.Single(part => part.name == "WangChan_" + id)).ToArray()) : null;
        }

        public void Sample(string action, float seconds, Vector3[] robePoints)
        {
            output.Write(action);
            output.Write(seconds);
            WritePoints(parts[0], robePoints);
            foreach (var part in parts.Skip(1))
                WritePoints(part, Bake(part));
        }

        void WritePoints(SkinnedMeshRenderer part, Vector3[] points)
        {
            output.Write(points.Length);
            var transform = part.localToWorldMatrix;
            foreach (var point in points)
            {
                var world = transform.MultiplyPoint3x4(point);
                // Blender 与 Unity 的右手/左手坐标约定不同。
                output.Write(-world.x);
                output.Write(-world.z);
                output.Write(world.y);
            }
        }

        public void Dispose() => output.Dispose();
    }
}

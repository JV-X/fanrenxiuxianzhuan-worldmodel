using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

public static class S0UnityLab
{
    const string Generated = "Assets/S0Generated";
    const string ScenePath = Generated + "/S0Lab.unity";
    static readonly string[] Required = { "MoJiao", "HanLi", "FlyingSword", "Pine", "RidgeRock", "StoneSteps" };
    static readonly string[] VariantGroups = { "Pine", "RidgeRock" };
    static readonly string[] HumanBoneNames = HumanTrait.BoneName;

    [Serializable]
    sealed class Report
    {
        public string mode;
        public string unityVersion;
        public string graphicsDevice;
        public string scene = ScenePath;
        public string automatedStatus;
        public string s0Status;
        public AssetResult[] assets;
        public StairResult stairs;
        public MotionResult[] motions;
        public RagdollResult[] falls;
        public S0LodCheck.Result[] lods;
        public string[] screenshots;
        public string[] pendingManual;
    }

    [Serializable]
    sealed class AssetResult
    {
        public string slot;
        public string importedSource;
        public string status;
        public int renderers;
        public int triangles;
        public int skinnedRenderers;
        public int bones;
        public int texturedMaterials;
        public bool humanoidAvatar;
        public Vector3 boundsMin;
        public Vector3 boundsSize;
        public float floorOffset;
    }

    [Serializable]
    sealed class StairResult
    {
        public string status;
        public string colliderSource;
        public int meshColliders;
        public int samples;
        public float distance;
        public float firstSurface;
        public float lastSurface;
        public float highestCapsuleBase;
        public float largestHeightIncrease;
        public Vector3 finalCapsuleBase;
        public TreadResult[] treads = Array.Empty<TreadResult>();
    }

    [Serializable]
    sealed class TreadResult
    {
        public float rise;
        public float start;
        public float end;
    }

    [Serializable]
    sealed class MotionResult
    {
        public string name;
        public string source;
        public string status;
        public float clipSeconds;
        public bool humanoid;
        public float rightFootTravel;
        public float meshVertexTravel;
        public float minFootHeight;
        public float minMeshBottom;
        public float maxMeshBottom;
    }

    [Serializable]
    sealed class RagdollResult
    {
        public string test;
        public string status;
        public int bodies;
        public string targetCollider;
        public int contactColliders;
        public int otherContactColliders;
        public float lowestBounds;
        public float highestBounds;
        public float lowestColliderGroundDifference;
        public float seconds;
    }

    sealed class Slot
    {
        public AssetResult report;
        public Transform model;
    }

    [MenuItem("S0/打开验收场")]
    public static void Open()
    {
        if (!File.Exists(ScenePath))
        {
            Debug.Log("请先在仓库运行 tools/asset_pipeline/run_unity_lab.sh，生成验收场。");
            return;
        }
        if (EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
            EditorSceneManager.OpenScene(ScenePath);
    }

    public static void RunBatch()
    {
        var args = Environment.GetCommandLineArgs();
        var mode = RequireArgument(args, "-s0Mode");
        var output = RequireArgument(args, "-s0Output");
        Directory.CreateDirectory(output);

        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
            throw new InvalidOperationException("Unity 无可用图形设备，无法生成实机截图。");

        ConfigureFbxImporters();
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        BuildEnvironment(out var stepsPosition, out var slopeAnchor, out var waterAnchor,
            out var slopeCollider, out var waterCollider);
        var assets = new List<Slot>();
        var positions = new[] {
            new Vector3(-5.2f, 0, 2f), new Vector3(-3.3f, 0, -2.2f), new Vector3(-1.25f, 0.55f, -2.2f),
            new Vector3(0.2f, 0, 6.8f), new Vector3(6.6f, 0, 0f), stepsPosition };
        for (var i = 0; i < Required.Length; i++)
            assets.Add(Import(Required[i], positions[i]));

        for (var group = 0; group < VariantGroups.Length; group++)
        {
            for (var i = 1; i <= 5; i++)
            {
                var slot = Import($"{VariantGroups[group]}-{i:00}", Vector3.zero);
                if (mode != "baseline" || slot.model)
                    assets.Add(slot);
            }
        }

        var provenance = mode == "baseline" ? Array.Empty<S0LodCheck.Provenance>() : S0LodCheck.ReadProvenance(output);
        var lods = mode == "baseline" ? Array.Empty<S0LodCheck.Result>() : assets
            .Where(slot => slot.report.slot.StartsWith("Pine", StringComparison.Ordinal) ||
                slot.report.slot.StartsWith("RidgeRock", StringComparison.Ordinal))
            .Select(slot => S0LodCheck.SetUp(slot.report.slot, slot.model, Generated + "/LOD",
                provenance.FirstOrDefault(entry => entry.slot == slot.report.slot)))
            .ToArray();
        var lodsPassed = lods.Length == 12 && lods.All(result => result.status == "PASS");
        var pineRow = ArrangeVariants(assets, "Pine", 18f);
        var rockRow = ArrangeVariants(assets, "RidgeRock", 28f);
        var hanLi = assets[1];
        var hanLiAnimator = EnsureAvatar(hanLi.model);
        hanLi.report.humanoidAvatar = hanLiAnimator && hanLiAnimator.avatar && hanLiAnimator.avatar.isHuman && hanLiAnimator.avatar.isValid;

        var stepModel = assets[5].model;
        var colliders = stepModel ? AddStairColliders(stepModel) : Array.Empty<MeshCollider>();
        var stepBounds = stepModel ? RendererBounds(stepModel.gameObject) : new Bounds(stepsPosition, Vector3.zero);
        var controller = CreateProbe(new Vector3(stepsPosition.x, 0.02f, stepBounds.min.z - 0.8f));
        var stairs = ProbeStairs(controller, stepBounds, stepsPosition.y, colliders);
        var cameraPositions = new[] {
            ("01-全场", new Vector3(12, 9, -13), new Vector3(0, 0.7f, 2f)),
            ("02-韩立正轴", new Vector3(0, 0.22f, 1.1f), Vector3.zero),
            ("03-韩立背侧", new Vector3(0.76f, 0.18f, -0.9f), Vector3.zero),
            ("04-墨蛟正侧", new Vector3(0.8f, 0.44f, 0.9f), Vector3.zero),
            ("05-墨蛟反侧", new Vector3(-0.9f, 0.3f, -0.8f), Vector3.zero),
            ("06-石阶与松石", new Vector3(8f, 5.2f, -6.8f), new Vector3(4.8f, 0.7f, 0.8f)),
            ("07-斜坡", new Vector3(-13f, 4.1f, -5.8f), new Vector3(-9.6f, 0.7f, -2.6f)),
            ("08-浅水", new Vector3(13f, 4.1f, -1.2f), new Vector3(10f, 0.15f, -4.6f)),
            ("09-松树变体", new Vector3(0f, 15f, 6.6f), new Vector3(0f, 2.5f, 18f)),
            ("13-山石变体", new Vector3(0f, 8f, 22f), new Vector3(0f, .65f, 28f)),
        };
        var cameras = cameraPositions.Select(view => MakeCamera(view.Item1, view.Item2, view.Item3)).ToArray();
        for (var i = 1; i < 5; i++)
        {
            var asset = assets[i < 3 ? 1 : 0];
            if (asset.model)
                Frame(cameras[i], RendererBounds(asset.model.gameObject), cameraPositions[i].Item2);
            else
                cameras[i].transform.LookAt(positions[i < 3 ? 1 : 0]);
        }

        FrameRow(cameras[8], pineRow);
        FrameRow(cameras[9], rockRow, 1f);

        var motionInputs = ListMotions().ToArray();
        var controls = new GameObject("验收控制").AddComponent<S0LabControls>();
        controls.cameras = cameras;
        controls.stairProbe = controller;
        controls.hanLi = hanLi.model;
        controls.moJiao = assets[0].model;
        controls.hanLiAnimator = hanLiAnimator;
        controls.motions = motionInputs.SelectMany(input => input.clips).ToArray();
        controls.slopeAnchor = slopeAnchor;
        controls.waterAnchor = waterAnchor;
        controls.SelectView(0);
        EditorSceneManager.SaveScene(scene, ScenePath);

        var screenshots = new List<string>();
        for (var i = 0; i < cameras.Length; i++)
        {
            if (i is 1 or 2 && !hanLi.model)
                continue;
            if (i is 3 or 4 && !assets[0].model)
                continue;
            if (i == 8 && pineRow.size == Vector3.zero || i == 9 && rockRow.size == Vector3.zero)
                continue;
            screenshots.Add(Capture(cameras[i], cameras[i].name, output));
        }

        if (stairs.status == "PASS")
        {
            var probeStart = controller.transform.position;
            controller.enabled = false;
            controller.transform.position = stairs.finalCapsuleBase;
            screenshots.Add(Capture(cameras[5], "12-石阶通行终点", output));
            controller.transform.position = probeStart;
            controller.enabled = true;
        }
        var motions = new List<MotionResult>();
        foreach (var (source, clips) in motionInputs)
        {
            if (clips.Length == 0)
                motions.Add(new MotionResult { source = source, status = "CLIP_MISSING" });
            foreach (var clip in clips)
                motions.Add(SampleMotion(hanLiAnimator, clip, source, cameras[1], output, motions.Count, screenshots));
        }
        var falls = new[] {
            ProbeFall("韩立斜坡", hanLi.model, slopeAnchor, slopeCollider, false, cameras[6], output, 0, screenshots),
            ProbeFall("墨蛟斜坡", assets[0].model, slopeAnchor, slopeCollider, true, cameras[6], output, 1, screenshots),
            ProbeFall("墨蛟浅水", assets[0].model, waterAnchor, waterCollider, true, cameras[7], output, 2, screenshots),
        };
        var baseAssetsPassed = assets.Take(5).All(slot => slot.report.status == "IMPORTED");
        var autoPass = mode switch {
            "baseline" => baseAssetsPassed && (stairs.status == "PASS" || stairs.status == "MISSING"),
            "environment" => lodsPassed && stairs.status == "PASS" && assets.Skip(3).All(slot => slot.report.status == "IMPORTED"),
            _ => lodsPassed && assets.All(slot => slot.report.status == "IMPORTED") && stairs.status == "PASS" &&
                hanLi.report.humanoidAvatar && motions.Count > 0 && motions.All(result => result.status == "SAMPLED") &&
                falls.All(result => result.status == "SIMULATED"),
        };

        var report = new Report {
            mode = mode,
            unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceName,
            automatedStatus = autoPass ? "PASS" : "FAIL",
            s0Status = "PENDING",
            assets = assets.Select(slot => slot.report).ToArray(),
            stairs = stairs,
            motions = motions.ToArray(),
            falls = falls,
            lods = lods,
            screenshots = screenshots.ToArray(),
            pendingManual = new[] {
                "用正式模型与原片盲测帧核对外形、正前方向和模型脚底原点。",
                "检查连续动作的脚底、宽袖、衣摆和墨蛟盘身。定帧仅证明动作输入在 Unity 中改变了网格。",
                "检查飞剑站姿、御剑悬停急转、服装防穿模及根运动。人工核对倒地贴合、切换平滑度和水潭中的表现。",
                "将松石和石台与全览设定板对照，并检查五种变体在实机场景中的差异。"
            }
        };
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true) + "\n");
        AssetDatabase.SaveAssets();
    }

    static string RequireArgument(string[] args, string key)
    {
        var index = Array.IndexOf(args, key);
        if (index < 0 || index + 1 == args.Length)
            throw new ArgumentException($"Unity 验收缺少参数 {key}。");
        return args[index + 1];
    }

    static void ConfigureFbxImporters()
    {
        foreach (var path in Directory.GetFiles(Generated, "*.fbx", SearchOption.AllDirectories))
        {
            var expectedType = path.Contains("/Motions/") || Path.GetFileNameWithoutExtension(path) == "HanLi"
                ? ModelImporterAnimationType.Human : ModelImporterAnimationType.Generic;
            var importer = AssetImporter.GetAtPath(path) as ModelImporter;
            if (!importer)
                continue;
            if (importer.animationType == expectedType && !importer.optimizeGameObjects)
                continue;
            importer.animationType = expectedType;
            importer.optimizeGameObjects = false;
            importer.SaveAndReimport();
        }
    }

    static Slot Import(string name, Vector3 position)
    {
        var report = new AssetResult { slot = name, status = "MISSING" };
        var source = new[] { $"{Generated}/Imports/{name}.glb", $"{Generated}/Imports/{name}.fbx" }.FirstOrDefault(File.Exists);
        if (source == null)
            return new Slot { report = report };

        report.importedSource = source;
        report.status = "IMPORT_FAILED";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(source);
        if (!prefab)
            return new Slot { report = report };

        var model = new GameObject(name).transform;
        var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab, SceneManager.GetActiveScene());
        instance.transform.SetParent(model, false);
        var renderers = instance.GetComponentsInChildren<Renderer>();
        var skins = instance.GetComponentsInChildren<SkinnedMeshRenderer>();
        var meshes = instance.GetComponentsInChildren<MeshFilter>().Select(filter => filter.sharedMesh)
            .Concat(skins.Select(skin => skin.sharedMesh)).Where(mesh => mesh);
        var importedBounds = RendererBounds(instance);
        report.renderers = renderers.Length;
        report.skinnedRenderers = skins.Length;
        report.bones = skins.SelectMany(skin => skin.bones).Where(bone => bone).Distinct().Count();
        report.boundsMin = importedBounds.min;
        report.boundsSize = importedBounds.size;
        report.triangles = meshes.Sum(mesh => Enumerable.Range(0, mesh.subMeshCount)
            .Where(index => mesh.GetTopology(index) == MeshTopology.Triangles)
            .Sum(index => (int)mesh.GetIndexCount(index) / 3));
        report.texturedMaterials = renderers.SelectMany(renderer => renderer.sharedMaterials)
            .Where(material => material && material.mainTexture).Distinct().Count();
        if (report.renderers == 0 || report.triangles == 0)
        {
            UnityEngine.Object.DestroyImmediate(model.gameObject);
            return new Slot { report = report };
        }

        report.status = "IMPORTED";
        report.floorOffset = -importedBounds.min.y;
        model.position = position + Vector3.up * report.floorOffset;
        return new Slot { report = report, model = model };
    }

    static Bounds RendererBounds(GameObject instance)
    {
        var renderers = instance.GetComponentsInChildren<Renderer>();
        if (renderers.Length == 0)
            return new Bounds(instance.transform.position, Vector3.zero);
        var bounds = RenderedGeometryBounds(renderers[0]);
        foreach (var renderer in renderers.Skip(1))
            bounds.Encapsulate(RenderedGeometryBounds(renderer));
        return bounds;
    }

    static Bounds RenderedGeometryBounds(Renderer renderer)
    {
        if (renderer is not SkinnedMeshRenderer skin || !skin.sharedMesh)
            return renderer.bounds;
        var mesh = new Mesh();
        try
        {
            skin.BakeMesh(mesh);
            var points = mesh.vertices;
            if (points.Length == 0)
                return renderer.bounds;
            var toWorld = skin.localToWorldMatrix;
            var bounds = new Bounds(toWorld.MultiplyPoint3x4(points[0]), Vector3.zero);
            foreach (var point in points)
                bounds.Encapsulate(toWorld.MultiplyPoint3x4(point));
            return bounds;
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(mesh);
        }
    }

    static Bounds ArrangeVariants(IEnumerable<Slot> assets, string family, float rowZ)
    {
        const float gap = 1.1f;
        var variants = assets.Where(slot => slot.model && slot.report.slot.StartsWith(family + "-", StringComparison.Ordinal))
            .Select(slot => (slot.model, bounds: RendererBounds(slot.model.gameObject))).ToArray();
        if (variants.Length == 0)
            return new Bounds();

        var rowWidth = variants.Sum(entry => entry.bounds.size.x) + gap * (variants.Length - 1);
        var left = -rowWidth * .5f;
        var rows = new List<Bounds>();
        foreach (var (model, bounds) in variants)
        {
            var shift = new Vector3(left - bounds.min.x, 0, rowZ - bounds.center.z);
            model.position += shift;
            rows.Add(new Bounds(bounds.center + shift, bounds.size));
            left += bounds.size.x + gap;
        }
        var rowBounds = rows[0];
        foreach (var bounds in rows.Skip(1))
            rowBounds.Encapsulate(bounds);
        Box(family + " 变体检视区", new Vector3(0, -.175f, rowZ),
            new Vector3(rowBounds.size.x + 4f, .35f, rowBounds.size.z + 4f),
            AssetDatabase.LoadAssetAtPath<Material>(Generated + "/青灰地面.mat"));
        return rowBounds;
    }

    static void FrameRow(Camera camera, Bounds bounds, float zDirection = -1f)
    {
        if (bounds.size == Vector3.zero)
            return;
        camera.orthographic = true;
        camera.orthographicSize = Mathf.Max(bounds.extents.x / camera.aspect, (bounds.extents.y + bounds.extents.z) * .75f) * 1.13f;
        camera.transform.position = bounds.center + new Vector3(0, 17f, zDirection * 23f);
        camera.transform.LookAt(bounds.center);
    }

    static Animator EnsureAvatar(Transform model)
    {
        if (!model)
            return null;
        var animator = model.GetComponentsInChildren<Animator>()
            .FirstOrDefault(candidate => candidate.avatar && candidate.avatar.isHuman && candidate.avatar.isValid);
        if (animator)
            return animator;

        var root = model.GetChild(0);
        var transforms = root.GetComponentsInChildren<Transform>();
        var humanBones = new List<HumanBone>();
        for (var i = 0; i < HumanBoneNames.Length; i++)
        {
            var label = HumanBoneNames[i];
            var expected = NormalizeBoneName(label);
            var match = transforms.FirstOrDefault(bone => NormalizeBoneName(bone.name) == expected);
            if (!match && label == "Hips")
                match = transforms.FirstOrDefault(bone => NormalizeBoneName(bone.name) == "pelvis");
            if (match)
                humanBones.Add(new HumanBone { boneName = match.name, humanName = label, limit = new HumanLimit { useDefaultValues = true } });
            else if (HumanTrait.RequiredBone(i))
                return null;
        }

        var skeleton = transforms.Select(bone => new SkeletonBone {
            name = bone.name, position = bone.localPosition, rotation = bone.localRotation, scale = bone.localScale
        }).ToArray();

        var desc = new HumanDescription {
            human = humanBones.ToArray(), skeleton = skeleton, armStretch = .05f, legStretch = .05f,
            upperArmTwist = .5f, lowerArmTwist = .5f, upperLegTwist = .5f, lowerLegTwist = .5f,
            feetSpacing = 0, hasTranslationDoF = false
        };
        var avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, desc);
        if (!avatar || !avatar.isValid || !avatar.isHuman)
        {
            if (avatar)
                UnityEngine.Object.DestroyImmediate(avatar);
            return null;
        }

        var avatarPath = Generated + "/HanLi-Avatar.asset";
        AssetDatabase.DeleteAsset(avatarPath);
        avatar.name = "HanLi";
        AssetDatabase.CreateAsset(avatar, avatarPath);
        animator = root.GetComponent<Animator>();
        if (!animator)
            animator = root.gameObject.AddComponent<Animator>();
        animator.avatar = avatar;
        animator.applyRootMotion = false;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        return animator;
    }

    static string NormalizeBoneName(string label)
    {
        var normalized = new string(label.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
        const string mixamo = "mixamorig";
        return normalized.StartsWith(mixamo, StringComparison.Ordinal) ? normalized[mixamo.Length..] : normalized;
    }

    static IEnumerable<(string source, AnimationClip[] clips)> ListMotions()
    {
        foreach (var path in Directory.GetFiles(Generated + "/Motions", "*.fbx").OrderBy(path => path, StringComparer.Ordinal))
        {
            var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                .Where(clip => !clip.name.StartsWith("__preview__", StringComparison.Ordinal)).ToArray();
            yield return (Path.GetFileName(path), clips);
        }
    }

    static MotionResult SampleMotion(Animator animator, AnimationClip clip, string source, Camera camera, string output,
        int index, List<string> screenshots)
    {
        var result = new MotionResult {
            name = clip.name, source = source, clipSeconds = clip.length, humanoid = clip.humanMotion,
            status = "AVATAR_OR_CLIP_MISSING"
        };
        if (!animator || !clip.humanMotion || clip.length <= 0)
            return result;
        var transforms = animator.GetComponentsInChildren<Transform>();
        var bind = transforms.Select(bone => (bone.localPosition, bone.localRotation, bone.localScale)).ToArray();
        var foot = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        var skin = animator.GetComponentInChildren<SkinnedMeshRenderer>();
        if (!foot || !skin || !skin.sharedMesh)
            return result;

        animator.Rebind();
        var graph = PlayableGraph.Create();
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var playable = AnimationClipPlayable.Create(graph, clip);
        var playableOutput = AnimationPlayableOutput.Create(graph, clip.name, animator);
        playableOutput.SetSourcePlayable(playable);
        graph.Play();
        var baked = new Mesh();
        try
        {
            var firstFoot = Vector3.zero;
            Vector3[] firstVertices = null;
            result.minFootHeight = float.PositiveInfinity;
            result.minMeshBottom = float.PositiveInfinity;
            result.maxMeshBottom = float.NegativeInfinity;
            for (var frame = 0; frame < 5; frame++)
            {
                playable.SetTime(clip.length * frame / 5f);
                graph.Evaluate(0);
                skin.BakeMesh(baked);
                var vertices = baked.vertices;
                if (frame == 0)
                {
                    firstFoot = foot.position;
                    firstVertices = vertices;
                }
                result.rightFootTravel = Mathf.Max(result.rightFootTravel, Vector3.Distance(firstFoot, foot.position));
                result.minFootHeight = Mathf.Min(result.minFootHeight, foot.position.y);
                var toWorld = skin.localToWorldMatrix;
                var bottom = float.PositiveInfinity;
                foreach (var vertex in vertices)
                    bottom = Mathf.Min(bottom, toWorld.MultiplyPoint3x4(vertex).y);
                result.minMeshBottom = Mathf.Min(result.minMeshBottom, bottom);
                result.maxMeshBottom = Mathf.Max(result.maxMeshBottom, bottom);
                for (var i = 0; i < vertices.Length; i += Math.Max(1, vertices.Length / 1000))
                    result.meshVertexTravel = Mathf.Max(result.meshVertexTravel, Vector3.Distance(firstVertices[i], vertices[i]));
                if (frame == 1 || frame == 3)
                    screenshots.Add(Capture(camera, $"10-动作-{index + 1:00}-{frame}", output));
            }
            result.status = result.meshVertexTravel > .005f ? "SAMPLED" : "POSE_STATIC";
            return result;
        }
        finally
        {
            graph.Destroy();
            UnityEngine.Object.DestroyImmediate(baked);
            for (var i = 0; i < transforms.Length; i++)
            {
                transforms[i].SetLocalPositionAndRotation(bind[i].Item1, bind[i].Item2);
                transforms[i].localScale = bind[i].Item3;
            }
        }
    }

    static RagdollResult ProbeFall(string label, Transform actor, Transform anchor, Collider target, bool longChain, Camera camera,
        string output, int index, List<string> screenshots)
    {
        var result = new RagdollResult { test = label, targetCollider = target.name, status = "ACTOR_OR_RIG_MISSING" };
        if (!actor)
            return result;
        var position = actor.position;
        var rotation = actor.rotation;
        actor.position = anchor.position;
        using var ragdoll = S0Ragdoll.Create(actor, longChain);
        if (ragdoll == null)
        {
            actor.SetPositionAndRotation(position, rotation);
            return result;
        }

        var oldMode = Physics.simulationMode;
        Physics.simulationMode = SimulationMode.Script;
        try
        {
            Physics.SyncTransforms();
            var first = ragdoll.bodies[0].position;
            result.bodies = ragdoll.bodies.Length;
            const int frames = 150;
            for (var frame = 0; frame < frames; frame++)
                Physics.Simulate(.02f);

            var bounds = RendererBounds(actor.gameObject);
            result.lowestBounds = bounds.min.y;
            result.highestBounds = bounds.max.y;
            result.seconds = frames * .02f;
            var colliders = actor.GetComponentsInChildren<CapsuleCollider>();
            var contacts = new List<float>();
            foreach (var collider in colliders)
            {
                var bottom = collider.bounds.min.y;
                var origin = new Vector3(collider.bounds.center.x, collider.bounds.max.y + .4f, collider.bounds.center.z);
                if (!Physics.Raycast(origin, Vector3.down, out var hit, 10f, 1 << 0, QueryTriggerInteraction.Ignore))
                    continue;
                var difference = bottom - hit.point.y;
                if (hit.collider == target)
                    contacts.Add(difference);
                else if (Mathf.Abs(difference) < .15f)
                    result.otherContactColliders++;
            }
            if (contacts.Count > 0)
                result.lowestColliderGroundDifference = contacts.Min();
            result.contactColliders = contacts.Count(delta => delta > -.15f && delta < .15f);
            var moved = Vector3.Distance(ragdoll.bodies[0].position, first) > .1f;
            result.status = moved && result.contactColliders > 0 ? "SIMULATED"
                : result.otherContactColliders > 0 ? "LEFT_TARGET_SURFACE" : "NO_TARGET_CONTACT";
            Frame(camera, bounds, new Vector3(index == 2 ? .95f : -.72f, .40f, -.90f));
            screenshots.Add(Capture(camera, $"11-倒地-{index + 1:00}", output));
        }
        finally
        {
            Physics.simulationMode = oldMode;
            actor.SetPositionAndRotation(position, rotation);
        }
        return result;
    }

    static void BuildEnvironment(out Vector3 stepsPosition, out Transform slopeAnchor, out Transform waterAnchor,
        out Collider slopeCollider, out Collider waterCollider)
    {
        var material = new Dictionary<string, Material>();
        var shader = Shader.Find("Universal Render Pipeline/Lit");
        foreach (var color in new Dictionary<string, Color> {
            ["青灰地面"] = new Color(.32f, .39f, .36f),
            ["灰褐斜坡"] = new Color(.43f, .39f, .31f),
            ["青蓝水面"] = new Color(.17f, .43f, .5f),
            ["土色池岸"] = new Color(.48f, .45f, .34f),
            ["踏面探针"] = new Color(.95f, .66f, .19f)
        })
        {
            var path = Generated + "/" + color.Key + ".mat";
            var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (!mat)
            {
                mat = new Material(shader);
                AssetDatabase.CreateAsset(mat, path);
            }
            mat.color = color.Value;
            mat.SetFloat("_Smoothness", color.Key == "青蓝水面" ? .8f : .15f);
            material.Add(color.Key, mat);
        }

        var ground = material["青灰地面"];
        var edge = material["土色池岸"];
        Box("主平地", new Vector3(-1f, -.175f, 2.5f), new Vector3(19f, .35f, 27f), ground);
        Box("水潭外侧地", new Vector3(14.3f, -.175f, 2.5f), new Vector3(4.6f, .35f, 27f), ground);
        Box("水潭北岸", new Vector3(10.25f, -.175f, 5f), new Vector3(3.5f, .35f, 17f), edge);
        Box("水潭南岸", new Vector3(10.25f, -.175f, -9.5f), new Vector3(3.5f, .35f, 3f), edge);
        waterCollider = Box("潭底碰撞", new Vector3(10.25f, -.52f, -5.55f),
            new Vector3(3.5f, .26f, 4.9f), edge).GetComponent<Collider>();
        var water = Box("水面高度 -0.13 米", new Vector3(10.25f, -.15f, -5.55f), new Vector3(3.5f, .04f, 4.9f), material["青蓝水面"], false);
        var waterMaterial = water.GetComponent<Renderer>().sharedMaterial;
        waterMaterial.SetFloat("_Surface", 1);
        waterMaterial.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
        waterMaterial.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
        waterMaterial.SetFloat("_ZWrite", 0);
        waterMaterial.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
        waterMaterial.renderQueue = (int)RenderQueue.Transparent;
        var colorWithAlpha = waterMaterial.color;
        colorWithAlpha.a = .49f;
        waterMaterial.color = colorWithAlpha;

        var ramp = Box("20 度斜坡", new Vector3(-9.15f, .96f, -3.2f),
            new Vector3(3.5f, .26f, 5.4f), material["灰褐斜坡"]);
        ramp.transform.rotation = Quaternion.Euler(-20f, 0, 0);
        slopeCollider = ramp.GetComponent<Collider>();
        slopeAnchor = new GameObject("斜坡投放点").transform;
        slopeAnchor.position = new Vector3(-9.18f, 2.05f, -2.1f);
        waterAnchor = new GameObject("浅水投放点").transform;
        waterAnchor.position = new Vector3(10.25f, .75f, -5.7f);
        stepsPosition = new Vector3(3.2f, 0, -3.4f);

        var sun = new GameObject("中性日光").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.color = new Color(1f, .98f, .95f);
        sun.intensity = 1.65f;
        sun.shadows = LightShadows.Soft;
        sun.transform.rotation = Quaternion.Euler(48f, -34f, 0);
        RenderSettings.ambientMode = AmbientMode.Trilight;
        RenderSettings.ambientSkyColor = new Color(.74f, .79f, .79f);
        RenderSettings.ambientEquatorColor = new Color(.56f, .62f, .61f);
        RenderSettings.ambientGroundColor = new Color(.43f, .45f, .40f);
    }

    static GameObject Box(string name, Vector3 position, Vector3 scale, Material material, bool solid = true)
    {
        var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
        box.name = name;
        box.transform.position = position;
        box.transform.localScale = scale;
        box.GetComponent<Renderer>().sharedMaterial = material;
        if (!solid)
            UnityEngine.Object.DestroyImmediate(box.GetComponent<BoxCollider>());
        return box;
    }

    static MeshCollider[] AddStairColliders(Transform model)
    {
        return model.GetComponentsInChildren<MeshFilter>().Where(filter => filter.sharedMesh)
            .Select(filter => {
                var collider = filter.gameObject.AddComponent<MeshCollider>();
                collider.sharedMesh = filter.sharedMesh;
                return collider;
            }).ToArray();
    }

    static CharacterController CreateProbe(Vector3 start)
    {
        var probe = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        probe.name = "石阶行走探针";
        UnityEngine.Object.DestroyImmediate(probe.GetComponent<CapsuleCollider>());
        probe.transform.position = start;
        var skin = probe.GetComponent<Renderer>();
        skin.sharedMaterial = AssetDatabase.LoadAssetAtPath<Material>(Generated + "/踏面探针.mat");
        skin.enabled = false;

        var visual = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        visual.name = "探针显示";
        UnityEngine.Object.DestroyImmediate(visual.GetComponent<CapsuleCollider>());
        visual.transform.SetParent(probe.transform, false);
        visual.transform.localPosition = Vector3.up * .55f;
        visual.transform.localScale = new Vector3(.34f, .55f, .34f);
        visual.GetComponent<Renderer>().sharedMaterial = skin.sharedMaterial;
        var controller = probe.AddComponent<CharacterController>();
        controller.height = 1.1f;
        controller.center = Vector3.up * .55f;
        controller.radius = .17f;
        controller.stepOffset = .24f;
        controller.skinWidth = .025f;
        controller.minMoveDistance = 0;
        return controller;
    }

    static StairResult ProbeStairs(CharacterController controller, Bounds bounds, float floor, MeshCollider[] colliders)
    {
        var result = new StairResult { status = "MISSING", colliderSource = "", meshColliders = colliders.Length };
        if (colliders.Length == 0)
            return result;

        result.colliderSource = "StoneSteps MeshCollider";
        var start = controller.transform.position;
        var endZ = bounds.max.z - .45f;
        var lastHeight = floor;
        var sawStep = false;
        const float sampleSpacing = .06f;
        const float treadTolerance = .01f;
        var treads = new List<TreadResult>();
        TreadResult activeTread = null;
        Physics.SyncTransforms();
        for (var z = bounds.min.z + .04f; z < endZ; z += sampleSpacing)
        {
            var origin = new Vector3(start.x, bounds.max.y + .75f, z);
            var hit = Physics.RaycastAll(origin, Vector3.down, bounds.size.y + 2f)
                .Where(entry => colliders.Contains(entry.collider)).OrderBy(entry => entry.distance).FirstOrDefault();
            if (!hit.collider)
            {
                activeTread = null;
                continue;
            }
            var y = hit.point.y;
            if (hit.normal.y < .99f || y - floor < .05f)
                activeTread = null;
            else if (activeTread == null || Mathf.Abs(activeTread.rise - (y - floor)) > treadTolerance)
            {
                activeTread = new TreadResult { rise = y - floor, start = z, end = z };
                treads.Add(activeTread);
            }
            else
                activeTread.end = z;
            if (!sawStep)
                result.firstSurface = y;
            result.largestHeightIncrease = Mathf.Max(result.largestHeightIncrease, y - lastHeight);
            lastHeight = y;
            sawStep = true;
            result.samples++;
        }
        result.lastSurface = lastHeight;
        result.treads = treads.Where(tread => tread.end - tread.start + sampleSpacing >= .28f).ToArray();
        var previousRise = 0f;
        var previousEnd = bounds.min.z;
        var validTreads = result.treads.Length == 4;
        foreach (var tread in result.treads)
        {
            var rise = tread.rise - previousRise;
            validTreads &= rise is >= .10f and <= .24f && tread.start - previousEnd <= sampleSpacing * 2.25f;
            previousRise = tread.rise;
            previousEnd = tread.end;
        }

        for (var attempt = 0; attempt < 520 && controller.transform.position.z < endZ; attempt++)
        {
            controller.Move(Vector3.forward * .028f);
            controller.Move(Vector3.down * .032f);
            result.highestCapsuleBase = Mathf.Max(result.highestCapsuleBase, controller.transform.position.y);
        }
        result.finalCapsuleBase = controller.transform.position;
        result.distance = result.finalCapsuleBase.z - start.z;
        result.status = sawStep && validTreads && result.lastSurface > .25f && result.largestHeightIncrease <= .24f &&
            controller.transform.position.z >= endZ - .04f &&
            Mathf.Abs(controller.transform.position.y - result.lastSurface) <= .07f ? "PASS" : "FAIL";
        controller.enabled = false;
        controller.transform.position = start;
        controller.enabled = true;
        return result;
    }

    static Camera MakeCamera(string name, Vector3 position, Vector3 target)
    {
        var camera = new GameObject(name).AddComponent<Camera>();
        camera.transform.position = position;
        camera.transform.LookAt(target);
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.24f, .31f, .36f);
        camera.fieldOfView = 44f;
        camera.aspect = 16f / 9f;
        camera.nearClipPlane = .02f;
        camera.farClipPlane = 90f;
        return camera;
    }

    static void Frame(Camera camera, Bounds bounds, Vector3 direction)
    {
        var distance = Mathf.Max(bounds.extents.magnitude, .3f) /
            Mathf.Sin(camera.fieldOfView * Mathf.Deg2Rad * .5f) * 1.14f;
        camera.transform.position = bounds.center + direction.normalized * distance;
        camera.transform.LookAt(bounds.center);
    }

    static string Capture(Camera camera, string name, string output)
    {
        const int width = 1280;
        const int height = 720;
        Debug.Log($"正在采集 {name}。");
        var target = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32);
        var picture = new Texture2D(width, height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        var asyncCompilation = ShaderUtil.allowAsyncCompilation;
        try
        {
            ShaderUtil.allowAsyncCompilation = false;
            var request = new RenderPipeline.StandardRequest { destination = target };
            if (!RenderPipeline.SupportsRenderRequest(camera, request))
                throw new InvalidOperationException($"渲染管线无法采集机位 {name}。");
            if (name == "01-全场")
                RenderPipeline.SubmitRenderRequest(camera, request);
            RenderPipeline.SubmitRenderRequest(camera, request);
            RenderTexture.active = target;
            picture.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            picture.Apply();
            var pixels = picture.GetPixels32();
            var colors = new HashSet<int>();
            for (var i = 0; i < pixels.Length; i += 97)
                colors.Add(((pixels[i].r >> 3) << 10) | ((pixels[i].g >> 3) << 5) | (pixels[i].b >> 3));
            if (colors.Count < 8)
                throw new InvalidOperationException($"机位 {name} 只有 {colors.Count} 种采样颜色，请检查渲染和构图。");
            var path = name + ".png";
            File.WriteAllBytes(Path.Combine(output, path), picture.EncodeToPNG());
            return path;
        }
        finally
        {
            ShaderUtil.allowAsyncCompilation = asyncCompilation;
            RenderTexture.active = previous;
            UnityEngine.Object.DestroyImmediate(picture);
            target.Release();
            UnityEngine.Object.DestroyImmediate(target);
        }
    }
}

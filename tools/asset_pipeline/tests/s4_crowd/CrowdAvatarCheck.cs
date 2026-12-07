using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class CrowdAvatarCheck
{
    [Serializable]
    public sealed class Row
    {
        public string asset;
        public string sourceSha256;
        public int mappedBones;
        public bool allRequired;
        public bool isHuman;
        public bool isValid;
        public bool toesMapped;
        public int skinnedMeshes;
        public float upperArmRotation;
        public float maxMeshMotion;
        public float toeRotation;
        public float maxToeMeshMotion;
        public float rightToeRotation;
        public float maxRightToeMeshMotion;
        public int triangles;
        public bool passed;
        public string error;
        public CrowdMotionCheck.ActorResult motion;
    }

    [Serializable]
    public sealed class Result
    {
        public string unity;
        public string lod;
        public bool passed;
        public bool motionRequested;
        public bool motionPassed;
        public List<Row> rows = new();
    }

    static string Normalized(string name) =>
        new string(name.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();

    public static void Run()
    {
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var args = Environment.GetCommandLineArgs();
        var libraryIndex = Array.IndexOf(args, "-s4CrowdLibrary");
        var library = libraryIndex >= 0;
        var lod = library && libraryIndex + 1 < args.Length ? args[libraryIndex + 1] : "";
        var playerIndex = Array.IndexOf(args, "-s4CrowdPlayer");
        var buildingPlayer = playerIndex >= 0 && playerIndex + 1 < args.Length;
        var motionRequested = args.Contains("-s4CrowdMotion") || buildingPlayer;
        if (library && (motionRequested || lod != "LOD0" && lod != "LOD1" && lod != "LOD2"))
            throw new ArgumentException("群演全库快验需要指定 LOD0、LOD1 或 LOD2。");
        var scene = buildingPlayer ? EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single) : default;
        var clips = motionRequested ? LoadClips() : null;
        var people = new List<CrowdPlayerCheck.Person>();
        var result = new Result { unity = Application.unityVersion, lod = lod, motionRequested = motionRequested };
        foreach (var path in Directory.GetFiles("Assets/Pilot", "*.glb").OrderBy(p => p, StringComparer.Ordinal))
        {
            using var source = File.OpenRead(path);
            using var hash = SHA256.Create();
            var row = new Row {
                asset = Path.GetFileNameWithoutExtension(path),
                sourceSha256 = string.Concat(hash.ComputeHash(source).Select(value => value.ToString("x2")))
            };
            try
            {
                Check(path, row, library, buildingPlayer, clips, people);
                row.passed = row.allRequired && row.isHuman && row.isValid && row.toesMapped &&
                    row.skinnedMeshes == 4 && row.upperArmRotation > 1 && row.maxMeshMotion > .01f &&
                    row.toeRotation > 1 && row.maxToeMeshMotion > .002f &&
                    (!library || row.rightToeRotation > 1 && row.maxRightToeMeshMotion > .002f);
                if (!row.passed)
                    row.error = "Humanoid、四个蒙皮部件或肩部、足趾位移未过门槛。";
            }
            catch (Exception error) when (library)
            {
                row.error = error.Message;
            }
            result.rows.Add(row);
        }
        result.passed = result.rows.Count == (library ? 120 : 5) && result.rows.All(row => row.passed);
        result.motionPassed = motionRequested && result.rows.All(row => row.motion != null && row.motion.passed);
        if (buildingPlayer)
        {
            if (!result.passed || people.Count != 5)
                throw new InvalidOperationException("玩家包的人形 Avatar 快验有失败项。");
            BuildPlayer(scene, args[playerIndex + 1], people, clips);
            return;
        }
        var report = Array.IndexOf(args, "-s4CrowdReport");
        if (report < 0 || report + 1 >= args.Length)
            throw new InvalidOperationException("缺少 -s4CrowdReport");
        File.WriteAllText(args[report + 1], JsonUtility.ToJson(result, true));
        if (!result.passed)
            throw new InvalidOperationException("人形 Avatar 快验有失败项。");
    }

    static void Check(string path, Row row, bool library, bool buildingPlayer,
        Dictionary<string, AnimationClip> clips, List<CrowdPlayerCheck.Person> people)
    {
        GameObject model = null;
        Avatar avatar = null;
        try
        {
            if (buildingPlayer)
                AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!prefab)
                throw new InvalidOperationException("glTF 导入失败 " + path);
            model = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
            var hip = model.GetComponentsInChildren<Transform>()
                .FirstOrDefault(bone => Normalized(bone.name) == "hips");
            if (!hip || !hip.parent)
                throw new InvalidOperationException("群演缺 Hips 或骨架根 " + path);
            var root = hip.parent;
            var byName = root.GetComponentsInChildren<Transform>()
                .ToDictionary(bone => Normalized(bone.name));
            var human = new List<HumanBone>();
            bool required = true;
            for (var index = 0; index < HumanTrait.BoneCount; index++)
            {
                var label = HumanTrait.BoneName[index];
                if (byName.TryGetValue(Normalized(label), out var bone))
                    human.Add(new HumanBone { humanName = label, boneName = bone.name,
                        limit = new HumanLimit { useDefaultValues = true } });
                else if (HumanTrait.RequiredBone(index))
                    required = false;
            }

            row.mappedBones = human.Count;
            row.allRequired = required;
            var skeleton = root.GetComponentsInChildren<Transform>().Select(bone => new SkeletonBone {
                name = bone.name, position = bone.localPosition, rotation = bone.localRotation,
                scale = bone.localScale
            }).ToArray();
            avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, new HumanDescription {
                human = human.ToArray(), skeleton = skeleton, armStretch = .05f, legStretch = .05f,
                upperArmTwist = .35f, lowerArmTwist = .35f, upperLegTwist = .5f, lowerLegTwist = .5f
            });
            row.isHuman = avatar && avatar.isHuman;
            row.isValid = avatar && avatar.isValid;

            if (row.isHuman && row.isValid)
            {
                var animator = root.gameObject.AddComponent<Animator>();
                animator.avatar = avatar;
                row.toesMapped = animator.GetBoneTransform(HumanBodyBones.LeftToes) &&
                    animator.GetBoneTransform(HumanBodyBones.RightToes);
                var meshes = model.GetComponentsInChildren<SkinnedMeshRenderer>();
                row.triangles = meshes.Sum(renderer => Enumerable.Range(0, renderer.sharedMesh.subMeshCount)
                    .Sum(submesh => (int)renderer.sharedMesh.GetIndexCount(submesh) / 3));
                if (buildingPlayer && meshes.SelectMany(mesh => mesh.sharedMaterials)
                    .Any(material => material && material.shader.name == "glTF/PbrMetallicRoughness"))
                    throw new InvalidOperationException($"{path} 缓存了内置管线材质，无法用于 URP 独立验收。");
                var bind = CrowdMotionCheck.BindPose(animator);
                row.skinnedMeshes = meshes.Length;
                (row.upperArmRotation, row.maxMeshMotion) = MeasureSkin(
                    animator, root, meshes, HumanBodyBones.LeftUpperArm, 1, .72f, library);
                var baseMesh = meshes.Single(mesh => mesh.name == "S4_Base");
                if (library)
                    bind();
                (row.toeRotation, row.maxToeMeshMotion) = MeasureSkin(
                    animator, root, new[] { baseMesh }, HumanBodyBones.LeftToes, -1, .65f, library);
                bind();
                if (library)
                {
                    (row.rightToeRotation, row.maxRightToeMeshMotion) = MeasureSkin(
                        animator, root, new[] { baseMesh }, HumanBodyBones.RightToes, -1, .65f, true);
                }
                if (buildingPlayer)
                {
                    var avatarPath = $"Assets/Pilot/{row.asset}.asset";
                    AssetDatabase.DeleteAsset(avatarPath);
                    AssetDatabase.CreateAsset(avatar, avatarPath);
                    people.Add(new CrowdPlayerCheck.Person {
                        asset = row.asset, sourceSha256 = row.sourceSha256, actor = model.transform,
                        body = animator, baseMesh = baseMesh, robe = meshes.Single(mesh => mesh.name == "S4_SectRobe")
                    });
                    model.SetActive(false);
                }
                else if (clips != null)
                    row.motion = CrowdMotionCheck.Measure(model.transform, animator, baseMesh,
                        meshes.Single(mesh => mesh.name == "S4_SectRobe"), clips, bind);
            }
        }
        finally
        {
            if (avatar && !AssetDatabase.Contains(avatar))
                UnityEngine.Object.DestroyImmediate(avatar);
            if (model && (!buildingPlayer || model.activeSelf))
                UnityEngine.Object.DestroyImmediate(model);
        }
    }

    static Dictionary<string, AnimationClip> LoadClips()
    {
        var result = new Dictionary<string, AnimationClip>();
        foreach (var name in CrowdMotionCheck.ClipNames)
        {
            var path = $"Assets/Motions/{name}.fbx";
            if (AssetImporter.GetAtPath(path) is not ModelImporter importer)
                throw new InvalidOperationException($"缺 S0 原动作 {path}");
            if (importer.animationType != ModelImporterAnimationType.Human || importer.optimizeGameObjects)
            {
                importer.animationType = ModelImporterAnimationType.Human;
                importer.optimizeGameObjects = false;
                importer.SaveAndReimport();
            }
            var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                .Where(clip => !clip.name.StartsWith("__preview__", StringComparison.Ordinal) &&
                    clip.humanMotion && clip.length > .08f).ToArray();
            if (clips.Length != 1)
                throw new InvalidOperationException($"需要恰好一条有效 Humanoid 动作：{path}，实得 {clips.Length}");
            result.Add(name, clips[0]);
        }
        return result;
    }

    static void BuildPlayer(UnityEngine.SceneManagement.Scene scene, string output,
        List<CrowdPlayerCheck.Person> people, Dictionary<string, AnimationClip> clips)
    {
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var observer = new GameObject("Crowd test").AddComponent<CrowdPlayerCheck>();
        observer.people = people.ToArray();
        observer.clips = CrowdMotionCheck.ClipNames.Select(name => clips[name]).ToArray();
        observer.preview = new GameObject("Preview camera").AddComponent<Camera>();
        observer.preview.clearFlags = CameraClearFlags.SolidColor;
        observer.preview.backgroundColor = new Color(.35f, .42f, .48f);
        const string groundPath = "Assets/Pilot/CrowdGround.mat";
        AssetDatabase.DeleteAsset(groundPath);
        observer.groundMaterial = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        observer.groundMaterial.SetColor("_BaseColor", new Color(.24f, .28f, .30f));
        AssetDatabase.CreateAsset(observer.groundMaterial, groundPath);
        var sun = new GameObject("Directional light").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.intensity = 1.35f;
        sun.transform.rotation = Quaternion.Euler(45, -25, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.52f, .54f, .57f);

        const string scenePath = "Assets/Pilot/CrowdMotion.unity";
        if (!EditorSceneManager.SaveScene(scene, scenePath))
            throw new InvalidOperationException("群演实机试验场无法保存。");
        PlayerSettings.productName = "S4Crowd";
        PlayerSettings.runInBackground = true;
        if (BuildPipeline.BuildPlayer(new BuildPlayerOptions {
                scenes = new[] { scenePath }, target = BuildTarget.StandaloneOSX, locationPathName = output,
                options = BuildOptions.Development
            }).summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("群演独立 Player 构建失败。");
    }

    static (float rotation, float movement) MeasureSkin(
        Animator animator, Transform root, SkinnedMeshRenderer[] meshes,
        HumanBodyBones bone, int axis, float muscle, bool weightedOnly)
    {
        var tracked = animator.GetBoneTransform(bone);
        if (!tracked)
            throw new InvalidOperationException("找不到人形骨骼 " + bone);
        var boneIndex = Array.FindIndex(HumanTrait.BoneName, label => Normalized(label) == Normalized(bone.ToString()));
        var axes = Enumerable.Range(0, 3).Select(degree => HumanTrait.MuscleFromBone(boneIndex, degree)).ToArray();
        if (!weightedOnly)
            Debug.Log($"群演快验 {bone}: muscle slots [{string.Join(", ", axes)}]");
        var muscleIndex = axis >= 0 ? axes[axis] : axes.Where(index => index >= 0).DefaultIfEmpty(-1).First();
        if (muscleIndex < 0)
            throw new InvalidOperationException("人形骨骼没有对应肌肉 " + bone);
        using var handler = new HumanPoseHandler(animator.avatar, root);
        var pose = new HumanPose();
        handler.GetHumanPose(ref pose);
        // 先按同一人形姿势回写初始状态，避免把姿势转码引起的位移算到鞋尖。
        if (weightedOnly)
            handler.SetHumanPose(ref pose);
        var previousRotation = tracked.localRotation;
        var reference = meshes.Select(Vertices).ToArray();
        var old = pose.muscles[muscleIndex];
        pose.muscles[muscleIndex] = muscle;
        handler.SetHumanPose(ref pose);
        var rotation = Quaternion.Angle(previousRotation, tracked.localRotation);
        var movement = 0f;
        foreach (var (mesh, index) in meshes.Select((mesh, index) => (mesh, index)))
        {
            var slot = weightedOnly ? Array.IndexOf(mesh.bones, tracked) : -1;
            if (weightedOnly && slot < 0)
                continue;
            var weights = weightedOnly ? mesh.sharedMesh.boneWeights : null;
            var moved = Vertices(mesh);
            for (var vertex = 0; vertex < moved.Length; vertex++)
            {
                if (weightedOnly && !UsesBone(weights[vertex], slot))
                    continue;
                movement = Mathf.Max(movement, Vector3.Distance(moved[vertex], reference[index][vertex]));
            }
        }
        pose.muscles[muscleIndex] = old;
        handler.SetHumanPose(ref pose);
        return (rotation, movement);
    }

    static bool UsesBone(BoneWeight weights, int slot) =>
        weights.boneIndex0 == slot && weights.weight0 > 0 ||
        weights.boneIndex1 == slot && weights.weight1 > 0 ||
        weights.boneIndex2 == slot && weights.weight2 > 0 ||
        weights.boneIndex3 == slot && weights.weight3 > 0;

    static Vector3[] Vertices(SkinnedMeshRenderer renderer)
    {
        var mesh = new Mesh();
        renderer.BakeMesh(mesh);
        var vertices = mesh.vertices;
        UnityEngine.Object.DestroyImmediate(mesh);
        return vertices;
    }
}

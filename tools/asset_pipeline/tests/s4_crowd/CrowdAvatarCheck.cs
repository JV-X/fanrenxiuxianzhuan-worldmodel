using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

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
        public CrowdMotionCheck.ActorResult motion;
    }

    [Serializable]
    public sealed class Result
    {
        public string unity;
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
        var motionRequested = Environment.GetCommandLineArgs().Contains("-s4CrowdMotion");
        var clips = motionRequested ? CrowdMotionCheck.LoadClips() : null;
        var result = new Result { unity = Application.unityVersion, motionRequested = motionRequested };
        foreach (var path in Directory.GetFiles("Assets/Pilot", "*.glb").OrderBy(p => p))
        {
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!prefab)
                throw new InvalidOperationException("glTF 导入失败 " + path);
            var model = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
            using var hash = SHA256.Create();
            var row = new Row {
                asset = Path.GetFileNameWithoutExtension(path),
                sourceSha256 = string.Concat(hash.ComputeHash(File.ReadAllBytes(path)).Select(b => b.ToString("x2")))
            };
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
            var avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, new HumanDescription {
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
                var bind = CrowdMotionCheck.BindPose(animator);
                row.skinnedMeshes = meshes.Length;
                (row.upperArmRotation, row.maxMeshMotion) = MeasureSkin(
                    animator, root, meshes, HumanBodyBones.LeftUpperArm, 1, .72f);
                var baseMesh = meshes.Single(mesh => mesh.name == "S4_Base");
                (row.toeRotation, row.maxToeMeshMotion) = MeasureSkin(
                    animator, root, new[] { baseMesh }, HumanBodyBones.LeftToes, -1, .65f);
                bind();
                if (motionRequested)
                    row.motion = CrowdMotionCheck.Measure(model.transform, animator, baseMesh,
                        meshes.Single(mesh => mesh.name == "S4_SectRobe"), clips, bind);
            }
            result.rows.Add(row);
            if (avatar)
                UnityEngine.Object.DestroyImmediate(avatar);
            UnityEngine.Object.DestroyImmediate(model);
        }
        result.passed = result.rows.Count == 5 && result.rows.All(row =>
            row.allRequired && row.isHuman && row.isValid && row.toesMapped &&
            row.skinnedMeshes == 4 && row.upperArmRotation > 1 && row.maxMeshMotion > .01f &&
            row.toeRotation > 1 && row.maxToeMeshMotion > .002f);
        result.motionPassed = motionRequested && result.rows.All(row => row.motion != null && row.motion.passed);
        var args = Environment.GetCommandLineArgs();
        var report = Array.IndexOf(args, "-s4CrowdReport");
        if (report < 0 || report + 1 >= args.Length)
            throw new InvalidOperationException("缺少 -s4CrowdReport");
        File.WriteAllText(args[report + 1], JsonUtility.ToJson(result, true));
        if (!result.passed)
            throw new InvalidOperationException("人形 Avatar 快验有失败项。");
    }

    static (float rotation, float movement) MeasureSkin(
        Animator animator, Transform root, SkinnedMeshRenderer[] meshes,
        HumanBodyBones bone, int axis, float muscle)
    {
        var tracked = animator.GetBoneTransform(bone);
        var previousRotation = tracked.localRotation;
        var reference = meshes.Select(Vertices).ToArray();
        var boneIndex = Array.FindIndex(HumanTrait.BoneName, label => Normalized(label) == Normalized(bone.ToString()));
        var axes = Enumerable.Range(0, 3).Select(degree => HumanTrait.MuscleFromBone(boneIndex, degree)).ToArray();
        Debug.Log($"群演快验 {bone}: muscle slots [{string.Join(", ", axes)}]");
        var muscleIndex = axis >= 0 ? axes[axis] : axes.Where(index => index >= 0).DefaultIfEmpty(-1).First();
        if (muscleIndex < 0)
            throw new InvalidOperationException("人形骨骼没有对应肌肉 " + bone);
        using var handler = new HumanPoseHandler(animator.avatar, root);
        var pose = new HumanPose();
        handler.GetHumanPose(ref pose);
        var old = pose.muscles[muscleIndex];
        pose.muscles[muscleIndex] = muscle;
        handler.SetHumanPose(ref pose);
        var rotation = Quaternion.Angle(previousRotation, tracked.localRotation);
        var movement = 0f;
        foreach (var (mesh, index) in meshes.Select((mesh, index) => (mesh, index)))
        {
            var moved = Vertices(mesh);
            for (var vertex = 0; vertex < moved.Length; vertex++)
                movement = Mathf.Max(movement, Vector3.Distance(moved[vertex], reference[index][vertex]));
        }
        pose.muscles[muscleIndex] = old;
        handler.SetHumanPose(ref pose);
        return (rotation, movement);
    }

    static Vector3[] Vertices(SkinnedMeshRenderer renderer)
    {
        var mesh = new Mesh();
        renderer.BakeMesh(mesh);
        var vertices = mesh.vertices;
        UnityEngine.Object.DestroyImmediate(mesh);
        return vertices;
    }
}

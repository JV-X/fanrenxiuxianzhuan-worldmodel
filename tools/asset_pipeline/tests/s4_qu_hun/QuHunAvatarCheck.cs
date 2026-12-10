using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public static class QuHunAvatarCheck
{
    const string ModelPath = "Assets/Character/QuHun.glb";
    const float EdgeTolerance = .01f;

    [Serializable]
    sealed class Report
    {
        public string unity;
        public string sourceSha256;
        public bool valid;
        public bool humanoid;
        public int mappedBones;
        public int skinnedMeshes;
        public bool mappedPbr;
        public float tPoseMaxArmErrorDeg;
        public float restoredPoseMaximumDeg;
        public float restoredPoseMaximumM;
        public string[] independentAccessories;
        public List<Motion> motions = new();
    }

    [Serializable]
    sealed class Motion
    {
        public string action;
        public int frames;
        public int failedFrames;
        public List<Part> parts = new();
    }

    [Serializable]
    sealed class Part
    {
        public string name;
        public int edges;
        public int failedFrames;
        public int maxStretchedEdges;
        public int maxCompressedEdges;
        public float maxMotionM;
    }

    static string Normalize(string name) =>
        new(name.Where(char.IsLetterOrDigit).Select(char.ToLowerInvariant).ToArray());

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var option = Array.IndexOf(args, "-s4QuHunReport");
        if (option < 0 || option + 1 >= args.Length)
            throw new InvalidOperationException("缺少 -s4QuHunReport");
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var source = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath);
        if (!source)
            throw new InvalidOperationException("曲魂 GLB 未载入");
        var model = (GameObject)PrefabUtility.InstantiatePrefab(source);
        using var hash = SHA256.Create();
        var report = new Report { unity = Application.unityVersion,
            sourceSha256 = string.Concat(hash.ComputeHash(File.ReadAllBytes(ModelPath)).Select(value => value.ToString("x2"))) };
        Avatar avatar = null;
        try
        {
            var root = model.GetComponentsInChildren<Transform>().Single(node => node.name == "Hips").parent;
            var bones = root.GetComponentsInChildren<Transform>();
            var indexed = bones.ToDictionary(node => Normalize(node.name));
            var human = new Dictionary<string, Transform>(StringComparer.Ordinal);
            var bindings = new List<HumanBone>();
            for (int index = 0; index < HumanTrait.BoneCount; index++)
            {
                var label = HumanTrait.BoneName[index];
                if (indexed.TryGetValue(Normalize(label), out var bone))
                {
                    human.Add(Normalize(label), bone);
                    bindings.Add(new HumanBone { humanName = label, boneName = bone.name,
                        limit = new HumanLimit { useDefaultValues = true } });
                }
                else if (HumanTrait.RequiredBone(index))
                    throw new InvalidOperationException("曲魂缺少必需骨 " + label);
            }
            var rest = bones.Select(node => (node.localPosition, node.localRotation, node.localScale)).ToArray();
            try
            {
                S0HumanoidPose.AlignArms(root, bindings.ToDictionary(binding => binding.humanName,
                    binding => human[Normalize(binding.humanName)]));
                report.tPoseMaxArmErrorDeg = MeasureArmAlignment(root, human);
                avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, new HumanDescription {
                    human = bindings.ToArray(), skeleton = bones.Select(node => new SkeletonBone {
                        name = node.name, position = node.localPosition, rotation = node.localRotation, scale = node.localScale
                    }).ToArray(), armStretch = .05f, legStretch = .05f, upperArmTwist = .35f, lowerArmTwist = .35f,
                    upperLegTwist = .5f, lowerLegTwist = .5f, hasTranslationDoF = false
                });
            }
            finally
            {
                Restore();
            }

            report.restoredPoseMaximumDeg = Enumerable.Range(0, bones.Length)
                .Max(index => Quaternion.Angle(rest[index].localRotation, bones[index].localRotation));
            report.restoredPoseMaximumM = Enumerable.Range(0, bones.Length)
                .Max(index => Vector3.Distance(rest[index].localPosition, bones[index].localPosition));
            report.valid = avatar && avatar.isValid;
            report.humanoid = avatar && avatar.isHuman;
            report.mappedBones = bindings.Count;
            var skins = model.GetComponentsInChildren<SkinnedMeshRenderer>();
            report.skinnedMeshes = skins.Length;
            var eyes = skins.SingleOrDefault(skin => skin.name == "QuHun_Eyes");
            var expectedSkins = eyes ? 14 : 13;
            if (report.skinnedMeshes != expectedSkins ||
                (eyes && eyes.sharedMesh.boneWeights.Any(weight =>
                    weight.weight0 < .999f || eyes.bones[weight.boneIndex0] != human["head"])))
                throw new InvalidOperationException("曲魂蒙皮分件或眼球挂点无效");
            report.mappedPbr = skins.All(skin => skin.sharedMaterial.GetTexturePropertyNames()
                                         .Count(property => skin.sharedMaterial.GetTexture(property)) >= 3);
            report.independentAccessories = skins.Where(skin => skin.name is "QuHun_Hat" or "QuHun_HatCurtain_Left"
                or "QuHun_HatCurtain_Right" or "QuHun_InnerSkirt" or "QuHun_OuterApron").Select(skin => skin.name).ToArray();
            if (report.valid && report.humanoid)
            {
                var animator = root.gameObject.AddComponent<Animator>();
                animator.avatar = avatar;
                animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
                var geometry = skins.Select(skin => new Geometry(skin)).ToArray();
                foreach (var action in new[] { "walk", "run", "jump", "sword-swing" })
                {
                    Restore();
                    report.motions.Add(Sample(animator, geometry, action));
                }

                Restore();
                var sleeve = new Motion { action = "sleeve-open", frames = 1 };
                var left = human["leftupperarm"];
                var right = human["rightupperarm"];
                RotateOut(left, root, human["leftlowerarm"]);
                RotateOut(right, root, human["rightlowerarm"]);
                sleeve.parts.AddRange(geometry.Select(part => part.Begin()));
                MeasureFrame(geometry, sleeve);
                report.motions.Add(sleeve);
            }

            void Restore()
            {
                for (int index = 0; index < bones.Length; index++)
                {
                    bones[index].SetLocalPositionAndRotation(rest[index].localPosition, rest[index].localRotation);
                    bones[index].localScale = rest[index].localScale;
                }
            }
        }
        finally
        {
            if (avatar)
                UnityEngine.Object.DestroyImmediate(avatar);
            UnityEngine.Object.DestroyImmediate(model);
        }

        File.WriteAllText(args[option + 1], JsonUtility.ToJson(report, true));
        if (!report.valid || !report.humanoid || report.tPoseMaxArmErrorDeg > .1f ||
            report.restoredPoseMaximumM > .00001f || report.restoredPoseMaximumDeg > .1f ||
            report.independentAccessories.Length != 5 || report.motions.Count != 5)
            throw new InvalidOperationException("曲魂 Unity 导入或人形构建失败");
    }

    static void RotateOut(Transform arm, Transform root, Transform forearm)
    {
        var current = (forearm.position - arm.position).normalized;
        var sign = Mathf.Sign(Vector3.Dot(current, root.right));
        var destination = Vector3.Slerp(current, sign*root.right, .74f);
        arm.rotation = Quaternion.FromToRotation(current, destination) * arm.rotation;
    }

    static float MeasureArmAlignment(Transform root, Dictionary<string, Transform> human)
    {
        var maximum = 0f;
        foreach (var side in new[] { "left", "right" })
        {
            var upper = human[side + "upperarm"];
            var lower = human[side + "lowerarm"];
            var hand = human[side + "hand"];
            var direction = Mathf.Sign(Vector3.Dot(lower.position - upper.position, root.right))*root.right;
            maximum = Mathf.Max(maximum, Vector3.Angle(lower.position-upper.position,direction),
                                Vector3.Angle(hand.position-lower.position,direction));
        }
        return maximum;
    }

    static Motion Sample(Animator animator, Geometry[] geometry, string action)
    {
        var path = $"Assets/Motions/{action}.fbx";
        var importer = (ModelImporter)AssetImporter.GetAtPath(path);
        if (importer.animationType != ModelImporterAnimationType.Human || importer.optimizeGameObjects)
        {
            importer.animationType = ModelImporterAnimationType.Human;
            importer.optimizeGameObjects = false;
            importer.SaveAndReimport();
        }
        var clip = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().Single(item =>
            !item.name.StartsWith("__preview__", StringComparison.Ordinal) && item.humanMotion && item.length > .08f);
        animator.Rebind();
        var graph = PlayableGraph.Create("曲魂动作重定向");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var playable = AnimationClipPlayable.Create(graph, clip);
        AnimationPlayableOutput.Create(graph, action, animator).SetSourcePlayable(playable);
        graph.Play();
        var motion = new Motion { action = action, frames = Mathf.CeilToInt(clip.length*30)+1 };
        motion.parts.AddRange(geometry.Select(part => part.Begin()));
        try
        {
            for (int index=0; index<motion.frames; index++)
            {
                playable.SetTime(clip.length*index/(motion.frames-1));
                graph.Evaluate(0);
                MeasureFrame(geometry, motion);
            }
            return motion;
        }
        finally
        {
            graph.Destroy();
        }
    }

    static void MeasureFrame(Geometry[] geometry, Motion motion)
    {
        var failed = false;
        for (var index=0; index<geometry.Length; index++)
            failed |= geometry[index].Measure(motion.parts[index]);
        motion.failedFrames += failed ? 1 : 0;
    }

    sealed class Geometry
    {
        readonly SkinnedMeshRenderer skin;
        readonly Vector3[] reference;
        readonly (int first, int second, float length)[] edges;

        public Geometry(SkinnedMeshRenderer skin)
        {
            this.skin = skin;
            reference = Bake();
            var mesh = skin.sharedMesh;
            var vertices = mesh.vertices;
            var triangles = mesh.triangles;
            var representatives = new int[vertices.Length];
            var positions = new Dictionary<Vector3Int, int>();
            for (int index=0; index<vertices.Length; index++)
            {
                var key = Vector3Int.RoundToInt(vertices[index]*1000000);
                if (!positions.TryGetValue(key, out var used))
                    positions.Add(key, used=index);
                representatives[index] = used;
            }
            var pairs = new HashSet<(int, int)>();
            for (int index=0; index<triangles.Length; index+=3)
            {
                Add(triangles[index],triangles[index+1]);
                Add(triangles[index+1],triangles[index+2]);
                Add(triangles[index+2],triangles[index]);
            }
            edges = pairs.Select(edge => (edge.Item1,edge.Item2,Vector3.Distance(reference[edge.Item1],reference[edge.Item2])))
                         .Where(edge => edge.Item3 > .000001f).ToArray();

            void Add(int first, int second)
            {
                var a = representatives[first];
                var b = representatives[second];
                pairs.Add((Mathf.Min(a,b),Mathf.Max(a,b)));
            }
        }

        public Part Begin() => new() { name = skin.name, edges = edges.Length };

        public bool Measure(Part part)
        {
            var moved = Bake();
            var stretch = 0;
            var compression = 0;
            foreach (var (first,second,length) in edges)
            {
                var ratio = Vector3.Distance(moved[first],moved[second])/length;
                stretch += ratio > 1.5f ? 1 : 0;
                compression += ratio < .5f ? 1 : 0;
            }
            for (int index=0; index<moved.Length; index++)
                part.maxMotionM = Mathf.Max(part.maxMotionM,Vector3.Distance(moved[index],reference[index]));
            part.maxStretchedEdges = Mathf.Max(part.maxStretchedEdges,stretch);
            part.maxCompressedEdges = Mathf.Max(part.maxCompressedEdges,compression);
            var failed = Mathf.Max(stretch,compression) > edges.Length*EdgeTolerance;
            part.failedFrames += failed ? 1 : 0;
            return failed;
        }

        Vector3[] Bake()
        {
            var scratch = new Mesh();
            try
            {
                skin.BakeMesh(scratch);
                return scratch.vertices;
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(scratch);
            }
        }
    }
}

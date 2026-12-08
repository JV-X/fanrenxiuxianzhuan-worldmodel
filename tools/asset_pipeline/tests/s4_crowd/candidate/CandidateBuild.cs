using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class CrowdCandidateBuild
{
    public static void Headless()
    {
        var inputs = Prepare();
        var report = CandidateAudit.Run(inputs, Argument("-s4CandidateReport"));
        if (!string.IsNullOrEmpty(report.error))
            throw new InvalidOperationException(report.error);
    }

    public static void Build()
    {
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline)
            throw new InvalidOperationException("候选工程缺少 PC 渲染管线。");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var observer = new GameObject("Crowd Candidate").AddComponent<CandidateAudit>();
        observer.inputs = Prepare();
        observer.preview = new GameObject("Candidate preview").AddComponent<Camera>();
        observer.preview.clearFlags = CameraClearFlags.SolidColor;
        observer.preview.backgroundColor = new Color(.35f, .42f, .48f);
        observer.preview.enabled = false;
        const string materialPath = "Assets/Pilot/TrialGround.mat";
        AssetDatabase.DeleteAsset(materialPath);
        observer.groundMaterial = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        observer.groundMaterial.SetColor("_BaseColor", new Color(.31f, .34f, .36f));
        AssetDatabase.CreateAsset(observer.groundMaterial, materialPath);
        var sun = new GameObject("Directional light").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.intensity = 1.35f;
        sun.transform.rotation = Quaternion.Euler(45, -25, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.52f, .54f, .57f);
        const string path = "Assets/Pilot/CrowdCandidate.unity";
        if (!EditorSceneManager.SaveScene(scene, path))
            throw new InvalidOperationException("候选独立场无法保存。");
        PlayerSettings.productName = "S4CrowdCandidate";
        PlayerSettings.runInBackground = true;
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
            scenes = new[] { path }, target = BuildTarget.StandaloneOSX,
            locationPathName = Argument("-s4CandidateBuild")
        });
        if (report.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"候选独立程序构建失败：{report.summary.result}");
    }

    static CandidateAudit.Manifest Prepare()
    {
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var manifest = JsonUtility.FromJson<CandidateAudit.Manifest>(File.ReadAllText(Argument("-s4CandidateInputs")));
        if (manifest.levels.Length != 3 || manifest.motions.Length != 3)
            throw new InvalidOperationException("候选验收需要三档模型和走、跑、跳各一套。");
        foreach (var input in manifest.levels)
        {
            string path = $"Assets/Pilot/{input.asset}.glb";
            Fingerprint(path, input.sourceSha256);
            if (GraphicsSettings.defaultRenderPipeline)
                AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!prefab)
                throw new InvalidOperationException($"候选导入失败：{path}");
            var model = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
            input.actor = model.transform;
            var skins = model.GetComponentsInChildren<SkinnedMeshRenderer>();
            input.skin = skins.Single(skin => skin.name == "S4_Base");
            input.robe = skins.SingleOrDefault(skin => skin.name == "S4_SectRobe");
            if (skins.Length != (input.robe ? 5 : 4) || skins.Sum(skin => Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                    .Sum(part => (int)skin.sharedMesh.GetIndexCount(part) / 3)) != input.triangles)
                throw new InvalidOperationException($"候选网格部件或三角面与交接不符：{input.asset}");
            input.body = BuildAvatar(model.transform, input.asset);
            model.SetActive(false);
        }
        foreach (var motion in manifest.motions)
        {
            string path = $"Assets/Motions/{motion.action}.fbx";
            Fingerprint(path, motion.sourceSha256);
            var importer = (ModelImporter)AssetImporter.GetAtPath(path);
            if (importer.animationType != ModelImporterAnimationType.Human || importer.optimizeGameObjects)
            {
                importer.animationType = ModelImporterAnimationType.Human;
                importer.optimizeGameObjects = false;
                importer.SaveAndReimport();
            }
            motion.clip = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().Single(clip =>
                !clip.name.StartsWith("__preview__", StringComparison.Ordinal) && clip.humanMotion && clip.length > .08f);
        }
        return manifest;
    }

    static Animator BuildAvatar(Transform model, string asset)
    {
        var root = model.GetComponentsInChildren<Transform>().Single(bone => Label(bone.name) == "hips").parent;
        var nodes = root.GetComponentsInChildren<Transform>();
        var byLabel = nodes.ToDictionary(bone => Label(bone.name));
        var mapped = HumanTrait.BoneName.Where(name => byLabel.ContainsKey(Label(name)))
            .ToDictionary(name => name, name => byLabel[Label(name)]);
        if (mapped.Count != 21)
            throw new InvalidOperationException($"候选缺少原人形骨映射：{asset}");
        var backup = nodes.Select(bone => (bone.localPosition, bone.localRotation, bone.localScale)).ToArray();
        Avatar avatar;
        try
        {
            S0HumanoidPose.AlignArms(root, mapped);
            avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, new HumanDescription {
                human = mapped.Select(pair => new HumanBone { humanName = pair.Key, boneName = pair.Value.name,
                    limit = new HumanLimit { useDefaultValues = true } }).ToArray(),
                skeleton = nodes.Select(bone => new SkeletonBone { name = bone.name, position = bone.localPosition,
                    rotation = bone.localRotation, scale = bone.localScale }).ToArray(),
                armStretch = .05f, legStretch = .05f, upperArmTwist = .35f, lowerArmTwist = .35f,
                upperLegTwist = .5f, lowerLegTwist = .5f
            });
        }
        finally
        {
            for (int i = 0; i < nodes.Length; i++)
            {
                nodes[i].SetLocalPositionAndRotation(backup[i].localPosition, backup[i].localRotation);
                nodes[i].localScale = backup[i].localScale;
            }
        }
        if (!avatar || !avatar.isHuman || !avatar.isValid)
            throw new InvalidOperationException($"无法为候选生成 Humanoid：{asset}");
        string path = $"Assets/Pilot/{asset}-Avatar.asset";
        AssetDatabase.DeleteAsset(path);
        AssetDatabase.CreateAsset(avatar, path);
        var animator = root.gameObject.AddComponent<Animator>();
        animator.avatar = avatar;
        animator.applyRootMotion = false;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        return animator;

        static string Label(string name) => new string(name.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
    }

    static void Fingerprint(string path, string expected)
    {
        using var sha = SHA256.Create();
        using var stream = File.OpenRead(path);
        if (string.Concat(sha.ComputeHash(stream).Select(value => value.ToString("x2"))) != expected)
            throw new InvalidOperationException($"原始文件指纹不符：{path}");
    }

    static string Argument(string name)
    {
        var args = Environment.GetCommandLineArgs();
        int index = Array.IndexOf(args, name);
        if (index < 0 || index + 1 >= args.Length)
            throw new ArgumentException($"缺少 {name}");
        return args[index + 1];
    }
}

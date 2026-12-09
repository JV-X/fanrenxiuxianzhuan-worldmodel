using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class TunicBuild
{
    public static void Headless() => TunicAudit.Run(Prepare(), Argument("-tunicReport"));

    public static void Build()
    {
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline) throw new InvalidOperationException("缺少项目 PC 渲染管线。");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var trial = new GameObject("短衣群演验收").AddComponent<TunicAudit>();
        trial.inputs = Prepare();
        trial.capture = trial.gameObject.AddComponent<TunicCapture>();
        var camera = new GameObject("NPC 跟随视角").AddComponent<Camera>();
        camera.enabled = false;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.35f, .42f, .48f);
        trial.capture.view = camera;
        const string groundPath = "Assets/Pilot/TunicGround.mat";
        AssetDatabase.DeleteAsset(groundPath);
        trial.capture.ground = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        trial.capture.ground.SetColor("_BaseColor", new Color(.32f, .35f, .36f));
        AssetDatabase.CreateAsset(trial.capture.ground, groundPath);
        var sun = new GameObject("主光").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.intensity = 1.35f;
        sun.transform.rotation = Quaternion.Euler(45, -25, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.52f, .54f, .57f);
        const string path = "Assets/Pilot/TunicAudit.unity";
        if (!EditorSceneManager.SaveScene(scene, path)) throw new InvalidOperationException("无法保存短衣验收场景。");
        PlayerSettings.productName = "S4CrowdShortTunic";
        PlayerSettings.runInBackground = true;
        var result = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
            scenes = new[] { path }, target = BuildTarget.StandaloneOSX, locationPathName = Argument("-tunicApp")
        });
        if (result.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"短衣独立包构建失败：{result.summary.result}");
    }

    static TunicAudit.Inputs Prepare()
    {
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var inputs = JsonUtility.FromJson<TunicAudit.Inputs>(File.ReadAllText(Argument("-tunicInputs")));
        var skinNames = inputs.skinNames is { Length: > 0 } ? inputs.skinNames :
            new[] { "S4_Base", "S4_Eyes", "S4_Hair" };
        if (!inputs.motions.Select(motion => motion.action).SequenceEqual(new[] { "idle", "walk", "run", "hit-reaction" }))
            throw new InvalidOperationException("缺少四项短衣动作。");
        foreach (var level in inputs.levels)
        {
            var path = $"Assets/Pilot/{level.asset}.glb";
            Verify(path, level.sourceSha256);
            if (GraphicsSettings.defaultRenderPipeline)
                AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceSynchronousImport | ImportAssetOptions.ForceUpdate);
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!prefab) throw new InvalidOperationException($"短衣 GLB 导入失败：{level.asset}");
            var actor = ((GameObject)PrefabUtility.InstantiatePrefab(prefab)).transform;
            var skins = actor.GetComponentsInChildren<SkinnedMeshRenderer>();
            if (!skins.Select(skin => skin.name).OrderBy(name => name, StringComparer.Ordinal)
                    .SequenceEqual(skinNames) ||
                skins.Sum(skin => Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                    .Sum(part => (int)skin.sharedMesh.GetIndexCount(part) / 3)) != level.triangles)
                throw new InvalidOperationException($"短衣部件或三角面不符合交接：{level.asset}");
            BuildAvatar(actor, level.asset);
            actor.gameObject.SetActive(false);
            level.actor = actor;
        }
        foreach (var motion in inputs.motions)
        {
            var path = $"Assets/Motions/{motion.action}.fbx";
            Verify(path, motion.sourceSha256);
            var importer = (ModelImporter)AssetImporter.GetAtPath(path);
            if (importer.animationType != ModelImporterAnimationType.Human || importer.optimizeGameObjects)
            {
                importer.animationType = ModelImporterAnimationType.Human;
                importer.optimizeGameObjects = false;
                importer.SaveAndReimport();
            }
            motion.clip = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                .Single(clip => clip.humanMotion && !clip.name.StartsWith("__preview__", StringComparison.Ordinal) && clip.length > .08f);
        }
        return inputs;
    }

    static void BuildAvatar(Transform actor, string asset)
    {
        var root = actor.GetComponentsInChildren<Transform>().Single(node => Label(node.name) == "hips").parent;
        var nodes = root.GetComponentsInChildren<Transform>();
        var byLabel = nodes.ToDictionary(node => Label(node.name));
        var mapped = HumanTrait.BoneName.Where(name => byLabel.ContainsKey(Label(name)))
            .ToDictionary(name => name, name => byLabel[Label(name)]);
        if (mapped.Count != 21 || !mapped.ContainsKey("LeftToes") || !mapped.ContainsKey("RightToes"))
            throw new InvalidOperationException($"短衣缺少 21 根人形骨或双鞋尖：{asset}");
        var restore = new Action[nodes.Length];
        for (int i = 0; i < nodes.Length; i++)
        {
            var node = nodes[i];
            var (position, rotation, scale) = (node.localPosition, node.localRotation, node.localScale);
            restore[i] = () => { node.SetLocalPositionAndRotation(position, rotation); node.localScale = scale; };
        }
        Avatar avatar;
        try
        {
            S0HumanoidPose.AlignArms(root, mapped);
            avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, new HumanDescription {
                human = mapped.Select(pair => new HumanBone { humanName = pair.Key, boneName = pair.Value.name,
                    limit = new HumanLimit { useDefaultValues = true } }).ToArray(),
                skeleton = nodes.Select(node => new SkeletonBone { name = node.name, position = node.localPosition,
                    rotation = node.localRotation, scale = node.localScale }).ToArray(),
                armStretch = .05f, legStretch = .05f, upperArmTwist = .35f, lowerArmTwist = .35f,
                upperLegTwist = .5f, lowerLegTwist = .5f
            });
        }
        finally { foreach (var restoreNode in restore) restoreNode(); }
        if (!avatar || !avatar.isValid || !avatar.isHuman)
            throw new InvalidOperationException($"短衣无法生成 Humanoid：{asset}");
        var path = $"Assets/Pilot/{asset}-Avatar.asset";
        AssetDatabase.DeleteAsset(path);
        AssetDatabase.CreateAsset(avatar, path);
        var animator = root.gameObject.AddComponent<Animator>();
        animator.avatar = avatar;
        animator.applyRootMotion = false;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;

        static string Label(string name) => new string(name.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
    }

    static void Verify(string path, string expected)
    {
        using var stream = File.OpenRead(path);
        using var sha = SHA256.Create();
        if (string.Concat(sha.ComputeHash(stream).Select(value => value.ToString("x2"))) != expected)
            throw new InvalidOperationException($"短衣验收输入指纹不符：{path}");
    }

    static string Argument(string key)
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, key);
        return index >= 0 && index + 1 < args.Length ? args[index + 1] : throw new ArgumentException($"缺少 {key}");
    }
}

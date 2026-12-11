using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static partial class S4LandmarkLab
{
    const string SecondaryRoot = "Assets/S4SecondaryGenerated";

    [Serializable]
    sealed class SecondaryInputs
    {
        public SecondaryLevel[] levels;
        public SecondaryMotion[] humanMotions;
    }

    [Serializable]
    sealed class SecondaryLevel
    {
        public string asset, title, file, sha256;
        public int lod;
        public bool humanoid;
        public string[] moves;
    }

    [Serializable]
    sealed class SecondaryMotion
    {
        public string name, file, sha256;
    }

    public static void BuildSecondaryAssets()
    {
        var args = Environment.GetCommandLineArgs();
        var output = Array.IndexOf(args, "-s4SecondaryPlayer");
        if (output < 0 || output + 1 == args.Length)
            throw new InvalidOperationException("缺少 S4 次级成品 Player 输出路径。");
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var inputs = File.ReadAllBytes(SecondaryRoot + "/Imports/inputs.json");
        var manifest = JsonUtility.FromJson<SecondaryInputs>(System.Text.Encoding.UTF8.GetString(inputs));
        using var digest = SHA256.Create();
        var audit = new GameObject("S4 Secondary Asset Admission").AddComponent<S4LandmarkSecondaryAssets>();
        audit.inputsSha256 = BitConverter.ToString(digest.ComputeHash(inputs)).Replace("-", "").ToLowerInvariant();
        audit.cameraView = new GameObject("Admission Camera").AddComponent<Camera>();
        audit.cameraView.clearFlags = CameraClearFlags.SolidColor;
        audit.cameraView.backgroundColor = new Color(.23f, .30f, .40f);
        audit.cameraView.fieldOfView = 39f;
        audit.cameraView.nearClipPlane = .05f;
        var light = new GameObject("Admission daylight").AddComponent<Light>();
        light.type = LightType.Directional;
        light.intensity = 1.5f;
        light.transform.rotation = Quaternion.Euler(45, -152, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.54f, .54f, .54f);
        var floor = GameObject.CreatePrimitive(PrimitiveType.Cube);
        floor.name = "Admission Floor";
        floor.transform.position = Vector3.down * .25f;
        floor.transform.localScale = new Vector3(42f, .5f, 32f);
        var floorMaterial = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        floorMaterial.SetColor("_BaseColor", new Color(.31f, .32f, .30f));
        const string floorPath = SecondaryRoot + "/Ground.mat";
        AssetDatabase.DeleteAsset(floorPath);
        AssetDatabase.CreateAsset(floorMaterial, floorPath);
        floor.GetComponent<Renderer>().sharedMaterial = floorMaterial;
        var human = SecondaryController("Human", manifest.humanMotions.Select(row =>
            (row.name, ReadHanLiClip($"{SecondaryRoot}/Imports/{row.file}", row.sha256, digest))).ToArray());
        audit.subjects = manifest.levels.GroupBy(row => row.asset).Select((set, index) =>
        {
            var stand = new GameObject(set.First().title).transform;
            stand.position = new Vector3((index - 1) * 6f, 0, 0);
            var entries = set.OrderBy(row => row.lod).ToArray();
            if (!entries.Select(row => row.lod).SequenceEqual(new[] { 0, 1, 2 }))
                throw new InvalidOperationException($"{set.Key} 的入场清单须有三档。");
            var levels = entries.Select(row => BindSecondaryLevel(stand, row, human, digest)).ToArray();
            var group = stand.gameObject.AddComponent<LODGroup>();
            var screenHeights = new[] { .48f, .18f, .025f };
            group.SetLODs(levels.Select((level, lod) => new LOD(screenHeights[lod], level.renderers)).ToArray());
            group.RecalculateBounds();
            return new S4LandmarkSecondaryAssets.Subject { group = group, levels = levels };
        }).ToArray();
        const string scenePath = SecondaryRoot + "/SecondaryAssets.unity";
        if (!EditorSceneManager.SaveScene(scene, scenePath))
            throw new InvalidOperationException("无法保存三件次级成品的联合入场场景。");
        PlayerSettings.productName = "S4SecondaryAssets";
        PlayerSettings.runInBackground = true;
        PlayerSettings.defaultScreenWidth = 1920;
        PlayerSettings.defaultScreenHeight = 1080;
        if (BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scenePath }, target = BuildTarget.StandaloneOSX, locationPathName = args[output + 1],
            options = BuildOptions.Development
        }).summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("S4 次级成品 Player 构建失败。");
    }

    static S4LandmarkSecondaryAssets.Level BindSecondaryLevel(Transform parent, SecondaryLevel row,
        RuntimeAnimatorController human, SHA256 digest)
    {
        var file = $"{SecondaryRoot}/Imports/{row.file}";
        RequireMotionDigest(file, row.sha256, digest);
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(file);
        if (!prefab)
            throw new InvalidOperationException($"{row.file} 未导入为模型。");
        var model = new GameObject($"{row.asset} LOD{row.lod}");
        model.transform.SetParent(parent, false);
        var imported = (GameObject)PrefabUtility.InstantiatePrefab(prefab, model.transform);
        var skins = model.GetComponentsInChildren<SkinnedMeshRenderer>();
        var parts = model.GetComponentsInChildren<Renderer>();
        if (skins.Length == 0)
            throw new InvalidOperationException($"{row.file} 缺少蒙皮。");
        var animator = row.humanoid
            ? S0HumanoidPose.EnsureAvatar(model.transform, $"{SecondaryRoot}/{row.asset}-lod{row.lod}.asset")
            : imported.GetComponentInChildren<Animator>() ?? imported.AddComponent<Animator>();
        if (!animator || (row.humanoid && !animator.isHuman))
            throw new InvalidOperationException($"{row.file} 骨架无效。");
        var bones = skins.SelectMany(skin => skin.bones).Where(bone => bone).Distinct().ToArray();
        var root = model.transform;
        if (row.humanoid)
        {
            var right = animator.GetBoneTransform(HumanBodyBones.RightUpperLeg);
            var left = animator.GetBoneTransform(HumanBodyBones.LeftUpperLeg);
            var foot = animator.GetBoneTransform(HumanBodyBones.RightFoot);
            var toes = animator.GetBoneTransform(HumanBodyBones.RightToes);
            if (!toes || !animator.GetBoneTransform(HumanBodyBones.LeftToes))
                throw new InvalidOperationException($"{row.file} 未映射双脚尖。");
            var front = Vector3.Cross(Vector3.up, right.position - left.position).normalized;
            if (Vector3.Dot(toes.position - foot.position, front) < 0)
                front = -front;
            root.rotation = Quaternion.FromToRotation(front, Vector3.back) * root.rotation;
        }
        var named = model.GetComponentsInChildren<Transform>();
        var pavilion = row.humanoid ? null : named.Single(t => t.name == "Pavilion");
        var socket = row.humanoid ? null : named.Single(t => t.name == "PavilionSocket");
        var trunk = row.humanoid ? null : bones.Single(t => t.name == "Trunk");
        if (pavilion && (pavilion.parent != socket || socket.parent != trunk
            || pavilion.GetComponentInChildren<SkinnedMeshRenderer>()))
            throw new InvalidOperationException($"{row.file} 的亭架没有挂在背部挂点。");
        var clips = AssetDatabase.LoadAllAssetsAtPath(file).OfType<AnimationClip>().ToLookup(clip => clip.name);
        animator.runtimeAnimatorController = row.humanoid ? human : SecondaryController($"Beast LOD{row.lod}",
            row.moves.Select(name => (name, clips[name].Single())).ToArray());
        animator.applyRootMotion = false;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        animator.enabled = false;
        foreach (var skin in skins)
            skin.updateWhenOffscreen = true;
        return new S4LandmarkSecondaryAssets.Level
        {
            asset = row.asset, lod = row.lod, file = row.file, sha256 = row.sha256, animator = animator,
            renderers = parts, skins = skins, bones = bones, moves = row.moves, pavilion = pavilion, trunk = trunk
        };
    }

    static RuntimeAnimatorController SecondaryController(string label, (string name, AnimationClip clip)[] clips)
    {
        var path = $"{SecondaryRoot}/{label}.controller";
        AssetDatabase.DeleteAsset(path);
        var controller = AnimatorController.CreateAnimatorControllerAtPath(path);
        var machine = controller.layers[0].stateMachine;
        foreach (var (name, clip) in clips)
            machine.AddState(name).motion = clip;
        return controller;
    }
}

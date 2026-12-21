using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.Build;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using Object = UnityEngine.Object;

namespace S3
{
    public static class S3SceneBuilder
    {
        const string ScenePath = "Assets/Scenes/M1InfiniteWorld.unity";
        const string Generated = "Assets/S3Generated";
        const string ResourcePath = Generated + "/Resources/S3Assets.asset";
        const string PcPipeline = "Assets/Settings/PC_RPAsset.asset";

        static string Repo => Path.GetFullPath(Path.Combine(Application.dataPath, "../.."));

        [MenuItem("山海试玩/装配正式场景")]
        public static void Prepare()
        {
            ImportAssets();
            if (!File.Exists(ScenePath)) Assemble();
        }

        public static void Assemble()
        {
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var root = new GameObject("M1 Infinite World");
            var game = root.AddComponent<S3Game>();
            var camera = new GameObject("Third person camera").AddComponent<Camera>();
            camera.tag = "MainCamera";
            camera.clearFlags = CameraClearFlags.Skybox;
            camera.backgroundColor = new Color(.62f, .73f, .75f);
            camera.nearClipPlane = .055f;
            camera.farClipPlane = 750;
            camera.fieldOfView = 60;
            camera.transform.SetPositionAndRotation(new Vector3(69, 58, -60), Quaternion.Euler(18, 215, 0));
            camera.gameObject.AddComponent<AudioListener>();
            camera.GetUniversalAdditionalCameraData().renderPostProcessing = false;
            var sun = new GameObject("Sun").AddComponent<Light>();
            sun.type = LightType.Directional;
            sun.transform.rotation = Quaternion.Euler(40, -35, 0);
            sun.color = new Color(1f, .91f, .76f);
            sun.shadows = LightShadows.Soft;
            sun.intensity = 1.2f;
            RenderSettings.sun = sun;
            RenderSettings.ambientMode = AmbientMode.Trilight;
            RenderSettings.ambientSkyColor = new Color(.52f, .65f, .71f);
            RenderSettings.ambientEquatorColor = new Color(.37f, .45f, .43f);
            RenderSettings.ambientGroundColor = new Color(.20f, .25f, .20f);
            RenderSettings.fog = true;
            RenderSettings.fogMode = FogMode.ExponentialSquared;
            RenderSettings.fogColor = camera.backgroundColor;
            RenderSettings.fogDensity = .0026f;

            var fields = new SerializedObject(game);
            fields.FindProperty("sceneCamera").objectReferenceValue = camera;
            fields.FindProperty("sun").objectReferenceValue = sun;
            fields.FindProperty("groundShader").objectReferenceValue = Shader.Find("S3/Terrain");
            fields.FindProperty("waterShader").objectReferenceValue = Shader.Find("S3/Water");
            fields.FindProperty("objectShader").objectReferenceValue = Shader.Find("Universal Render Pipeline/Lit");
            fields.FindProperty("mistShader").objectReferenceValue = Shader.Find("S3/Mist");
            fields.FindProperty("boltShader").objectReferenceValue = Shader.Find("Universal Render Pipeline/Unlit");
            fields.FindProperty("skyShader").objectReferenceValue = Shader.Find("S3/Sky");
            fields.FindProperty("grassShader").objectReferenceValue = Shader.Find("S3/Grass");
            fields.ApplyModifiedPropertiesWithoutUndo();

            Directory.CreateDirectory("Assets/Scenes");
            if (!EditorSceneManager.SaveScene(scene, ScenePath))
                throw new InvalidOperationException("无法保存 S3 正式场景");
            Debug.Log("S3_SCENE_READY");
        }

        [MenuItem("山海试玩/打开正式场景")]
        public static void Open()
        {
            if (EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
                EditorSceneManager.OpenScene(ScenePath);
        }

        public static void FullBuild()
        {
            Prepare();
            Build();
        }

        public static void Build() => BuildPlayer("M1 山海试玩", "com.fanren.m1shansea", "-s3BuildPath");

        public static void BuildM2Reference()
        {
            Prepare();
            BuildPlayer("M2 修仙参考试玩", "com.fanren.m2reference", "-buildOutput");
        }

        public static void BuildM2()
        {
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            if (!art || !art.HasCompleteLibrary)
                throw new InvalidOperationException("请先装入 S4 地图、角色、群演、四态件与道具交接清单");
            S6CollisionBake.Bake();
            S6SoulImport.Import();
            Prepare();
            BuildPlayer("凡人修仙世界", "com.fanren.m2", "-buildOutput", BuildTarget.StandaloneOSX);
        }

        public static void BuildM2Windows()
        {
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            if (!art || !art.HasCompleteLibrary)
                throw new InvalidOperationException("请先装入 S4 地图、角色、群演、四态件与道具交接清单");
            S6CollisionBake.Bake();
            S6SoulImport.Import();
            Prepare();
            BuildPlayer("凡人修仙世界", "com.fanren.m2", "-buildOutput", BuildTarget.StandaloneWindows64);
        }

        static void BuildPlayer(string product, string identifier, string pathFlag,
            BuildTarget buildTarget = BuildTarget.StandaloneOSX)
        {
            if (!AssetDatabase.LoadAssetAtPath<S3Assets>(ResourcePath))
                throw new InvalidOperationException("请先生成 S3 正式素材");
            var args = Environment.GetCommandLineArgs();
            var index = Array.IndexOf(args, pathFlag);
            if (index < 0 || index + 1 >= args.Length) throw new ArgumentException($"请提供 {pathFlag}");
            var target = Path.GetFullPath(args[index + 1]);
            Directory.CreateDirectory(Path.GetDirectoryName(target));
            var oldPipeline = GraphicsSettings.defaultRenderPipeline;
            var oldProduct = PlayerSettings.productName;
            var oldWidth = PlayerSettings.defaultScreenWidth;
            var oldHeight = PlayerSettings.defaultScreenHeight;
            var oldMode = PlayerSettings.fullScreenMode;
            var oldArch = PlayerSettings.GetArchitecture(NamedBuildTarget.Standalone);
            var oldIdentifier = PlayerSettings.GetApplicationIdentifier(NamedBuildTarget.Standalone);
            var oldFrameTiming = PlayerSettings.enableFrameTimingStats;
            try
            {
                GraphicsSettings.defaultRenderPipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>(PcPipeline);
                PlayerSettings.productName = product;
                PlayerSettings.fullScreenMode = FullScreenMode.Windowed;
                PlayerSettings.defaultScreenWidth = 1920;
                PlayerSettings.defaultScreenHeight = 1080;
                if (buildTarget == BuildTarget.StandaloneOSX)
                    PlayerSettings.SetArchitecture(NamedBuildTarget.Standalone, 1);
                PlayerSettings.SetApplicationIdentifier(NamedBuildTarget.Standalone, identifier);
                PlayerSettings.enableFrameTimingStats = true;
                var report = BuildPipeline.BuildPlayer(new[] { ScenePath }, target, buildTarget, BuildOptions.None);
                if (report.summary.result != UnityEditor.Build.Reporting.BuildResult.Succeeded)
                    throw new InvalidOperationException($"S3 打包失败，错误 {report.summary.totalErrors} 项");
                Debug.Log($"S3_BUILD_PASS {report.summary.totalSize} {target}");
            }
            finally
            {
                GraphicsSettings.defaultRenderPipeline = oldPipeline;
                PlayerSettings.productName = oldProduct;
                PlayerSettings.defaultScreenWidth = oldWidth;
                PlayerSettings.defaultScreenHeight = oldHeight;
                PlayerSettings.fullScreenMode = oldMode;
                if (buildTarget == BuildTarget.StandaloneOSX)
                    PlayerSettings.SetArchitecture(NamedBuildTarget.Standalone, oldArch);
                PlayerSettings.SetApplicationIdentifier(NamedBuildTarget.Standalone, oldIdentifier);
                PlayerSettings.enableFrameTimingStats = oldFrameTiming;
            }
        }

        static void ImportAssets()
        {
            Directory.CreateDirectory(Generated + "/Imports");
            Directory.CreateDirectory(Generated + "/Resources");
            var source = Path.Combine(Repo, "assets/production");
            var s0 = Path.Combine(source, "s0_benchmarks");
            var hanLi = Copy(Path.Combine(source, "s4_batch1_tiannan/han-li/formal/HanLi.glb"), "HanLi.glb");
            var sword = Copy(Path.Combine(s0, "unity-input/FlyingSword.glb"), "FlyingSword.glb");
            var motions = new[] { "idle", "walk", "run", "jump", "swim", "sword-stance", "hit-reaction" };
            foreach (var motion in motions)
                Copy(Path.Combine(s0, "unity-input/Motions", motion + ".fbx"), motion + ".fbx");
            var pine = CopyLods(s0, "Pine");
            var rock = CopyLods(s0, "RidgeRock");
            var pineStates = CopyStates(source, "tree");
            var rockStates = CopyStates(source, "rock");
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);

            var existing = AssetDatabase.LoadAssetAtPath<S3Assets>(ResourcePath);
            var settings = existing ? existing : ScriptableObject.CreateInstance<S3Assets>();
            var packed = new S3PackedVisuals();
            GameObject Pack(string path) => packed.SaveModel(Model(path), Path.GetFileNameWithoutExtension(path));
            settings.hanLi = PreparePlayer(hanLi, motions, packed);
            settings.sword = Pack(sword);
            settings.pines = Lods(pine, Pack);
            settings.rocks = Lods(rock, Pack);
            settings.pineStates = pineStates.Select(Pack).ToArray();
            settings.rockStates = rockStates.Select(Pack).ToArray();
            if (!existing) AssetDatabase.CreateAsset(settings, ResourcePath);
            EditorUtility.SetDirty(settings);
            AssetDatabase.SaveAssets();
        }

        static S3Assets.Detail[] Lods(string[][] variants, Func<string, GameObject> model) =>
            variants.Select(paths => new S3Assets.Detail { levels = paths.Select(model).ToArray() }).ToArray();

        static string[][] CopyLods(string s0, string name) => Enumerable.Range(1, 5)
            .Select(variant => Enumerable.Range(0, 3).Select(level =>
            {
                var stem = $"{name}-{variant:00}";
                return Copy(Path.Combine(s0, "qc/scene", stem, "lods", $"LOD{level}.glb"), $"{stem}-LOD{level}.glb");
            }).ToArray()).ToArray();

        static string[] CopyStates(string root, string name) =>
            new[] { "intact", "burning", "fractured", "burning_fractured" }
                .Select(state => Copy(Path.Combine(root, "s4_common_kit", $"{name}-breakage", state + ".glb"),
                    $"{name}-{state}.glb")).ToArray();

        static string Copy(string source, string name)
        {
            if (!File.Exists(source)) throw new FileNotFoundException("缺少 S3 素材", source);
            var path = Generated + "/Imports/" + name;
            var target = new FileInfo(path);
            var original = new FileInfo(source);
            if (!target.Exists || original.Length != target.Length || original.LastWriteTimeUtc != target.LastWriteTimeUtc)
            {
                File.Copy(source, path, true);
                File.SetLastWriteTimeUtc(path, original.LastWriteTimeUtc);
            }
            return path;
        }

        static GameObject Model(string path)
        {
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!model) throw new InvalidOperationException($"无法导入 {path}");
            return model;
        }

        static GameObject PreparePlayer(string file, string[] motions, S3PackedVisuals packed)
        {
            var root = new GameObject("Han Li");
            try
            {
                var model = (GameObject)PrefabUtility.InstantiatePrefab(Model(file));
                PrefabUtility.UnpackPrefabInstance(model, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
                model.transform.SetParent(root.transform, false);
                var animator = S0UnityLab.EnsureAvatar(root.transform, Generated + "/HanLi-Avatar.asset");
                if (!animator) throw new InvalidOperationException("韩立人形骨架或鞋尖导入失败");
                if (!animator.GetBoneTransform(HumanBodyBones.LeftToes) || !animator.GetBoneTransform(HumanBodyBones.RightToes))
                    throw new InvalidOperationException("韩立缺少鞋尖骨骼");

                var controllerPath = Generated + "/HanLi.controller";
                AssetDatabase.DeleteAsset(controllerPath);
                var controller = AnimatorController.CreateAnimatorControllerAtPath(controllerPath);
                var machine = controller.layers[0].stateMachine;
                foreach (var motion in motions)
                {
                    var path = Generated + "/Imports/" + motion + ".fbx";
                    var importer = (ModelImporter)AssetImporter.GetAtPath(path);
                    if (importer.animationType != ModelImporterAnimationType.Human)
                    {
                        importer.animationType = ModelImporterAnimationType.Human;
                        importer.optimizeGameObjects = false;
                        importer.SaveAndReimport();
                    }
                    var clip = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                        .First(candidate => !candidate.name.StartsWith("__", StringComparison.Ordinal));
                    var clipSettings = AnimationUtility.GetAnimationClipSettings(clip);
                    clipSettings.loopTime = motion is "idle" or "walk" or "run" or "swim" or "sword-stance";
                    var playable = Object.Instantiate(clip);
                    playable.name = motion;
                    AnimationUtility.SetAnimationClipSettings(playable, clipSettings);
                    AssetDatabase.AddObjectToAsset(playable, controllerPath);
                    machine.AddState(motion).motion = playable;
                }
                animator.runtimeAnimatorController = controller;
                var skin = model.GetComponentsInChildren<SkinnedMeshRenderer>().OrderByDescending(r => r.sharedMesh.vertexCount).First();
                root.AddComponent<S4HanLiClothClearance>().Configure(animator, skin, true);
                packed.PackMaterials(root, "HanLi", 2048);
                var bottom = model.GetComponentsInChildren<Renderer>().Min(renderer => renderer.bounds.min.y);
                model.transform.localPosition -= Vector3.up * bottom;
                return PrefabUtility.SaveAsPrefabAsset(root, Generated + "/HanLi.prefab");
            }
            finally { Object.DestroyImmediate(root); }
        }
    }
}

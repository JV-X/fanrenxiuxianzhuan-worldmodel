using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class WenQingGameBuilder
{
    const string Asset = "Assets/Character/WenQing.glb";

    static string Argument(string name)
    {
        var args = Environment.GetCommandLineArgs();
        return args[Array.IndexOf(args, name) + 1];
    }

    public static void Build()
    {
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline) throw new InvalidOperationException("缺少 URP");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        AssetDatabase.ImportAsset(Asset, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(Asset);
        var model = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        Directory.CreateDirectory("Assets/Game");
        AssetDatabase.Refresh();
        var animator = BuildAvatar(model);
        if (!animator || !animator.avatar.isHuman || !animator.avatar.isValid)
            throw new InvalidOperationException("温青 21 骨 Avatar 失败");
        var check = model.AddComponent<WenQingGameCheck>();
        check.lod = Argument("-wenQingLOD");
        check.animator = animator;
        check.sourceSha256 = WenQingGameCheck.Digest(Asset);
        check.clips = WenQingGameCheck.ClipNames.Select(LoadMotion).ToArray();
        check.clipHashes = WenQingGameCheck.ClipNames.Select(name => WenQingGameCheck.Digest(MotionPath(name))).ToArray();
        check.waist = animator.GetComponentsInChildren<Transform>().Single(node => node.name == "SkirtWaist");
        check.renderers = model.GetComponentsInChildren<SkinnedMeshRenderer>();
        check.physicsSkins = PhysicsSkins(model.transform, animator, check.renderers, check.lod);
        check.floor = Solid("路面", new Vector3(0, -.05f, 6), new Vector3(20, .1f, 30),
            new Color(.28f, .31f, .31f));
        check.wall = Solid("低矮石挡", new Vector3(0, .22f, 12.5f), new Vector3(2.2f, .44f, .18f),
            new Color(.35f, .28f, .23f));
        check.palm = check.gameObject.AddComponent<WenQingPalmStrike>();
        check.palm.hand = animator.GetBoneTransform(HumanBodyBones.RightHand);
        check.palm.target = Solid("掌击近靶", Vector3.zero, new Vector3(.38f, .54f, .34f), new Color(.48f, .33f, .19f));
        check.palm.miss = Solid("掌击远靶", Vector3.zero, check.palm.target.transform.localScale, new Color(.32f, .40f, .47f));
        foreach (var target in new[] { check.palm.target, check.palm.miss })
        {
            target.gameObject.layer = WenQingPalmStrike.TargetLayer;
            target.isTrigger = true;
            target.gameObject.SetActive(false);
        }
        for (var row = -2; row <= 17; row++)
            for (var side = -1; side <= 1; side += 2)
            {
                var marker = Solid("标线", new Vector3(.72f * side, .001f, row), new Vector3(.21f, .002f, .022f),
                    new Color(.48f, .52f, .50f));
                UnityEngine.Object.DestroyImmediate(marker);
            }
        check.cameras = new[] { View(0), View(1) };
        Illuminate(46f, 126f, 1.49f, LightShadows.Soft);
        Illuminate(51f, -57f, .68f, LightShadows.None);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.42f, .44f, .44f);
        const string scene = "Assets/Game/Acceptance.unity";
        EditorSceneManager.SaveScene(model.scene, scene);
        PlayerSettings.productName = "S4WenQingGame";
        PlayerSettings.runInBackground = true;
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scene }, locationPathName = Argument("-wenQingApp"),
            target = BuildTarget.StandaloneOSX,
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("温青游戏速度验收场构建失败");
    }

    static Camera View(int side)
    {
        var camera = new GameObject($"Camera{side}").AddComponent<Camera>();
        camera.rect = new Rect(.5f * side, 0, .5f, 1);
        camera.depth = side;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.30f, .33f, .34f);
        camera.orthographic = true;
        camera.orthographicSize = 1.15f;
        return camera;
    }

    static Animator BuildAvatar(GameObject model)
    {
        var root = model.GetComponentsInChildren<Transform>().Single(t => t.name == "Hips").parent;
        var meshNodes = model.GetComponentsInChildren<SkinnedMeshRenderer>().Select(r => r.transform).ToHashSet();
        var nodes = root.GetComponentsInChildren<Transform>().Where(t => !meshNodes.Contains(t)).ToArray();
        static string Key(string text) => new(text.Where(char.IsLetterOrDigit).Select(char.ToLowerInvariant).ToArray());
        var index = nodes.ToDictionary(t => Key(t.name));
        var map = HumanTrait.BoneName.Where(name => index.ContainsKey(Key(name)))
            .ToDictionary(name => name, name => index[Key(name)]);
        if (map.Count != 21) throw new InvalidOperationException($"温青骨骼映射实得 {map.Count}");
        var pose = nodes.Select(n => (n.localPosition, n.localRotation, n.localScale)).ToArray();
        S0HumanoidPose.AlignArms(root, map);
        var avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, new HumanDescription
        {
            human = map.Select(pair => new HumanBone
            {
                humanName = pair.Key, boneName = pair.Value.name, limit = new HumanLimit { useDefaultValues = true },
            }).ToArray(),
            skeleton = nodes.Select(n => new SkeletonBone
            {
                name = n.name, position = n.localPosition, rotation = n.localRotation, scale = n.localScale,
            }).ToArray(),
            armStretch = .05f, legStretch = .05f, upperArmTwist = .35f, lowerArmTwist = .35f,
            upperLegTwist = .5f, lowerLegTwist = .5f,
        });
        for (var i = 0; i < nodes.Length; ++i)
        {
            nodes[i].SetLocalPositionAndRotation(pose[i].localPosition, pose[i].localRotation);
            nodes[i].localScale = pose[i].localScale;
        }
        const string file = "Assets/Game/WenQingAvatar.asset";
        AssetDatabase.DeleteAsset(file);
        AssetDatabase.CreateAsset(avatar, file);
        var animator = root.GetComponent<Animator>();
        if (!animator)
            animator = root.gameObject.AddComponent<Animator>();
        animator.avatar = avatar;
        animator.applyRootMotion = false;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        return animator;
    }

    static SkinnedMeshRenderer[] PhysicsSkins(Transform model, Animator animator,
        SkinnedMeshRenderer[] active, string lod)
    {
        var body = active.Where(part => !part.name.StartsWith("Skirt_", StringComparison.Ordinal)).ToArray();
        if (lod == "LOD0")
            return body;
        var source = AssetDatabase.LoadAssetAtPath<GameObject>("Assets/Character/PhysicsLOD0.glb");
        if (!source)
            throw new InvalidOperationException("低档温青缺少已验收的 LOD0 碰撞蒙皮");
        var boneMap = animator.GetComponentsInChildren<Transform>().ToDictionary(node => node.name);
        var sourceByName = source.GetComponentsInChildren<SkinnedMeshRenderer>().ToDictionary(part => part.name);
        return body.Select(activePart =>
        {
            var reference = sourceByName[activePart.name];
            var node = new GameObject("Physics_" + activePart.name);
            node.transform.SetParent(activePart.transform, false);
            var shape = node.AddComponent<SkinnedMeshRenderer>();
            shape.sharedMesh = reference.sharedMesh;
            shape.bones = reference.bones.Select(bone => boneMap[bone.name]).ToArray();
            shape.rootBone = boneMap[reference.rootBone.name];
            shape.updateWhenOffscreen = true;
            shape.enabled = false;
            return shape;
        }).ToArray();
    }

    static BoxCollider Solid(string title, Vector3 location, Vector3 dimensions, Color color)
    {
        var obj = GameObject.CreatePrimitive(PrimitiveType.Cube);
        obj.name = title;
        obj.transform.position = location;
        obj.transform.localScale = dimensions;
        var material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        material.SetColor("_BaseColor", color);
        var path = $"Assets/Game/Material-{color.GetHashCode()}.mat";
        var saved = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (!saved)
        {
            AssetDatabase.CreateAsset(material, path);
            saved = material;
        }
        else UnityEngine.Object.DestroyImmediate(material);
        obj.GetComponent<MeshRenderer>().sharedMaterial = saved;
        return obj.GetComponent<BoxCollider>();
    }

    static void Illuminate(float pitch, float yaw, float intensity, LightShadows shadows)
    {
        var light = new GameObject("Directional").AddComponent<Light>();
        light.type = LightType.Directional;
        light.transform.rotation = Quaternion.Euler(pitch, yaw, 0);
        light.intensity = intensity;
        light.shadows = shadows;
    }

    static string MotionPath(string name) => $"Assets/Motions/{name}.fbx";

    static AnimationClip LoadMotion(string name)
    {
        var path = MotionPath(name);
        var importer = (ModelImporter)AssetImporter.GetAtPath(path);
        if (importer.animationType != ModelImporterAnimationType.Human || importer.optimizeGameObjects)
        {
            importer.animationType = ModelImporterAnimationType.Human;
            importer.optimizeGameObjects = false;
            importer.SaveAndReimport();
        }
        return AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
            .Single(c => !c.name.StartsWith("__preview__", StringComparison.Ordinal) && c.humanMotion && c.length > .08f);
    }
}

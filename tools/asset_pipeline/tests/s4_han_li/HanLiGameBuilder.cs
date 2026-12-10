using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class HanLiGameBuilder
{
    const string Asset = "Assets/Character/HanLi.glb";

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var characterIndex = Array.IndexOf(args, "-s4GameCharacter");
        var character = characterIndex >= 0 ? args[characterIndex + 1] : "han-li";
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline) throw new InvalidOperationException("隔离场缺少 URP。");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        Directory.CreateDirectory("Assets/Game");
        AssetDatabase.Refresh();
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(Asset);
        if (!prefab) throw new InvalidOperationException($"未导入角色 {character}。");
        var actor = new GameObject(character + " physics");
        actor.layer = 2;
        var controller = actor.AddComponent<CharacterController>();
        controller.center = Vector3.up * .92f;
        controller.radius = .34f;
        controller.height = 1.84f;
        controller.stepOffset = .34f;
        controller.slopeLimit = 50f;
        controller.skinWidth = .045f;
        controller.minMoveDistance = 0f;
        var facing = new GameObject(character + " display");
        facing.transform.SetParent(actor.transform, false);
        var model = new GameObject(character + " formal model");
        model.transform.SetParent(facing.transform, false);
        PrefabUtility.InstantiatePrefab(prefab, model.transform);
        var skins = model.GetComponentsInChildren<SkinnedMeshRenderer>();
        var skin = character == "wang-chan" ? skins.Single(part => part.name == "WangChan_01") : skins.Single();
        var bones = skin.bones.ToDictionary(b => b.name);
        var forward = Vector3.Cross(Vector3.up, bones["Right_UpperLeg"].position - bones["Left_UpperLeg"].position).normalized;
        if (Vector3.Dot(bones["Right_Toes"].position - bones["Right_Foot"].position, forward) < 0)
            forward = -forward;
        model.transform.rotation = Quaternion.FromToRotation(forward, Vector3.forward);
        var scratch = new Mesh();
        skin.BakeMesh(scratch);
        model.transform.position -= Vector3.up * scratch.vertices.Min(v => skin.transform.TransformPoint(v).y);
        UnityEngine.Object.DestroyImmediate(scratch);
        foreach (var part in skins) part.updateWhenOffscreen = true;
        var animator = S0HumanoidPose.EnsureAvatar(model.transform, "Assets/Game/HanLiAvatar.asset");
        if (!animator || !animator.GetBoneTransform(HumanBodyBones.LeftToes) || !animator.GetBoneTransform(HumanBodyBones.RightToes))
            throw new InvalidOperationException($"角色 {character} 不能映射双鞋尖。");
        var check = actor.AddComponent<HanLiGameCheck>();
        check.character = character;
        check.sourceSha256 = HanLiGameCheck.Digest(Asset);
        check.clips = HanLiGameCheck.ClipNames.Select(LoadMotion).ToArray();
        check.clipHashes = HanLiGameCheck.ClipNames.Select(name => HanLiGameCheck.Digest(MotionPath(name))).ToArray();
        check.controller = controller;
        check.model = facing.transform;
        check.display = facing.AddComponent<S4LandmarkHanLiDisplay>();
        check.display.motionRig = model.transform;
        check.display.skin = skin;
        check.display.motionAnimator = animator;
        check.display.sha256 = check.sourceSha256;
        check.display.motionController = Locomotion(check.clips);
        check.floor = Solid("Stone road", new Vector3(0, -.15f, 6), new Vector3(22, .3f, 38),
            new Color(.27f, .32f, .32f));
        check.wall = Solid("Test wall", new Vector3(0, .63f, 12), new Vector3(1.9f, 1.26f, .28f),
            new Color(.49f, .42f, .34f));
        if (character == "han-li") AddSword(check, animator, facing.transform);
        else if (character == "wang-chan")
        {
            check.palmHand = animator.GetBoneTransform(HumanBodyBones.RightHand);
            check.palmTrail = AddPalmTrail();
            AddTargets(check);
        }
        var stripColor = new Color(.44f, .51f, .49f);
        for (var row = -2; row <= 17; row++)
            for (var side = -1; side <= 1; side += 2)
            {
                var mark = Solid("Road marks", new Vector3(.82f * side, .002f, row),
                    new Vector3(.24f, .002f, .035f), stripColor);
                UnityEngine.Object.DestroyImmediate(mark);
            }
        var camera = new GameObject("Gameplay camera").AddComponent<Camera>();
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.22f, .29f, .35f);
        camera.fieldOfView = 44f;
        check.cameraView = camera;
        var light = new GameObject("Daylight").AddComponent<Light>();
        light.type = LightType.Directional;
        light.transform.rotation = Quaternion.Euler(44, -37, 0);
        light.intensity = 1.32f;
        light.shadows = LightShadows.Hard;
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.48f, .49f, .53f);
        const string scenePath = "Assets/Game/HanLiGame.unity";
        EditorSceneManager.SaveScene(scene, scenePath);
        PlayerSettings.productName = "S4HanLiGame";
        PlayerSettings.runInBackground = true;
        var app = args[Array.IndexOf(args, "-hanLiGameApp") + 1];
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scenePath }, locationPathName = app, target = BuildTarget.StandaloneOSX,
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("韩立独立包构建失败。");
    }

    static void AddSword(HanLiGameCheck check, Animator animator, Transform facing)
    {
        const string swordPath = "Assets/Character/BambooSword.glb";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(swordPath);
        if (!prefab) throw new InvalidOperationException("未导入已验收的青竹蜂云剑。");
        var hand = animator.GetBoneTransform(HumanBodyBones.RightHand);
        var elbow = animator.GetBoneTransform(HumanBodyBones.RightLowerArm);
        var sword = (GameObject)PrefabUtility.InstantiatePrefab(prefab, hand);
        var parts = sword.GetComponentsInChildren<Transform>();
        var grip = parts.Single(part => part.name == "SwordGrip");
        check.swordTip = parts.Single(part => part.name == "BladeTip");
        check.swordGrip = grip;
        check.swordHandle = sword.transform;
        check.swordSha256 = HanLiGameCheck.Digest(swordPath);
        check.swordPalmLocal = hand.InverseTransformDirection((hand.position - elbow.position).normalized) * .048f;
        var gripInSword = sword.transform.InverseTransformPoint(grip.position);
        sword.transform.localRotation = Quaternion.Inverse(hand.rotation) * Quaternion.LookRotation(-facing.right, facing.forward);
        sword.transform.localPosition = check.swordPalmLocal - sword.transform.localRotation * gripInSword;
        sword.SetActive(false);
        AddTargets(check);
    }

    static void AddTargets(HanLiGameCheck check)
    {
        check.attackTarget = Solid("Near target", Vector3.zero, new Vector3(.32f, .50f, .28f),
            new Color(.48f, .33f, .19f));
        check.attackMiss = Solid("Far target", Vector3.zero, check.attackTarget.transform.localScale,
            new Color(.32f, .40f, .47f));
        foreach (var target in new[] { check.attackTarget, check.attackMiss })
        {
            target.gameObject.layer = 10;
            target.isTrigger = true;
            target.gameObject.SetActive(false);
        }
    }

    static LineRenderer AddPalmTrail()
    {
        var trail = new GameObject("Palm strike pulse").AddComponent<LineRenderer>();
        trail.positionCount = 2;
        trail.startWidth = .10f;
        trail.endWidth = .022f;
        trail.numCapVertices = 4;
        const string path = "Assets/Game/PalmPulse.mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (!material)
        {
            material = new Material(Shader.Find("Universal Render Pipeline/Unlit"));
            material.SetColor("_BaseColor", new Color(.74f, .12f, .18f));
            AssetDatabase.CreateAsset(material, path);
        }
        trail.sharedMaterial = material;
        trail.enabled = false;
        return trail;
    }

    static AnimatorController Locomotion(AnimationClip[] clips)
    {
        const string path = "Assets/Game/HanLi.controller";
        AssetDatabase.DeleteAsset(path);
        var asset = AnimatorController.CreateAnimatorControllerAtPath(path);
        var machine = asset.layers[0].stateMachine;
        for (var i = 0; i < 3; i++)
        {
            var loop = UnityEngine.Object.Instantiate(clips[i]);
            loop.name = HanLiGameCheck.ClipNames[i];
            var settings = AnimationUtility.GetAnimationClipSettings(loop);
            settings.loopTime = true;
            AnimationUtility.SetAnimationClipSettings(loop, settings);
            AssetDatabase.AddObjectToAsset(loop, path);
            var state = machine.AddState(loop.name);
            state.motion = loop;
            if (i == 0) machine.defaultState = state;
        }
        return asset;
    }

    static BoxCollider Solid(string label, Vector3 point, Vector3 size, Color color)
    {
        var node = GameObject.CreatePrimitive(PrimitiveType.Cube);
        node.name = label;
        node.layer = 8;
        node.transform.SetPositionAndRotation(point, Quaternion.identity);
        node.transform.localScale = size;
        var path = $"Assets/Game/Surface-{color.GetHashCode()}.mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (!material)
        {
            material = new Material(Shader.Find("Universal Render Pipeline/Lit"));
            material.SetColor("_BaseColor", color);
            AssetDatabase.CreateAsset(material, path);
        }
        node.GetComponent<MeshRenderer>().sharedMaterial = material;
        return node.GetComponent<BoxCollider>();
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
        return AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().Single(clip =>
            clip.humanMotion && clip.length > .08f && !clip.name.StartsWith("__", StringComparison.Ordinal));
    }
}

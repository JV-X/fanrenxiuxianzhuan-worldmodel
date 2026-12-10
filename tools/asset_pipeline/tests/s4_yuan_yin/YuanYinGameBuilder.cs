using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class YuanYinGameBuilder
{
    const string Asset = "Assets/Character/Actor.glb";

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var characterIndex = Array.IndexOf(args, "-s4GameCharacter");
        var character = characterIndex >= 0 ? args[characterIndex + 1] : "yin-yue";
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
        var bones = skins.SelectMany(part => part.bones).Distinct().ToDictionary(bone => bone.name);
        var forward = Vector3.Cross(Vector3.up, bones["Right_UpperLeg"].position - bones["Left_UpperLeg"].position).normalized;
        if (Vector3.Dot(bones["Right_Toes"].position - bones["Right_Foot"].position, forward) < 0)
            forward = -forward;
        model.transform.rotation = Quaternion.FromToRotation(forward, Vector3.forward);
        var scratch = new Mesh();
        float lowest = float.PositiveInfinity;
        foreach (var part in skins)
        {
            part.BakeMesh(scratch);
            foreach (var point in scratch.vertices)
                lowest = Mathf.Min(lowest, part.transform.TransformPoint(point).y);
            part.updateWhenOffscreen = true;
        }
        model.transform.position -= Vector3.up * lowest;
        UnityEngine.Object.DestroyImmediate(scratch);
        var footSupport = FootSupport(model.transform, skins);
        var animator = S0HumanoidPose.EnsureAvatar(model.transform, "Assets/Game/ActorAvatar.asset");
        if (!animator || !animator.GetBoneTransform(HumanBodyBones.LeftToes) || !animator.GetBoneTransform(HumanBodyBones.RightToes))
            throw new InvalidOperationException($"角色 {character} 不能映射双鞋尖。");
        var check = actor.AddComponent<YuanYinGameCheck>();
        check.character = character;
        check.sourceSha256 = YuanYinGameCheck.Digest(Asset);
        check.clips = YuanYinGameCheck.ClipNames.Select(LoadMotion).ToArray();
        check.clipHashes = YuanYinGameCheck.ClipNames.Select(name => YuanYinGameCheck.Digest(MotionPath(name))).ToArray();
        check.controller = controller;
        check.model = facing.transform;
        check.display = facing.AddComponent<S4LandmarkHanLiDisplay>();
        check.display.motionRig = model.transform;
        check.display.skin = footSupport;
        check.display.motionAnimator = animator;
        check.display.sha256 = check.sourceSha256;
        check.display.motionController = Locomotion(check.clips);
        check.floor = Solid("Stone road", new Vector3(0, -.15f, 6), new Vector3(22, .3f, 38),
            new Color(.27f, .32f, .32f));
        check.wall = Solid("Test wall", new Vector3(0, .63f, 12), new Vector3(1.9f, 1.26f, .28f),
            new Color(.49f, .42f, .34f));
        AddPalm(check, animator);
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
        const string scenePath = "Assets/Game/ActorGame.unity";
        EditorSceneManager.SaveScene(scene, scenePath);
        PlayerSettings.productName = "S4YuanYinGame";
        PlayerSettings.runInBackground = true;
        var app = args[Array.IndexOf(args, "-s4GameApp") + 1];
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scenePath }, locationPathName = app, target = BuildTarget.StandaloneOSX,
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("角色关卡 B 独立包构建失败。");
    }

    static void AddPalm(YuanYinGameCheck check, Animator animator)
    {
        var hand = animator.GetBoneTransform(HumanBodyBones.RightHand);
        var elbow = animator.GetBoneTransform(HumanBodyBones.RightLowerArm);
        var palm = new GameObject("Right palm contact");
        palm.transform.SetParent(hand, false);
        var forward = hand.InverseTransformDirection((hand.position - elbow.position).normalized);
        palm.transform.localPosition = forward * .045f;
        check.palmStart = palm.transform;
        var tip = new GameObject("Right palm tip");
        tip.transform.SetParent(palm.transform, false);
        tip.transform.localPosition = forward * .075f;
        check.palmTip = tip.transform;
        check.palmTarget = Solid("Palm hit target", Vector3.zero, new Vector3(.32f, .50f, .28f), new Color(.48f, .33f, .19f));
        check.palmMiss = Solid("Palm miss control", Vector3.zero, check.palmTarget.transform.localScale, new Color(.32f, .40f, .47f));
        foreach (var target in new[] { check.palmTarget, check.palmMiss })
        {
            target.gameObject.layer = 10;
            target.isTrigger = true;
            target.gameObject.SetActive(false);
        }
    }

    static SkinnedMeshRenderer FootSupport(Transform model, SkinnedMeshRenderer[] skins)
    {
        var bones = skins.SelectMany(skin => skin.bones).Distinct().ToArray();
        var points = new List<Vector3>();
        var weights = new List<BoneWeight>();
        var baked = new Mesh();
        foreach (var skin in skins)
        {
            skin.BakeMesh(baked);
            var source = baked.vertices;
            var sourceWeights = skin.sharedMesh.boneWeights;
            var matrix = model.worldToLocalMatrix * skin.localToWorldMatrix;
            var remap = skin.bones.Select(bone => Array.IndexOf(bones, bone)).ToArray();
            for (var index = 0; index < source.Length; index++)
            {
                var weight = sourceWeights[index];
                float foot = 0;
                Add(weight.boneIndex0, weight.weight0);
                Add(weight.boneIndex1, weight.weight1);
                Add(weight.boneIndex2, weight.weight2);
                Add(weight.boneIndex3, weight.weight3);
                if (foot < .70f) continue;
                weight.boneIndex0 = remap[weight.boneIndex0];
                weight.boneIndex1 = remap[weight.boneIndex1];
                weight.boneIndex2 = remap[weight.boneIndex2];
                weight.boneIndex3 = remap[weight.boneIndex3];
                points.Add(matrix.MultiplyPoint3x4(source[index]));
                weights.Add(weight);
                void Add(int slot, float value)
                {
                    var name = skin.bones[slot].name;
                    if (name.EndsWith("_Foot", StringComparison.Ordinal) || name.EndsWith("_Toes", StringComparison.Ordinal)) foot += value;
                }
            }
        }
        UnityEngine.Object.DestroyImmediate(baked);
        if (points.Count < 40) throw new InvalidOperationException("双脚真实顶点不足。");
        var node = new GameObject("Ground foot samples");
        node.transform.SetParent(model, false);
        var mesh = new Mesh { name = "Real foot support samples", vertices = points.ToArray(), boneWeights = weights.ToArray(),
            bindposes = bones.Select(bone => bone.worldToLocalMatrix * model.localToWorldMatrix).ToArray() };
        mesh.triangles = Array.Empty<int>();
        mesh.RecalculateBounds();
        const string path = "Assets/Game/FootSupport.asset";
        AssetDatabase.DeleteAsset(path);
        AssetDatabase.CreateAsset(mesh, path);
        var support = node.AddComponent<SkinnedMeshRenderer>();
        support.sharedMesh = mesh;
        support.bones = bones;
        support.rootBone = skins[0].rootBone;
        support.updateWhenOffscreen = true;
        support.enabled = false;
        return support;
    }

    static AnimatorController Locomotion(AnimationClip[] clips)
    {
        const string path = "Assets/Game/Actor.controller";
        AssetDatabase.DeleteAsset(path);
        var asset = AnimatorController.CreateAnimatorControllerAtPath(path);
        var machine = asset.layers[0].stateMachine;
        for (var i = 0; i < 3; i++)
        {
            var loop = UnityEngine.Object.Instantiate(clips[i]);
            loop.name = YuanYinGameCheck.ClipNames[i];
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

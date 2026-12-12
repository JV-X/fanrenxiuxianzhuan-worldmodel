using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

public static partial class S4LandmarkLab
{
    static void BindHanLiMotion(GameObject model, S4LandmarkHanLiDisplay display,
        S4LandmarkHanLiDisplay.MotionSource[] sources)
    {
        if (!sources.Select(source => source.name).SequenceEqual(new[] { "idle", "walk", "run" }))
            throw new InvalidOperationException("韩立需按序导入待机、步行及奔跑动作。");

        var animator = S0HumanoidPose.EnsureAvatar(model.transform, Root + "/Generated/Han Li avatar.asset");
        if (!animator || !animator.GetBoneTransform(HumanBodyBones.LeftToes)
            || !animator.GetBoneTransform(HumanBodyBones.RightToes))
            throw new InvalidOperationException("正式韩立无法读取人形骨架或左右鞋尖。");
        var path = Root + "/Generated/Han Li movement.controller";
        AssetDatabase.DeleteAsset(path);
        var controller = AnimatorController.CreateAnimatorControllerAtPath(path);
        var machine = controller.layers[0].stateMachine;
        using var digest = SHA256.Create();
        foreach (var source in sources)
        {
            var file = $"{Root}/Imports/han-li-{source.name}.fbx";
            var clip = ReadHanLiClip(file, source.sha256, digest);
            var playable = UnityEngine.Object.Instantiate(clip);
            playable.name = source.name;
            var settings = AnimationUtility.GetAnimationClipSettings(playable);
            settings.loopTime = true;
            AnimationUtility.SetAnimationClipSettings(playable, settings);
            AssetDatabase.AddObjectToAsset(playable, path);
            var state = machine.AddState(source.name);
            state.motion = playable;
            if (source.name == "idle")
                machine.defaultState = state;
        }

        display.motionAnimator = animator;
        display.motionController = controller;
        display.motionSources = sources;
        display.motionRig = model.transform;
    }

    internal static AnimationClip ReadHanLiClip(string file, string sha256, SHA256 digest)
    {
        RequireMotionDigest(file, sha256, digest);
        var importer = (ModelImporter)AssetImporter.GetAtPath(file);
        if (importer.animationType != ModelImporterAnimationType.Human)
        {
            importer.animationType = ModelImporterAnimationType.Human;
            importer.optimizeGameObjects = false;
            importer.SaveAndReimport();
        }
        var clip = AssetDatabase.LoadAllAssetsAtPath(file).OfType<AnimationClip>()
            .First(candidate => !candidate.name.StartsWith("__", StringComparison.Ordinal));
        if (!clip.humanMotion)
            throw new InvalidOperationException($"韩立动作未导入为 Unity Humanoid：{file}");
        return clip;
    }

    static void RequireMotionDigest(string file, string sha256, SHA256 digest)
    {
        var actual = BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes(file))).Replace("-", "").ToLowerInvariant();
        if (actual != sha256)
            throw new InvalidOperationException($"韩立素材指纹不符：{file}");
    }

    static void BindHanLiSwordFlight(S4LandmarkCombined combined, SwordFlightInput input)
    {
        if (!combined.hanLiDisplay || !combined.hanLiDisplay.HasMotion)
            throw new InvalidOperationException("御剑需要已绑定走跑的正式韩立。");
        using var digest = SHA256.Create();
        const string sword = "han-li-flight-sword";
        RequireMotionDigest($"{Root}/Imports/{sword}.glb", input.sword, digest);
        combined.swordStance = ReadHanLiClip($"{Root}/Imports/han-li-flight-stance.fbx", input.stance, digest);
        combined.swordStanceSha256 = input.stance;
        combined.flightSwordSha256 = input.sword;
        combined.flightSword = Fixture(Load(sword), combined.transform, Vector3.zero).transform;
        combined.flightSword.gameObject.SetActive(false);
    }
}

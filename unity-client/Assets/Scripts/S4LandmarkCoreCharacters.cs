using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable]
    public sealed class CoreActor
    {
        public GameObject model;
        public Animator animator;
        public string id, title, site, sha256;
    }

    [Serializable]
    sealed class CoreCharacterAudit
    {
        public string id, title, site, sha256;
        public int skins, changedPixels;
        public float movementDegrees;
        public bool pass;
        public List<CoreMotionAudit> phases = new();
    }

    [Serializable]
    sealed class CoreMotionAudit
    {
        public string name, sha256, screenshot;
        public int changedPixels;
        public float movementDegrees;
        public bool pass;
    }

    public S4LandmarkHanLiDisplay.MotionSource[] coreMotionSources =
        Array.Empty<S4LandmarkHanLiDisplay.MotionSource>();
    public CoreActor[] coreActors = Array.Empty<CoreActor>();

    IEnumerable<YieldInstruction> CheckCoreCharacters(Report report, string output)
    {
        var minimumVisiblePixels = Screen.width == 1920 && Screen.height == 1080 ? 20_000 : 600;
        foreach (var actor in coreActors)
        {
            var result = new CoreCharacterAudit { id = actor.id, title = actor.title, site = actor.site, sha256 = actor.sha256 };
            var target = actor.model.transform.position + Vector3.up * .86f;
            var eye = target + new Vector3(2.65f, .8f, -3.2f);
            var animator = actor.animator;
            var mode = animator.cullingMode;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            try
            {
                var joints = Enum.GetValues(typeof(HumanBodyBones)).Cast<HumanBodyBones>()
                    .Where(bone => bone != HumanBodyBones.LastBone)
                    .Select(animator.GetBoneTransform).Where(bone => bone).ToArray();
                result.skins = actor.model.GetComponentsInChildren<SkinnedMeshRenderer>().Length;
                foreach (var source in coreMotionSources)
                {
                    Show(eye, target);
                    var phase = new CoreMotionAudit
                    {
                        name = source.name, sha256 = source.sha256,
                        screenshot = $"{actor.id}-{source.name}.png"
                    };
                    result.phases.Add(phase);
                    var state = Animator.StringToHash("Base Layer." + source.name);
                    animator.Play(state, 0, .13f);
                    animator.Update(0);
                    var before = joints.Select(bone => bone.localRotation).ToArray();
                    var firstFrame = Snapshot(null, null);
                    animator.Play(state, 0, .53f);
                    animator.Update(0);
                    phase.movementDegrees = joints.Select((bone, index) =>
                        Quaternion.Angle(before[index], bone.localRotation)).Max();
                    phase.changedPixels = S4LandmarkTour.PixelDifference(firstFrame, Snapshot(output, phase.screenshot));
                    var played = animator.GetCurrentAnimatorStateInfo(0);
                    phase.pass = played.fullPathHash == state && phase.movementDegrees > .01f
                        && phase.changedPixels > 120;
                    // 各相位的截帧之外，独立保留角色出镜的有无对照。
                    yield return null;
                }

                animator.Play("idle", 0, .5f);
                animator.Update(0);
                result.movementDegrees = result.phases.First().movementDegrees;
                foreach (var instruction in CheckTransitionView(actor.model, output, actor.id, eye, target,
                    pixels => result.changedPixels = pixels))
                    yield return instruction;
                result.pass = result.skins > 0 && result.changedPixels > minimumVisiblePixels &&
                    result.phases.Count == coreMotionSources.Length && result.phases.All(phase => phase.pass);
            }
            finally
            {
                animator.Play("idle", 0, 0);
                animator.Update(0);
                animator.cullingMode = mode;
            }

            report.coreCharacters.Add(result);
        }

        Color32[] Snapshot(string folder, string filename) =>
            S4LandmarkTour.CaptureFrame(cameraView, folder, filename, Screen.width, Screen.height);
    }
}

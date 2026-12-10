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
    }

    public CoreActor[] coreActors = Array.Empty<CoreActor>();

    IEnumerable<YieldInstruction> CheckCoreCharacters(Report report, string output)
    {
        foreach (var actor in coreActors)
        {
            var result = new CoreCharacterAudit { id = actor.id, title = actor.title, site = actor.site, sha256 = actor.sha256 };
            var target = actor.model.transform.position + Vector3.up * .86f;
            Show(target + new Vector3(2.65f, .8f, -3.2f), target);
            var mode = actor.animator.cullingMode;
            actor.animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            actor.animator.Play("idle", 0, .1f);
            actor.animator.Update(0);
            var joints = Enum.GetValues(typeof(HumanBodyBones)).Cast<HumanBodyBones>()
                .Where(bone => bone != HumanBodyBones.LastBone)
                .Select(actor.animator.GetBoneTransform).Where(bone => bone).ToArray();
            var before = joints.Select(bone => bone.localRotation).ToArray();
            actor.animator.Play("idle", 0, .5f);
            actor.animator.Update(0);
            result.movementDegrees = joints.Select((bone, index) => Quaternion.Angle(before[index], bone.localRotation)).Max();
            result.skins = actor.model.GetComponentsInChildren<SkinnedMeshRenderer>().Length;
            foreach (var instruction in CheckTransitionView(actor.model, output, actor.id,
                target + new Vector3(2.65f, .8f, -3.2f), target, pixels => result.changedPixels = pixels))
                yield return instruction;
            actor.animator.cullingMode = mode;
            result.pass = result.skins > 0 && result.changedPixels > 600 && result.movementDegrees > .01f;
            report.coreCharacters.Add(result);
        }
    }
}

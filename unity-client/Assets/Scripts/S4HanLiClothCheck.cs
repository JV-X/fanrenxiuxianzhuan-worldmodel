using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public sealed class S4HanLiClothCheck : MonoBehaviour
{
    static readonly string[] Required = { "walk", "run", "jump", "sword-swing" };
    // 固定在未修正试跑各动作的最深接触点，方便前后看到同一姿态。
    static readonly int[] EvidenceFrames = { 26, 16, 6, 49 };
    const float Step = 1f / 30;

    [Serializable]
    public sealed class Report
    {
        public string mode;
        public string unity;
        public string graphics;
        public string sourceSha256;
        public bool standalone;
        public bool allActionsMeasured;
        public bool passed;
        public string error;
        public S4HanLiClothClearance.Contact rest;
        public List<ActionResult> actions = new();
    }

    [Serializable]
    public sealed class ActionResult
    {
        public string action;
        public string animation;
        public float seconds;
        public int sampledFrames;
        public int overThresholdFrames;
        public int maximumHemInside;
        public int maximumSleeveInside;
        public int maximumCorrectedVertices;
        public float maximumDisplacement;
        public float maxMotionTravel;
        public float maxHemDepth;
        public float maxSleeveDepth;
        public int worstHemFrame;
        public int worstSleeveFrame;
        public string worstHemProxy;
        public string worstSleeveProxy;
        public string worstHemBone;
        public string worstSleeveBone;
        public string evidenceImage;
        public Vector3 worstHemRestLocal;
        public Vector3 worstSleeveRestLocal;
    }

    public S0LabControls lab;
    public S4HanLiClothClearance clearance;
    public string digest;
    public bool corrected;

    IEnumerator Start()
    {
        var arguments = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(arguments, "-s4HanLiPlayerReport");
        if (index < 0 || index + 1 >= arguments.Length)
            yield break;
        yield return null;
        var report = Measure();
        File.WriteAllText(arguments[index + 1], JsonUtility.ToJson(report, true));
        Application.Quit(report.passed && report.standalone && report.graphics == "Metal" ? 0 : 1);
    }

    public Report Measure(Func<string, int, Transform, string> capture = null)
    {
        var report = new Report
        {
            mode = corrected ? "fixed" : "baseline", unity = Application.unityVersion,
            graphics = SystemInfo.graphicsDeviceType.ToString(), sourceSha256 = digest,
            standalone = !Application.isEditor
        };
        var scratch = new Mesh();
        try
        {
            report.rest = clearance.Measure(scratch);
            for (var actionIndex = 0; actionIndex < Required.Length; actionIndex++)
            {
                var action = Required[actionIndex];
                var index = Array.FindIndex(lab.motionSources, source => Path.GetFileNameWithoutExtension(source) == action);
                if (index < 0)
                    throw new InvalidOperationException($"韩立验收缺少 Mixamo 动作 {action}。");
                report.actions.Add(MeasureClip(action, lab.motions[index], scratch, EvidenceFrames[actionIndex], capture));
            }
            report.allActionsMeasured = report.actions.Count == Required.Length &&
                report.actions.All(action => action.sampledFrames >= 15 && action.maxMotionTravel > .05f);
            report.passed = report.allActionsMeasured && report.actions.All(action => action.overThresholdFrames == 0);
        }
        catch (Exception error)
        {
            report.error = error.ToString();
        }
        finally
        {
            if (Application.isPlaying)
                Destroy(scratch);
            else
                DestroyImmediate(scratch);
        }
        return report;
    }

    ActionResult MeasureClip(string action, AnimationClip clip, Mesh scratch, int evidenceFrame,
        Func<string, int, Transform, string> capture)
    {
        var actor = lab.hanLi;
        var body = lab.hanLiAnimator;
        var leftHand = body.GetBoneTransform(HumanBodyBones.LeftHand);
        var rightKnee = body.GetBoneTransform(HumanBodyBones.RightLowerLeg);
        var parts = body.GetComponentsInChildren<Transform>();
        var pose = parts.Select(part => (part.localPosition, part.localRotation, part.localScale)).ToArray();
        var (position, rotation) = (actor.position, actor.rotation);
        var savedRootMotion = body.applyRootMotion;
        var grounded = S0FootGrounding.IsGroundMovementClip(action);
        var jump = S0FootGrounding.IsJumpClip(action);
        var grounding = grounded ? S0FootGrounding.Prepare(actor, body, lab.groundFloor) : null;
        if (grounded && grounding == null)
            throw new InvalidOperationException($"未建立 {action} 的原韩立鞋底接地。");
        var graph = PlayableGraph.Create($"韩立宽袍 {action}");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var playable = AnimationClipPlayable.Create(graph, clip);
        AnimationPlayableOutput.Create(graph, clip.name, body).SetSourcePlayable(playable);
        body.applyRootMotion = jump;
        body.Rebind();
        var result = new ActionResult { action = action, animation = clip.name, seconds = clip.length };
        graph.Play();
        try
        {
            var count = Mathf.CeilToInt(clip.length / Step) + 1;
            var previous = 0f;
            Vector3 firstHand = default, firstKnee = default;
            for (var frame = 0; frame < count; frame++)
            {
                var seconds = clip.length * frame / (count - 1f);
                var delta = seconds - previous;
                if (jump)
                    graph.Evaluate(delta);
                else
                {
                    playable.SetTime(seconds);
                    graph.Evaluate(0f);
                }
                grounding?.Apply(Mathf.Max(delta, Step), jump);
                clearance.Correct();
                var current = clearance.Measure(scratch);
                result.sampledFrames++;
                result.overThresholdFrames += S4HanLiClothClearance.OverThreshold(current) ? 1 : 0;
                result.maximumHemInside = Mathf.Max(result.maximumHemInside, current.hemInside);
                result.maximumSleeveInside = Mathf.Max(result.maximumSleeveInside, current.sleeveInside);
                result.maximumCorrectedVertices = Mathf.Max(result.maximumCorrectedVertices, clearance.CorrectedVertices);
                result.maximumDisplacement = Mathf.Max(result.maximumDisplacement, clearance.MaxDisplacement);
                if (current.maxHemDepth > result.maxHemDepth)
                {
                    (result.maxHemDepth, result.worstHemFrame, result.worstHemProxy) = (current.maxHemDepth, frame, current.hemProxy);
                    (result.worstHemRestLocal, result.worstHemBone) = clearance.Identify(current.hemIndex);
                }
                if (current.maxSleeveDepth > result.maxSleeveDepth)
                {
                    (result.maxSleeveDepth, result.worstSleeveFrame, result.worstSleeveProxy) =
                        (current.maxSleeveDepth, frame, current.sleeveProxy);
                    (result.worstSleeveRestLocal, result.worstSleeveBone) = clearance.Identify(current.sleeveIndex);
                }
                if (frame == 0)
                    (firstHand, firstKnee) = (leftHand.position - actor.position, rightKnee.position - actor.position);
                result.maxMotionTravel = Mathf.Max(result.maxMotionTravel,
                    Vector3.Distance(firstHand, leftHand.position - actor.position),
                    Vector3.Distance(firstKnee, rightKnee.position - actor.position));
                if (frame == Mathf.Min(evidenceFrame, count - 1) && capture != null)
                    result.evidenceImage = capture(action, frame, actor);
                previous = seconds;
            }
        }
        finally
        {
            graph.Destroy();
            grounding?.Restore();
            clearance.RestoreMesh();
            body.applyRootMotion = savedRootMotion;
            actor.SetPositionAndRotation(position, rotation);
            for (var index = 0; index < parts.Length; index++)
            {
                parts[index].SetLocalPositionAndRotation(pose[index].localPosition, pose[index].localRotation);
                parts[index].localScale = pose[index].localScale;
            }
        }
        return result;
    }
}

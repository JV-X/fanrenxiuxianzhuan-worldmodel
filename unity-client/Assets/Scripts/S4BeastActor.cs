using System;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public sealed class S4BeastActor : MonoBehaviour
{
    [Serializable]
    public sealed class Foot
    {
        public string[] chain;
        public Vector3 tipUnity;
        [NonSerialized] public Transform[] bones;
        [NonSerialized] public Vector3 localTip;
    }

    public string id;
    public string displayName;
    public string modelSha256;
    public int expectedBones;
    public string[] motionIds;
    public string[] motionLabels;
    public GameObject model;
    public Animator animator;
    public AnimationClip[] clips;
    public TextAsset dragonContract;
    public Foot[] feet;
    public S4BeastAura.Anchor[] aura;

    public SkinnedMeshRenderer[] Skins { get; private set; }
    public Transform[] Bones { get; private set; }
    public bool FootIkEnabled { get; set; }
    public string MainBoneName { get; set; }
    public bool AutomaticMotionPlayback { get; set; } = true;
    public float MotionTime { get; private set; }
    public float MotionLength { get; private set; }
    public Transform MainBone { get; private set; }
    public int FootCorrections { get; private set; }
    public float MaxIkShift { get; private set; }

    PlayableGraph graph;
    AnimationClipPlayable playable;
    S0MoJiaoMotion dragon;
    float[] motionErrors;
    bool initialized;
    int motionIndex = -1;

    public void Initialize()
    {
        if (initialized)
            return;
        Skins = model.GetComponentsInChildren<SkinnedMeshRenderer>().Where(skin => skin.sharedMesh).ToArray();
        foreach (var skin in Skins)
            skin.updateWhenOffscreen = true;
        Bones = Skins.SelectMany(skin => skin.bones).Where(bone => bone).Distinct().ToArray();
        if (Bones.Length != expectedBones)
            throw new InvalidOperationException($"{id} 骨骼计数 {Bones.Length} != {expectedBones}");
        var names = Bones.ToLookup(bone => bone.name);
        var main = string.IsNullOrEmpty(MainBoneName) ? (id == "mo-jiao" ? "Spine_13" : "Trunk") : MainBoneName;
        MainBone = names[main].Single();
        foreach (var foot in feet)
        {
            foot.bones = foot.chain.Select(name => names[name].Single()).ToArray();
            foot.localTip = foot.bones[2].InverseTransformPoint(transform.TransformPoint(foot.tipUnity));
        }
        initialized = true;
    }

    public void Play(int index)
    {
        Initialize();
        if (graph.IsValid())
            graph.Destroy();
        motionIndex = index;
        MotionTime = 0f;
        FootCorrections = 0;
        MaxIkShift = 0f;
        if (dragonContract)
        {
            if (dragon == null)
                PrepareDragon();
            MotionLength = S0MoJiaoMotion.LoopSeconds;
            dragon.Apply(dragon.Poses[index], 0f);
            return;
        }
        MotionLength = clips[index].length;
        animator.enabled = true;
        graph = PlayableGraph.Create($"{id} {motionIds[index]}");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        playable = AnimationClipPlayable.Create(graph, clips[index]);
        playable.SetSpeed(0);
        var output = AnimationPlayableOutput.Create(graph, "Beast rig", animator);
        output.SetSourcePlayable(playable);
        graph.Play();
        graph.Evaluate(0);
    }

    public void SampleEmbedded(float seconds)
    {
        if (!graph.IsValid() || dragonContract)
            throw new InvalidOperationException("当前妖兽尚未播放 GLB 动作。");
        MotionTime = Mathf.Clamp(seconds, 0f, MotionLength);
        playable.SetTime(MotionTime);
        graph.Evaluate(0);
    }

    void PrepareDragon()
    {
        var status = S0MoJiaoMotion.Prepare(model.transform, dragonContract, out dragon);
        if (status != "READY" || !S0MoJiaoMotion.MatchesBlender(dragon.RestError()))
            throw new InvalidOperationException($"墨蛟动作合同或骨骼地标异常：{status}");
        motionErrors = dragon.Poses.Select(pose =>
        {
            dragon.Apply(pose, 1f);
            return dragon.PoseError(pose);
        }).ToArray();
        dragon.Restore();
    }

    public void Freeze()
    {
        motionIndex = -1;
        if (graph.IsValid())
            graph.Destroy();
        if (animator)
            animator.enabled = false;
        FootIkEnabled = false;
    }

    public void ResetForPlacement()
    {
        Freeze();
        dragon?.Restore();
        dragon = null;
    }

    public float BlenderError(int index) => motionErrors != null ? motionErrors[index] : -1f;

    void Update()
    {
        if (motionIndex < 0 || !AutomaticMotionPlayback)
            return;
        MotionTime += Time.deltaTime;
        if (dragon != null)
            dragon.Apply(dragon.Poses[motionIndex], S0MoJiaoMotion.Amplitude(MotionTime));
        else
        {
            playable.SetTime(Mathf.Repeat(MotionTime, MotionLength));
            graph.Evaluate(0);
        }
    }

    void LateUpdate()
    {
        if (!FootIkEnabled)
            return;
        foreach (var foot in feet)
        {
            var tip = Toe(foot);
            var upper = foot.bones[0];
            var middle = foot.bones[1];
            var lower = foot.bones[2];
            var maxLift = .36f;
            if (feet.Length == 8)
            {
                var legSpan = Vector3.Distance(upper.position, middle.position) +
                    Vector3.Distance(middle.position, lower.position);
                maxLift = Mathf.Clamp(legSpan * .48f, .36f, .84f);
            }
            var rayOrigin = tip + Vector3.up * (maxLift + .12f);
            if (!Physics.Raycast(rayOrigin, Vector3.down, out var ground, maxLift + .59f, 1 << S4BeastTrial.FloorLayer))
                continue;
            var gap = tip.y - ground.point.y;
            // 保留明显离地的摆动脚，只修正接近坡面的脚。
            if (gap > .16f)
                continue;
            var correction = Mathf.Clamp(.015f - gap, -.18f, maxLift);
            if (Mathf.Abs(correction) < .005f)
                continue;
            Solve(upper, middle, lower, lower.position + Vector3.up * correction);
            MaxIkShift = Mathf.Max(MaxIkShift, Vector3.Distance(tip, Toe(foot)));
            FootCorrections++;
        }
    }

    public static Vector3 Toe(Foot foot) => foot.bones[2].TransformPoint(foot.localTip);

    static void Solve(Transform upper, Transform mid, Transform ankle, Vector3 target)
    {
        var a = upper.position;
        var b = mid.position;
        var c = ankle.position;
        var reach = target - a;
        var axis = reach.normalized;
        var first = Vector3.Distance(a, b);
        var second = Vector3.Distance(b, c);
        var length = Mathf.Clamp(reach.magnitude, Mathf.Abs(first - second) + .001f, first + second - .001f);
        var bend = Vector3.ProjectOnPlane(b - a, axis).normalized;
        if (bend.sqrMagnitude < .01f)
            return;
        var along = (first * first + length * length - second * second) / (2f * length);
        var away = Mathf.Sqrt(Mathf.Max(0f, first * first - along * along));
        var elbow = a + axis * along + bend * away;
        var orientation = ankle.rotation;
        upper.rotation = Quaternion.FromToRotation(b - a, elbow - a) * upper.rotation;
        mid.rotation = Quaternion.FromToRotation(ankle.position - mid.position, a + axis * length - mid.position) * mid.rotation;
        ankle.rotation = orientation;
    }

    public Vector3[] SampleSkin(Mesh scratch, int stride)
    {
        return Skins.SelectMany(skin =>
        {
            skin.BakeMesh(scratch);
            var vertices = scratch.vertices;
            return vertices.Where((_, index) => index % stride == 0).Select(skin.transform.TransformPoint).ToArray();
        }).ToArray();
    }

    void OnDestroy()
    {
        if (graph.IsValid())
            graph.Destroy();
    }
}

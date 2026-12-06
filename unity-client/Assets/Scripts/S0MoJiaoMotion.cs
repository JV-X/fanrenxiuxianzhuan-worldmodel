using System;
using System.Linq;
using UnityEngine;

public sealed class S0MoJiaoMotion
{
    public const int ChainLength = 24;
    public const float LoopSeconds = 2f;

    [Serializable]
    public sealed class DriverContract
    {
        public int schema;
        public string model_sha256;
        public string[] chain_bones;
        public string anchor_bone;
        public Landmarks rest_landmarks_blender_m;
        public Pose[] poses;
    }

    [Serializable]
    public sealed class Pose
    {
        public string name;
        public Rotation[] rotations;
        public Landmarks landmarks_blender_m;
    }

    [Serializable]
    public sealed class Rotation
    {
        public string bone;
        public Vector3 axis_blender_world;
        public float degrees;
    }

    [Serializable]
    public sealed class Landmarks
    {
        public Vector3 tail_joint;
        public Vector3 anchor_joint;
        public Vector3 head_joint;
    }

    readonly Transform[] chain;
    readonly Vector3[] restLocalPositions;
    readonly Quaternion[] restLocalRotations;
    readonly Quaternion[] restWorldRotations;
    readonly Vector3[] neutralLandmarks;
    readonly Quaternion neutralAnchorRotation;
    readonly DriverContract contract;
    readonly int anchorIndex = ChainLength / 2;

    public Pose[] Poses => contract.poses;
    public Vector3[] JointPositions => new[] { chain[0].position, chain[anchorIndex].position, chain[^1].position };

    S0MoJiaoMotion(Transform[] bones, DriverContract data)
    {
        chain = bones;
        contract = data;
        restLocalPositions = chain.Select(bone => bone.localPosition).ToArray();
        restLocalRotations = chain.Select(bone => bone.localRotation).ToArray();
        restWorldRotations = chain.Select(bone => bone.rotation).ToArray();
        neutralLandmarks = JointPositions;
        neutralAnchorRotation = chain[anchorIndex].rotation;
    }

    public static string Prepare(Transform actor, TextAsset contractAsset, out S0MoJiaoMotion motion)
    {
        motion = null;
        if (!actor)
            return "ACTOR_MISSING";
        var available = actor.GetComponentsInChildren<SkinnedMeshRenderer>()
            .Where(skin => skin.sharedMesh).SelectMany(skin => skin.bones)
            .Where(bone => bone).Distinct().ToLookup(bone => bone.name);
        var required = Enumerable.Range(1, ChainLength).Select(index => $"Spine_{index:00}").ToArray();
        if (required.Any(name => available[name].Count() != 1))
            return "CHAIN_MISSING";
        var chain = required.Select(name => available[name].Single()).ToArray();
        if (Enumerable.Range(1, ChainLength - 1).Any(index => chain[index].parent != chain[index - 1]))
            return "CHAIN_NOT_CONNECTED";
        if (!contractAsset)
            return "CONTRACT_MISSING";

        DriverContract data;
        try
        {
            data = JsonUtility.FromJson<DriverContract>(contractAsset.text);
        }
        catch (ArgumentException)
        {
            return "CONTRACT_INVALID";
        }
        if (data == null || data.schema != 1 || data.chain_bones == null || !data.chain_bones.SequenceEqual(required) ||
            data.anchor_bone != required[ChainLength / 2] || !ValidLandmarks(data.rest_landmarks_blender_m) ||
            data.poses == null || !data.poses.Select(pose => pose?.name).OrderBy(name => name, StringComparer.Ordinal)
                .SequenceEqual(new[] { "coil", "head-up-tail-sweep" }) ||
            data.poses.Any(pose => !ValidLandmarks(pose.landmarks_blender_m) || pose.rotations == null ||
                pose.rotations.Length == 0 || pose.rotations.Any(turn => !ValidRotation(turn, required)) ||
                pose.rotations.Select(turn => turn.bone).Distinct().Count() != pose.rotations.Length))
            return "CONTRACT_INVALID";

        motion = new S0MoJiaoMotion(chain, data);
        return "READY";
    }

    public static bool MatchesBlender(float landmarkErrorM)
    {
        // 导出骨骼与引擎浮点误差的对齐容差，独立于成品画面验收。
        return landmarkErrorM <= .002f;
    }

    public float RestError()
    {
        return LandmarkError(contract.rest_landmarks_blender_m);
    }

    public float PoseError(Pose pose)
    {
        return LandmarkError(pose.landmarks_blender_m);
    }

    public static float Amplitude(float elapsedSeconds)
    {
        var phase = Mathf.Repeat(elapsedSeconds, LoopSeconds) / LoopSeconds;
        return .5f - .5f * Mathf.Cos(phase * (2 * Mathf.PI));
    }

    public void Apply(Pose pose, float amplitude)
    {
        Restore();
        foreach (var turn in pose.rotations)
        {
            var index = Array.IndexOf(contract.chain_bones, turn.bone);
            var axis = turn.axis_blender_world;
            // 位置从 Blender 到 Unity 是 (-x, z, -y)。旋转轴是轴向量，镜像时还要取反。
            var unityAxis = new Vector3(axis.x, -axis.z, axis.y);
            var localAxis = Quaternion.Inverse(restWorldRotations[index]) * unityAxis;
            chain[index].localRotation = restLocalRotations[index] * Quaternion.AngleAxis(turn.degrees * amplitude, localAxis);
        }

        var anchor = chain[anchorIndex];
        var adjust = neutralAnchorRotation * Quaternion.Inverse(anchor.rotation);
        var root = chain[0];
        root.SetPositionAndRotation(neutralLandmarks[1] + adjust * (root.position - anchor.position), adjust * root.rotation);
    }

    public void Restore()
    {
        for (var index = 0; index < chain.Length; index++)
            chain[index].SetLocalPositionAndRotation(restLocalPositions[index], restLocalRotations[index]);
    }

    float LandmarkError(Landmarks expected)
    {
        var actual = JointPositions;
        var tail = ToUnity(expected.tail_joint - expected.anchor_joint);
        var head = ToUnity(expected.head_joint - expected.anchor_joint);
        return Mathf.Max(Vector3.Distance(actual[0] - actual[1], tail),
            Vector3.Distance(actual[2] - actual[1], head), Vector3.Distance(actual[1], neutralLandmarks[1]));
    }

    static Vector3 ToUnity(Vector3 blender) => new Vector3(-blender.x, blender.z, -blender.y);

    static bool ValidLandmarks(Landmarks points)
    {
        return points != null && IsFinite(points.tail_joint) && IsFinite(points.anchor_joint) && IsFinite(points.head_joint) &&
            (points.tail_joint - points.anchor_joint).sqrMagnitude > .0001f &&
            (points.head_joint - points.anchor_joint).sqrMagnitude > .0001f;
    }

    static bool ValidRotation(Rotation turn, string[] required)
    {
        return turn != null && required.Contains(turn.bone) && IsFinite(turn.axis_blender_world) &&
            turn.axis_blender_world.sqrMagnitude > .0001f && float.IsFinite(turn.degrees) && Mathf.Abs(turn.degrees) > .0001f;
    }

    static bool IsFinite(Vector3 point) => float.IsFinite(point.x) && float.IsFinite(point.y) && float.IsFinite(point.z);
}

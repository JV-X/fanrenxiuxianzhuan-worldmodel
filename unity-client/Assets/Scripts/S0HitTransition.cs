using System;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public sealed class S0HitTransition : IDisposable
{
    public const float HandoffFraction = .47f;
    const float VelocityWindow = 1f / 30f;
    const float MaximumLinearSpeed = 4f;
    const float MaximumAngularSpeed = 9f;

    public struct Handoff
    {
        public int bones;
        public float positionJumpMetres;
        public float rotationJumpDegrees;
        public float maximumInheritedSpeed;
    }

    readonly Transform actor;
    readonly Transform[] bones;
    readonly (Vector3 position, Quaternion rotation, Vector3 scale)[] originalPose;
    readonly AnimationClip clip;
    readonly float handoffSeconds;
    PlayableGraph graph;
    AnimationClipPlayable playable;

    public float HandoffSeconds => handoffSeconds;

    S0HitTransition(Transform model, Animator animator, AnimationClip source, float? customHandoffSeconds)
    {
        actor = model;
        clip = source;
        handoffSeconds = customHandoffSeconds.HasValue
            ? Mathf.Clamp(customHandoffSeconds.Value, .12f, Mathf.Max(.12f, source.length * .85f))
            : source.length * HandoffFraction;
        bones = animator.GetComponentsInChildren<Transform>();
        originalPose = ReadLocalPose();
        graph = PlayableGraph.Create("S0 受击动画接管");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        playable = AnimationClipPlayable.Create(graph, source);
        var output = AnimationPlayableOutput.Create(graph, source.name, animator);
        output.SetSourcePlayable(playable);
        graph.Play();
        Sample(0);
    }

    public static S0HitTransition Create(Transform actor, Animator animator, AnimationClip clip, float? customHandoffSeconds = null)
    {
        return actor && animator && animator.avatar && animator.avatar.isHuman && animator.avatar.isValid &&
            clip && clip.humanMotion && clip.length > .08f ? new S0HitTransition(actor, animator, clip, customHandoffSeconds) : null;
    }

    public void Sample(float seconds)
    {
        playable.SetTime(Mathf.Clamp(seconds, 0, HandoffSeconds));
        graph.Evaluate(0);
    }

    public S0Ragdoll Transfer(out Handoff evidence)
    {
        evidence = new Handoff();
        Sample(HandoffSeconds - VelocityWindow);
        var previous = bones.ToDictionary(bone => bone, bone => (bone.position, bone.rotation));
        Sample(HandoffSeconds);
        var final = bones.ToDictionary(bone => bone, bone => (bone.position, bone.rotation));
        var finalLocal = ReadLocalPose();
        graph.Destroy();
        WriteLocalPose(finalLocal);
        var ragdoll = S0Ragdoll.Create(actor, false);
        if (ragdoll == null)
            return null;

        Physics.SyncTransforms();
        evidence.bones = ragdoll.bodies.Length;
        foreach (var body in ragdoll.bodies)
        {
            if (!final.TryGetValue(body.transform, out var end) || !previous.TryGetValue(body.transform, out var start))
                continue;
            evidence.positionJumpMetres = Mathf.Max(evidence.positionJumpMetres, Vector3.Distance(end.position, body.position));
            evidence.rotationJumpDegrees = Mathf.Max(evidence.rotationJumpDegrees, Quaternion.Angle(end.rotation, body.rotation));
            var velocity = Vector3.ClampMagnitude((end.position - start.position) / VelocityWindow, MaximumLinearSpeed);
            var change = end.rotation * Quaternion.Inverse(start.rotation);
            change.ToAngleAxis(out var angle, out var axis);
            if (angle > 180f)
                angle -= 360f;
            body.linearVelocity = velocity;
            body.angularVelocity = Mathf.Abs(angle) < .0001f ? Vector3.zero
                : Vector3.ClampMagnitude(axis * (angle * Mathf.Deg2Rad / VelocityWindow), MaximumAngularSpeed);
            evidence.maximumInheritedSpeed = Mathf.Max(evidence.maximumInheritedSpeed, velocity.magnitude);
        }
        return ragdoll;
    }

    (Vector3, Quaternion, Vector3)[] ReadLocalPose() =>
        bones.Select(bone => (bone.localPosition, bone.localRotation, bone.localScale)).ToArray();

    void WriteLocalPose((Vector3 position, Quaternion rotation, Vector3 scale)[] pose)
    {
        for (var i = 0; i < bones.Length; i++)
        {
            bones[i].SetLocalPositionAndRotation(pose[i].position, pose[i].rotation);
            bones[i].localScale = pose[i].scale;
        }
    }

    public void Dispose()
    {
        if (graph.IsValid())
            graph.Destroy();
        WriteLocalPose(originalPose);
    }
}

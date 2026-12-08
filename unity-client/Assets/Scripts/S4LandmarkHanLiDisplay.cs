using System;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public sealed class S4LandmarkHanLiDisplay : MonoBehaviour
{
    [Serializable]
    public sealed class MotionSource
    {
        public string name, sha256;
    }

    public SkinnedMeshRenderer skin;
    public string sha256;
    public Animator motionAnimator;
    public RuntimeAnimatorController motionController;
    public MotionSource[] motionSources;
    public Transform motionRig;
    public bool HasMotion => motionAnimator && motionController;
    public bool OnSword { get; private set; }
    public const float WalkMetersPerSecond = 2.8f;
    public const float RunMetersPerSecond = 5.5f;

    static readonly int Idle = Animator.StringToHash("Base Layer.idle");
    static readonly int Walk = Animator.StringToHash("Base Layer.walk");
    static readonly int Run = Animator.StringToHash("Base Layer.run");
    PlayableGraph graph;
    AnimatorControllerPlayable controller;
    int requestedState;
    S4LandmarkHanLiFeet feet;
    public int PlantedFeet => feet?.PlantedFeet ?? 0;
    public float PlantAnchorDrift => feet?.PlantAnchorDrift ?? 0f;

    public string CurrentMotion
    {
        get
        {
            if (!graph.IsValid()) return "";
            var state = controller.GetCurrentAnimatorStateInfo(0).fullPathHash;
            return state == Run ? "run" : state == Walk ? "walk" : state == Idle ? "idle" : "";
        }
    }

    public float MotionTime => graph.IsValid() ? controller.GetCurrentAnimatorStateInfo(0).normalizedTime : 0;

    public void Face(Vector3 direction)
    {
        direction.y = 0;
        if (direction.sqrMagnitude > .01f)
            transform.rotation = Quaternion.LookRotation(direction, Vector3.up);
    }

    public void AdvanceMotion(float speed, float dt)
    {
        if (!HasMotion || OnSword)
            return;
        if (!graph.IsValid())
            InitializeMotion();
        feet.Restore(false);
        var next = speed < .25f ? Idle : speed > 3.8f ? Run : Walk;
        if (requestedState != next)
        {
            controller.CrossFadeInFixedTime(next, .13f);
            requestedState = next;
        }
        // 步频视实际路线速度调整，自动巡游保留原加速档。
        var pace = next == Idle ? 1f : Mathf.Clamp(speed / (next == Walk ? 1.65f : 4.7f), .75f, 1.9f);
        graph.Evaluate(dt * pace);
        feet.Place(speed);
    }

    public void ResetMotion()
    {
        if (!HasMotion || OnSword)
            return;
        if (!graph.IsValid())
            InitializeMotion();
        feet.Restore(true);
        controller.PlayInFixedTime(Idle, 0, 0);
        requestedState = Idle;
        graph.Evaluate(0);
        feet.Place(0f);
    }

    public void SetOnSword(bool value)
    {
        if (value == OnSword)
            return;
        OnSword = value;
        if (value)
        {
            feet.Restore(true);
            graph.Stop();
        }
        else
        {
            graph.Play();
            ResetMotion();
        }
    }

    void InitializeMotion()
    {
        feet = new S4LandmarkHanLiFeet(motionRig, skin, motionAnimator);
        graph = PlayableGraph.Create("Han Li locomotion");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        controller = AnimatorControllerPlayable.Create(graph, motionController);
        var output = AnimationPlayableOutput.Create(graph, "Han Li Humanoid pose", motionAnimator);
        output.SetSourcePlayable(controller);
        graph.Play();
    }

    void OnDestroy()
    {
        if (graph.IsValid())
            graph.Destroy();
    }
}

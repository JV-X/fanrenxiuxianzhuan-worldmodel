using System.Collections;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.InputSystem;
using UnityEngine.Playables;

public sealed class S0LabControls : MonoBehaviour
{
    public Camera[] cameras;
    public CharacterController stairProbe;
    public Transform hanLi;
    public Transform moJiao;
    public Transform flyingSword;
    public TextAsset moJiaoMotionContract;
    public Animator hanLiAnimator;
    public AnimationClip[] motions;
    public string[] motionSources;
    public AnimationClip swordStandingClip;
    public AnimationClip hitReactionClip;
    public Transform slopeAnchor;
    public Transform hitReactionAnchor;
    public Transform dragonSlopeAnchor;
    public Transform waterAnchor;
    public Collider groundFloor;
    public int swordViewIndex = -1;
    public int flightViewIndex = -1;
    public int dragonSlopeViewIndex = 6;

    Vector3 probeStart;
    Vector3 hanLiStart;
    Vector3 moJiaoStart;
    Quaternion hanLiRotation;
    Quaternion moJiaoRotation;
    PlayableGraph graph;
    int nextMotion;
    S0FootGrounding footGrounding;
    bool currentMotionGrounded;
    bool currentMotionIsJump;
    S0Ragdoll ragdoll;
    S0MoJiaoMotion dragonMotion;
    int nextDragonPose;
    S0MoJiaoMotion.Pose dragonPose;
    float dragonStart;
    S0SwordFlight flight;
    float flightHeading;
    float flightTurnStart;
    bool flightTurning;
    S0HanLiWind wind;
    float windStarted;
    S0HitTransition hitReaction;
    float hitStarted;
    bool hitPlaying;

    void Start()
    {
        probeStart = stairProbe.transform.position;
        if (hanLi)
            (hanLiStart, hanLiRotation) = (hanLi.position, hanLi.rotation);
        if (moJiao)
            (moJiaoStart, moJiaoRotation) = (moJiao.position, moJiao.rotation);
        SelectView(0);
    }

    public void SelectView(int index)
    {
        for (var i = 0; i < cameras.Length; i++)
            cameras[i].enabled = i == index;
    }

    void Update()
    {
        if (dragonPose != null)
            dragonMotion.Apply(dragonPose, S0MoJiaoMotion.Amplitude(Time.time - dragonStart));
        if (flightTurning && flight != null)
        {
            var elapsed = Time.time - flightTurnStart;
            flight.SetHeading(flightHeading + S0SwordFlight.TurnHeading(elapsed));
            if (elapsed >= S0SwordFlight.TurnSeconds)
            {
                flightHeading += S0SwordFlight.TurnDegrees;
                flightTurning = false;
            }
        }
        if (hitPlaying)
        {
            var elapsed = Time.time - hitStarted;
            if (elapsed < hitReaction.HandoffSeconds)
                hitReaction.Sample(elapsed);
            else
            {
                ragdoll = hitReaction.Transfer(out var handoff);
                hitPlaying = false;
                Debug.Log($"受击接管：{handoff.bones} 节，最大位置跳变 {handoff.positionJumpMetres:F4} 米。");
            }
        }
        var keyboard = Keyboard.current;
        if (keyboard == null)
            return;

        var keys = new[] { keyboard.digit1Key, keyboard.digit2Key, keyboard.digit3Key,
            keyboard.digit4Key, keyboard.digit5Key, keyboard.digit6Key, keyboard.digit7Key,
            keyboard.digit8Key, keyboard.digit9Key, keyboard.digit0Key };
        for (var i = 0; i < Mathf.Min(keys.Length, cameras.Length); i++)
            if (keys[i].wasPressedThisFrame)
                SelectView(i);
        if (keyboard.fKey.wasPressedThisFrame && swordViewIndex >= 0)
            SelectView(swordViewIndex);
        if (keyboard.gKey.wasPressedThisFrame)
            PlayDragonMotion();
        if (keyboard.hKey.wasPressedThisFrame)
            StartSwordFlight();
        if (keyboard.jKey.wasPressedThisFrame)
            TurnSwordFlight();
        if (keyboard.kKey.wasPressedThisFrame)
            ToggleHanLiWind();

        var input = new Vector3(
            (keyboard.dKey.isPressed ? 1 : 0) - (keyboard.aKey.isPressed ? 1 : 0),
            0, (keyboard.wKey.isPressed ? 1 : 0) - (keyboard.sKey.isPressed ? 1 : 0));
        stairProbe.Move((input.normalized * 2.2f + Vector3.down * 2f) * Time.deltaTime);

        if (keyboard.tabKey.wasPressedThisFrame)
            PlayNextMotion();
        if (keyboard.rKey.wasPressedThisFrame)
            StartCoroutine(StartHitReaction());
        if (keyboard.tKey.wasPressedThisFrame)
            StartCoroutine(DropOn(moJiao, dragonSlopeAnchor, true, dragonSlopeViewIndex));
        if (keyboard.yKey.wasPressedThisFrame)
            StartCoroutine(DropOn(moJiao, waterAnchor, true, 7));
        if (keyboard.escapeKey.wasPressedThisFrame)
            ResetActors();
    }

    public void PlayNextMotion()
    {
        if (ragdoll != null || flight != null || hitReaction != null)
            ResetActors();
        if (!hanLiAnimator || !hanLiAnimator.avatar || !hanLiAnimator.avatar.isHuman || motions.Length == 0)
        {
            Debug.Log("未找到同时可用的韩立 Humanoid Avatar 与人形动作。");
            return;
        }
        if (graph.IsValid())
            graph.Destroy();

        var motionIndex = nextMotion++ % motions.Length;
        var clip = motions[motionIndex];
        var motionLabel = motionSources != null && motionIndex < motionSources.Length && !string.IsNullOrEmpty(motionSources[motionIndex])
            ? motionSources[motionIndex] : clip.name;
        currentMotionGrounded = S0FootGrounding.IsGroundMovementClip(motionLabel) || S0FootGrounding.IsGroundMovementClip(clip.name);
        currentMotionIsJump = S0FootGrounding.IsJumpClip(motionLabel) || S0FootGrounding.IsJumpClip(clip.name);
        hanLiAnimator.applyRootMotion = currentMotionIsJump;
        footGrounding ??= S0FootGrounding.Prepare(hanLi, hanLiAnimator, groundFloor);
        footGrounding?.Restore();
        graph = PlayableGraph.Create("S0 Humanoid 动作");
        var animation = AnimationClipPlayable.Create(graph, clip);
        var output = AnimationPlayableOutput.Create(graph, clip.name, hanLiAnimator);
        output.SetSourcePlayable(animation);
        graph.Play();
        SelectView(1);
        Debug.Log($"正在播放 {motionLabel}" + (currentMotionGrounded ? "（已启用双腿 IK 接地）" : ""));
    }

    public void PlayDragonMotion()
    {
        if (ragdoll != null)
            ResetActors();
        if (dragonMotion == null)
        {
            var status = S0MoJiaoMotion.Prepare(moJiao, moJiaoMotionContract, out dragonMotion);
            if (status != "READY")
            {
                Debug.Log($"墨蛟连续动作不可播放。{status}");
                return;
            }
            if (!S0MoJiaoMotion.MatchesBlender(dragonMotion.RestError()))
            {
                dragonMotion = null;
                Debug.Log("墨蛟静止关节位置与已验收的导出记录不一致。");
                return;
            }
        }
        dragonPose = dragonMotion.Poses[nextDragonPose++ % dragonMotion.Poses.Length];
        dragonStart = Time.time;
        SelectView(3);
        Debug.Log($"正在循环播放墨蛟动作 {dragonPose.name}");
    }

    public void StartSwordFlight()
    {
        ResetActors();
        if (flightViewIndex < 0)
            return;
        flight = S0SwordFlight.Create(hanLi, flyingSword, hanLiAnimator, swordStandingClip);
        if (flight == null)
        {
            Debug.Log("缺少可用的韩立骨架或飞剑网格，御剑试验不可用。");
            return;
        }
        flightHeading = 0;
        var camera = cameras[flightViewIndex];
        camera.transform.position = flight.ViewTarget + new Vector3(2.65f, 1.55f, -3.2f);
        camera.transform.LookAt(flight.ViewTarget);
        SelectView(flightViewIndex);
        Debug.Log(flight.StandPoseSupplied ? "正在用御剑站姿交互核验。" : "当前用 A 形休止姿态诊断，待交付正式站姿。");
    }

    public void TurnSwordFlight()
    {
        if (flight == null || flightTurning)
            return;
        flightTurnStart = Time.time;
        flightTurning = true;
    }

    public void ToggleHanLiWind()
    {
        if (wind != null)
        {
            wind.Restore();
            wind = null;
            return;
        }
        if (hitReaction != null || ragdoll != null)
            return;
        wind = S0HanLiWind.Prepare(hanLi, out var missing);
        if (wind == null)
        {
            Debug.Log($"韩立阵风缺少可用副骨：{string.Join("、", missing)}");
            return;
        }
        windStarted = Time.time;
        SelectView(flight == null ? 1 : flightViewIndex);
    }

    void LateUpdate()
    {
        if (currentMotionGrounded && graph.IsValid() && ragdoll == null && flight == null && hitReaction == null)
            footGrounding?.Apply(Time.deltaTime, currentMotionIsJump);
        wind?.Apply(Time.time - windStarted);
    }

    public IEnumerator StartHitReaction()
    {
        if (!hanLi || !hitReactionAnchor)
            yield break;
        if (!hitReactionClip)
        {
            Debug.Log("缺少可用受击动画，改为静止投放物理试验。");
            yield return DropOn(hanLi, slopeAnchor, false, 6);
            yield break;
        }
        var needsPhysicsCleanup = ragdoll != null;
        ResetActors();
        if (needsPhysicsCleanup)
            yield return null;
        hanLi.position = hitReactionAnchor.position;
        hitReaction = S0HitTransition.Create(hanLi, hanLiAnimator, hitReactionClip);
        if (hitReaction == null)
        {
            ResetActors();
            yield break;
        }
        hitStarted = Time.time;
        hitPlaying = true;
        SelectView(6);
    }

    IEnumerator DropOn(Transform actor, Transform surface, bool longChain, int view)
    {
        if (!actor || !surface)
            yield break;
        var needsPhysicsCleanup = ragdoll != null;
        ResetActors();
        if (needsPhysicsCleanup)
            yield return null;
        S0Ragdoll.PlaceForDrop(actor, surface, longChain);
        ragdoll = S0Ragdoll.Create(actor, longChain);
        if (ragdoll == null)
        {
            Debug.LogWarning($"无法为 {actor.name} 找到可用的布娃娃骨骼。");
            ResetActors();
            yield break;
        }
        SelectView(view);
    }

    void ResetActors()
    {
        if (graph.IsValid())
            graph.Destroy();
        currentMotionGrounded = false;
        currentMotionIsJump = false;
        footGrounding?.Restore();
        if (hanLiAnimator)
            hanLiAnimator.applyRootMotion = false;
        wind?.Restore();
        wind = null;
        flight?.Dispose();
        flight = null;
        flightTurning = false;
        dragonMotion?.Restore();
        dragonMotion = null;
        dragonPose = null;
        ragdoll?.Dispose();
        ragdoll = null;
        hitReaction?.Dispose();
        hitReaction = null;
        hitPlaying = false;
        if (hanLi)
            hanLi.SetPositionAndRotation(hanLiStart, hanLiRotation);
        if (moJiao)
            moJiao.SetPositionAndRotation(moJiaoStart, moJiaoRotation);
        stairProbe.enabled = false;
        stairProbe.transform.position = probeStart;
        stairProbe.enabled = true;
        SelectView(0);
    }

    void OnDestroy()
    {
        if (graph.IsValid())
            graph.Destroy();
        wind?.Restore();
        flight?.Dispose();
        ragdoll?.Dispose();
        hitReaction?.Dispose();
    }
}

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
    public TextAsset moJiaoMotionContract;
    public Animator hanLiAnimator;
    public AnimationClip[] motions;
    public Transform slopeAnchor;
    public Transform waterAnchor;
    public int swordViewIndex = -1;

    Vector3 probeStart;
    Vector3 hanLiStart;
    Vector3 moJiaoStart;
    Quaternion hanLiRotation;
    Quaternion moJiaoRotation;
    PlayableGraph graph;
    int nextMotion;
    S0Ragdoll ragdoll;
    S0MoJiaoMotion dragonMotion;
    int nextDragonPose;
    S0MoJiaoMotion.Pose dragonPose;
    float dragonStart;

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

        var input = new Vector3(
            (keyboard.dKey.isPressed ? 1 : 0) - (keyboard.aKey.isPressed ? 1 : 0),
            0, (keyboard.wKey.isPressed ? 1 : 0) - (keyboard.sKey.isPressed ? 1 : 0));
        stairProbe.Move((input.normalized * 2.2f + Vector3.down * 2f) * Time.deltaTime);

        if (keyboard.tabKey.wasPressedThisFrame)
            PlayNextMotion();
        if (keyboard.rKey.wasPressedThisFrame)
            StartCoroutine(DropOn(hanLi, slopeAnchor, false, 6));
        if (keyboard.tKey.wasPressedThisFrame)
            StartCoroutine(DropOn(moJiao, slopeAnchor, true, 6));
        if (keyboard.yKey.wasPressedThisFrame)
            StartCoroutine(DropOn(moJiao, waterAnchor, true, 7));
        if (keyboard.escapeKey.wasPressedThisFrame)
            ResetActors();
    }

    public void PlayNextMotion()
    {
        if (ragdoll != null)
            ResetActors();
        if (!hanLiAnimator || !hanLiAnimator.avatar || !hanLiAnimator.avatar.isHuman || motions.Length == 0)
        {
            Debug.Log("未找到同时可用的韩立 Humanoid Avatar 与人形动作。");
            return;
        }
        if (graph.IsValid())
            graph.Destroy();

        var clip = motions[nextMotion++ % motions.Length];
        graph = PlayableGraph.Create("S0 Humanoid 动作");
        var animation = AnimationClipPlayable.Create(graph, clip);
        var output = AnimationPlayableOutput.Create(graph, clip.name, hanLiAnimator);
        output.SetSourcePlayable(animation);
        graph.Play();
        SelectView(1);
        Debug.Log($"正在播放 {clip.name}");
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

    IEnumerator DropOn(Transform actor, Transform surface, bool longChain, int view)
    {
        if (!actor || !surface)
            yield break;
        var needsPhysicsCleanup = ragdoll != null;
        ResetActors();
        if (needsPhysicsCleanup)
            yield return null;
        actor.position = surface.position;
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
        dragonMotion?.Restore();
        dragonMotion = null;
        dragonPose = null;
        ragdoll?.Dispose();
        ragdoll = null;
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
    }
}

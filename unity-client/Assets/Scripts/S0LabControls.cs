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
    public Collider hanLiSolidCollider;
    public Collider moJiaoSolidCollider;
    public int swordViewIndex = -1;
    public int flightViewIndex = -1;
    public int dragonSlopeViewIndex = 6;

    Vector3 probeStart;
    Vector3 hanLiStart;
    Vector3 moJiaoStart;
    Quaternion hanLiRotation;
    Quaternion moJiaoRotation;
    Vector3 hanLiAnimatorLocalPos;
    Quaternion hanLiAnimatorLocalRot;
    PlayableGraph graph;
    int nextMotion;
    S0FootGrounding footGrounding;
    bool currentMotionGrounded;
    bool currentMotionIsJump;
    int activeViewIndex;
    string statusLine = "静止展示（按 Tab 切换动作，WASD 移动黄色探针测试实体碰撞）";
    GUIStyle hudBoxStyle;
    GUIStyle hudTextStyle;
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
        if (hanLiAnimator)
            (hanLiAnimatorLocalPos, hanLiAnimatorLocalRot) = (hanLiAnimator.transform.localPosition, hanLiAnimator.transform.localRotation);
        if (moJiao)
            (moJiaoStart, moJiaoRotation) = (moJiao.position, moJiao.rotation);
        SetSolidColliders(true, true);
        SelectView(0);
    }

    void SetSolidColliders(bool hanLiSolid, bool moJiaoSolid)
    {
        if (hanLiSolidCollider)
            hanLiSolidCollider.enabled = hanLiSolid;
        if (moJiaoSolidCollider)
            moJiaoSolidCollider.enabled = moJiaoSolid;
    }

    public void SelectView(int index)
    {
        activeViewIndex = index;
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

        if (hanLi)
            hanLi.SetPositionAndRotation(hanLiStart, hanLiRotation);
        hanLiAnimator.transform.SetLocalPositionAndRotation(hanLiAnimatorLocalPos, hanLiAnimatorLocalRot);

        var motionIndex = nextMotion++ % motions.Length;
        var clip = motions[motionIndex];
        var motionLabel = motionSources != null && motionIndex < motionSources.Length && !string.IsNullOrEmpty(motionSources[motionIndex])
            ? motionSources[motionIndex] : clip.name;
        var normalized = NormalizeLabel(motionLabel);
        var isFall = normalized.Contains("fall");
        var isSwim = normalized.Contains("swim");

        if (isFall)
        {
            currentMotionGrounded = false;
            currentMotionIsJump = false;
            hanLiAnimator.applyRootMotion = false;
            footGrounding?.Restore();
            SetSolidColliders(false, true);
            hitReaction = S0HitTransition.Create(hanLi, hanLiAnimator, clip, Mathf.Min(clip.length * .30f, .52f));
            if (hitReaction != null)
            {
                hitStarted = Time.time;
                hitPlaying = true;
                SelectView(1);
                statusLine = $"当前动作：{DescribeMotion(motionLabel)}（前段起势 + 真实重力落地）";
                Debug.Log($"正在播放 {motionLabel}（已接管物理落地）");
                return;
            }
        }

        SetSolidColliders(true, true);
        currentMotionGrounded = S0FootGrounding.IsGroundMovementClip(motionLabel) || S0FootGrounding.IsGroundMovementClip(clip.name);
        currentMotionIsJump = S0FootGrounding.IsJumpClip(motionLabel) || S0FootGrounding.IsJumpClip(clip.name);
        hanLiAnimator.applyRootMotion = currentMotionIsJump;
        footGrounding ??= S0FootGrounding.Prepare(hanLi, hanLiAnimator, groundFloor);
        footGrounding?.Restore();
        if (isSwim && waterAnchor && hanLi)
        {
            hanLi.SetPositionAndRotation(new Vector3(waterAnchor.position.x, -.95f, waterAnchor.position.z), hanLiRotation);
            SelectView(7);
        }
        else
            SelectView(1);

        graph = PlayableGraph.Create("S0 Humanoid 动作");
        var animation = AnimationClipPlayable.Create(graph, clip);
        var output = AnimationPlayableOutput.Create(graph, clip.name, hanLiAnimator);
        output.SetSourcePlayable(animation);
        graph.Play();
        statusLine = $"当前动作：{DescribeMotion(motionLabel)}" +
            (currentMotionGrounded ? "（已启用双腿接地）" : isSwim ? "（已在浅水池演示）" : "");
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
        SetSolidColliders(false, true);
        flightHeading = 0;
        var camera = cameras[flightViewIndex];
        camera.transform.position = flight.ViewTarget + new Vector3(2.65f, 1.55f, -3.2f);
        camera.transform.LookAt(flight.ViewTarget);
        SelectView(flightViewIndex);
        statusLine = "御剑悬停中（按 J 急转 110°，按 K 开狂风，按 Esc 复位）";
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
        SetSolidColliders(false, true);
        hitReaction = S0HitTransition.Create(hanLi, hanLiAnimator, hitReactionClip);
        if (hitReaction == null)
        {
            ResetActors();
            yield break;
        }
        hitStarted = Time.time;
        hitPlaying = true;
        SelectView(6);
        statusLine = "韩立斜坡受击倒地（真实重力贴坡）";
    }

    IEnumerator DropOn(Transform actor, Transform surface, bool longChain, int view)
    {
        if (!actor || !surface)
            yield break;
        var needsPhysicsCleanup = ragdoll != null;
        ResetActors();
        if (needsPhysicsCleanup)
            yield return null;
        SetSolidColliders(actor != hanLi, actor != moJiao);
        S0Ragdoll.PlaceForDrop(actor, surface, longChain);
        ragdoll = S0Ragdoll.Create(actor, longChain);
        if (ragdoll == null)
        {
            Debug.LogWarning($"无法为 {actor.name} 找到可用的布娃娃骨骼。");
            ResetActors();
            yield break;
        }
        SelectView(view);
        statusLine = longChain ? "墨蛟物理落体贴合演示（按 Esc 复位）" : "韩立物理落体演示（按 Esc 复位）";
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
        if (hanLiAnimator)
            hanLiAnimator.transform.SetLocalPositionAndRotation(hanLiAnimatorLocalPos, hanLiAnimatorLocalRot);
        if (moJiao)
            moJiao.SetPositionAndRotation(moJiaoStart, moJiaoRotation);
        SetSolidColliders(true, true);
        stairProbe.enabled = false;
        stairProbe.transform.position = probeStart;
        stairProbe.enabled = true;
        statusLine = "静止展示（按 Tab 切换动作，WASD 移动黄色探针测试实体碰撞）";
        SelectView(0);
    }

    void OnGUI()
    {
        if (hudBoxStyle == null)
        {
            var bg = new Texture2D(1, 1);
            bg.SetPixel(0, 0, new Color(0.06f, 0.08f, 0.10f, 0.72f));
            bg.Apply();
            hudBoxStyle = new GUIStyle(GUI.skin.box) { normal = { background = bg }, padding = new RectOffset(12, 12, 8, 8) };
            hudTextStyle = new GUIStyle(GUI.skin.label) {
                fontSize = 15, wordWrap = true, normal = { textColor = Color.white },
            };
        }
        var viewName = cameras != null && activeViewIndex >= 0 && activeViewIndex < cameras.Length && cameras[activeViewIndex]
            ? cameras[activeViewIndex].name : "未知机位";
        var text = $"机位：{viewName}   |   {statusLine}\n" +
            "快捷键：1~9/0/F 切视角  ·  Tab 切动作  ·  H/J 御剑与急转  ·  K 狂风  ·  R 受击倒地  ·  G/T/Y 墨蛟  ·  WASD 移动  ·  Esc 复位";
        GUILayout.BeginArea(new Rect(14, 14, Mathf.Min(Screen.width - 28, 920), 68), hudBoxStyle);
        GUILayout.Label(text, hudTextStyle);
        GUILayout.EndArea();
    }

    static string NormalizeLabel(string raw)
    {
        if (string.IsNullOrEmpty(raw))
            return "";
        var chars = new char[raw.Length];
        var len = 0;
        foreach (var ch in raw)
            if (char.IsLetterOrDigit(ch))
                chars[len++] = char.ToLowerInvariant(ch);
        return new string(chars, 0, len);
    }

    static string DescribeMotion(string file)
    {
        var key = NormalizeLabel(System.IO.Path.GetFileNameWithoutExtension(file));
        return key switch {
            "idle" or "breathingidle" => "站立待机",
            "walk" or "walking" => "平地行走",
            "run" or "running" or "fastrun" => "奔跑",
            "stop" or "runningstop" or "runstop" => "奔跑急停",
            "jump" or "jumping" => "原地跳跃",
            "swim" or "swimming" => "深水游泳",
            "swordswing" or "swordslash" => "基础挥剑",
            "swordstance" => "御剑站姿",
            "hitreaction" or "hitreact" => "受击硬直",
            "fallbackward" or "backwardfall" => "向后倒地",
            "fallforward" or "forwardfall" => "向前扑倒",
            "fallleft" or "leftfall" => "向左倒地",
            "fallright" or "rightfall" => "向右倒地",
            _ => file,
        };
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

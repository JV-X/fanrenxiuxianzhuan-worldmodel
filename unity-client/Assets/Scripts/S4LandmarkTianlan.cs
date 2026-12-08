using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkTianlan : MonoBehaviour
{
    [Serializable] public sealed class Level
    {
        public string sha256;
        public int triangles;
        public GameObject prefab;
        public AnimationClip[] clips;
    }

    [Serializable] public sealed class Cue
    {
        public string effect;
        public int[] frames;
    }

    [Serializable] public sealed class Move
    {
        public string id, label;
        public float startSeconds, endSeconds;
        public Cue[] events;
    }

    const int Fps = 24;
    const float Radius = 2.1f, VerticalTolerance = .65f, FireReach = 6f;
    static readonly int[] Order = { 1, 2, 3 };

    public string scope, standaloneSha256;
    public Vector3 shotEye, shotTarget, mouthInModel;
    public Transform origin;
    public Collider target;
    public Renderer targetSurface;
    public Material particles, ghost, arc;
    public Level[] levels;
    public Move[] moves;
    public int solidMask;
    public bool Playing { get; private set; }
    public int Selected { get; private set; }
    public int HitCount { get; private set; }
    public int TargetHealth { get; private set; } = 100;
    public float HitMeters { get; private set; }
    public float SourceTime { get; private set; }

    S4BeastActor driver;
    Transform mouth, actorHost;
    GameObject[] visuals;
    SkinnedMeshRenderer[] skins;
    Transform[][] displayBones;
    TianlanPlayerEffects effects;
    MaterialPropertyBlock targetTint;
    int step;
    bool fireSpent;
    GUIStyle prompt;

    public bool InReach(Vector3 feet)
    {
        var gap = feet - transform.position;
        return gap.x * gap.x + gap.z * gap.z <= Radius * Radius && Mathf.Abs(gap.y) <= VerticalTolerance;
    }

    public bool Select(int lod, Vector3 feet)
    {
        if (Playing || !InReach(feet) || lod < 0 || lod >= levels.Length)
            return false;
        Selected = lod;
        return true;
    }

    public void DrawPrompt(Vector3 feet)
    {
        if (!InReach(feet))
            return;
        if (prompt == null)
        {
            prompt = new GUIStyle(GUI.skin.label);
            prompt.font = Font.CreateDynamicFontFromOSFont("PingFang SC", 17);
            prompt.fontSize = 17;
        }
        var action = Playing ? moves[Order[step]].label : "U  触发 · 1 / 2 / 3  选档";
        GUI.Label(new Rect(18, Screen.height - 102, 640, 35),
            $"天澜圣兽 · 小说补做    LOD{Selected}    {action}", prompt);
    }

    public bool TryBegin(Vector3 feet)
    {
        if (Playing || !InReach(feet))
            return false;
        EnsureActor();
        HitCount = 0;
        HitMeters = 0;
        SetHealth(100);
        fireSpent = false;
        Playing = true;
        visuals[Selected].SetActive(true);
        BeginStep(0);
        return true;
    }

    void EnsureActor()
    {
        if (driver)
            return;
        actorHost = new GameObject("天澜驱动骨架").transform;
        actorHost.SetParent(origin, false);
        driver = actorHost.gameObject.AddComponent<S4BeastActor>();
        driver.model = Instantiate(levels[2].prefab, actorHost);
        driver.id = "tianlan-avatar";
        driver.expectedBones = 25;
        driver.MainBoneName = "Spine_13";
        driver.AutomaticMotionPlayback = false;
        driver.feet = Array.Empty<S4BeastActor.Foot>();
        driver.motionIds = moves.Select(move => move.id).ToArray();
        driver.motionLabels = moves.Select(move => move.label).ToArray();
        driver.clips = levels[2].clips;
        driver.animator = driver.model.GetComponentInChildren<Animator>() ?? driver.model.AddComponent<Animator>();
        driver.animator.runtimeAnimatorController = null;
        driver.animator.applyRootMotion = false;
        driver.animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        driver.Initialize();
        foreach (var skin in driver.Skins)
            skin.forceRenderingOff = true;
        visuals = new GameObject[levels.Length];
        skins = new SkinnedMeshRenderer[levels.Length];
        displayBones = new Transform[levels.Length][];
        for (var lod = 0; lod < levels.Length; lod++)
        {
            var model = Instantiate(levels[lod].prefab, origin);
            foreach (var animator in model.GetComponentsInChildren<Animator>())
                animator.enabled = false;
            var skin = model.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
            skin.updateWhenOffscreen = true;
            var byName = skin.bones.Distinct().ToDictionary(bone => bone.name);
            displayBones[lod] = driver.Bones.Select(bone => byName[bone.name]).ToArray();
            visuals[lod] = model;
            skins[lod] = skin;
            model.SetActive(false);
        }
        mouth = new GameObject("牛吻喷口").transform;
        mouth.SetParent(driver.Bones.Single(bone => bone.name == "Spine_24"), false);
        mouth.SetPositionAndRotation(driver.model.transform.TransformPoint(mouthInModel),
            driver.model.transform.rotation * Quaternion.Euler(7f, 0f, 0f));
        effects = new TianlanPlayerEffects(transform, mouth, driver.MainBone, target.gameObject, particles, ghost, arc);
    }

    void BeginStep(int index)
    {
        step = index;
        driver.Play(Order[step]);
        Sample(moves[Order[step]].startSeconds);
    }

    public void Advance(float seconds)
    {
        while (Playing && seconds > 0)
        {
            var end = moves[Order[step]].endSeconds;
            var left = end - SourceTime;
            if (seconds < left)
            {
                Sample(SourceTime + seconds);
                return;
            }
            Sample(end);
            seconds -= Mathf.Max(left, 0);
            effects.Clear(skins[Selected]);
            if (step + 1 >= Order.Length)
                End();
            else
                BeginStep(step + 1);
        }
    }

    void Sample(float time)
    {
        SourceTime = time;
        driver.SampleEmbedded(time);
        for (var i = 0; i < driver.Bones.Length; i++)
        {
            displayBones[Selected][i].localPosition = driver.Bones[i].localPosition;
            displayBones[Selected][i].localRotation = driver.Bones[i].localRotation;
        }
        effects.MoveEmitters();
        foreach (var cue in moves[Order[step]].events)
        {
            var active = time >= cue.frames[0] / (float)Fps && time < (cue.frames[1] + 1) / (float)Fps;
            effects.Set(cue.effect, active, skins[Selected]);
        }
        if (!fireSpent && effects.IsActive(TianlanPlayerEffects.Fire))
            ReadFireHit();
    }

    void ReadFireHit()
    {
        var ray = new Ray(mouth.position, mouth.forward);
        if (!target.Raycast(ray, out var hit, FireReach)
            || Physics.Raycast(ray, hit.distance, solidMask, QueryTriggerInteraction.Ignore))
            return;
        fireSpent = true;
        HitCount++;
        HitMeters = hit.distance;
        SetHealth(TargetHealth - 26);
    }

    void SetHealth(int points)
    {
        TargetHealth = points;
        targetTint ??= new MaterialPropertyBlock();
        targetTint.SetColor("_BaseColor", points == 100 ? new Color(.27f, .32f, .34f) : new Color(.14f, .27f, .18f));
        targetSurface.SetPropertyBlock(targetTint);
    }

    void End()
    {
        Playing = false;
        visuals[Selected].SetActive(false);
        driver.Freeze();
        SourceTime = 0;
    }

    public void ResetEncounter()
    {
        if (effects != null)
        {
            effects.Clear(skins[Selected]);
            End();
        }
        HitCount = 0;
        HitMeters = 0;
        fireSpent = false;
        SetHealth(100);
    }

    void OnDestroy() => effects?.Dispose();
}

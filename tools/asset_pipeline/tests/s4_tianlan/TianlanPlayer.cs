using System;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;

public sealed class TianlanPlayer : MonoBehaviour
{
    [Serializable] public sealed class Display
    {
        public string name, sha256;
        public int triangles;
        public GameObject prefab;
        public AnimationClip[] clips;
    }

    [Serializable] public sealed class Cue
    {
        public string effect;
        public int[] frames;
    }

    [Serializable] public sealed class Clip
    {
        public string id, label;
        public float startSeconds, endSeconds;
        public Cue[] events;
    }

    [Serializable] public sealed class DropState
    {
        public int bodies, joints, shapes, steps, groundStep, stableSteps, fallbackBoxes;
        public float startPositionGapM, startRotationGapDegrees, mainDropM, maxSpeedMps, lowestSkinM;
        public bool Settled => stableSteps >= 36;
    }

    public Display[] displays;
    public Clip[] clips;
    public int animationFps = 24;
    public string inputsSha256;
    public Vector3 mouthInModel;
    public Camera cameraView;
    public GameObject target;
    public Material particleMaterial, ghostMaterial, arcMaterial;

    public int Selected { get; private set; }
    public int Motion { get; private set; }
    public float SourceTime { get; private set; }
    public bool Falling => dynamics != null;
    public DropState Landing { get; private set; }
    public bool Auditing { get; set; }
    public Vector3 Mouth => mouth.position;
    public float JawOpening => Quaternion.Angle(jawRest, driver.Bones.Single(bone => bone.name == "Jaw").localRotation);

    S4BeastActor driver;
    Viewer[] views;
    TianlanPlayerEffects effects;
    S0Ragdoll dynamics;
    TianlanFittedColliders fitted;
    Collider[] shapes;
    Mesh scratch;
    Transform mouth;
    Quaternion jawRest;
    Vector3 dropStart;
    Font chinese;
    GUIStyle titleStyle, textStyle, buttonStyle;

    sealed class Viewer
    {
        public GameObject model;
        public SkinnedMeshRenderer mesh;
        public Transform[] joints;
    }

    void Start()
    {
        Application.targetFrameRate = 60;
        QualitySettings.vSyncCount = 0;
        Time.fixedDeltaTime = 1f / 60f;
        scratch = new Mesh { name = "天澜玩家蒙皮读回" };
        ResetActor();
        if (TianlanPlayerAudit.ReportFolder() is { } report)
        {
            Auditing = true;
            StartCoroutine(TianlanPlayerAudit.Run(this, report));
        }
    }

    public void ResetActor()
    {
        if (driver)
        {
            effects.Dispose();
            driver.gameObject.SetActive(false);
            fitted?.Dispose();
            dynamics?.Dispose();
            Destroy(driver.gameObject);
            foreach (var view in views)
            {
                view.model.SetActive(false);
                Destroy(view.model);
            }
        }
        Landing = null;
        fitted = null;
        dynamics = null;
        shapes = null;
        var host = new GameObject("天澜 LOD2 计时与动力");
        host.transform.SetParent(transform, false);
        driver = host.AddComponent<S4BeastActor>();
        driver.model = Instantiate(displays[2].prefab, host.transform);
        driver.id = "tianlan-avatar";
        driver.displayName = "天澜圣兽";
        driver.expectedBones = 25;
        driver.MainBoneName = "Spine_13";
        driver.AutomaticMotionPlayback = false;
        driver.feet = Array.Empty<S4BeastActor.Foot>();
        driver.motionIds = clips.Select(clip => clip.id).ToArray();
        driver.motionLabels = clips.Select(clip => clip.label).ToArray();
        driver.clips = displays[2].clips;
        driver.animator = driver.model.GetComponentInChildren<Animator>() ?? driver.model.AddComponent<Animator>();
        driver.animator.runtimeAnimatorController = null;
        driver.animator.applyRootMotion = false;
        driver.animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        driver.Initialize();
        foreach (var skin in driver.Skins)
            skin.forceRenderingOff = true;
        views = displays.Select(display =>
        {
            var model = Instantiate(display.prefab, transform);
            model.name = "天澜显示 " + display.name;
            foreach (var animator in model.GetComponentsInChildren<Animator>())
                animator.enabled = false;
            var mesh = model.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
            mesh.updateWhenOffscreen = true;
            var map = mesh.bones.Distinct().ToDictionary(bone => bone.name);
            return new Viewer {model = model, mesh = mesh, joints = driver.Bones.Select(bone => map[bone.name]).ToArray()};
        }).ToArray();
        var head = driver.Bones.Single(bone => bone.name == "Spine_24");
        jawRest = driver.Bones.Single(bone => bone.name == "Jaw").localRotation;
        mouth = new GameObject("牛吻喷口").transform;
        mouth.SetParent(head, false);
        mouth.SetPositionAndRotation(driver.model.transform.TransformPoint(mouthInModel),
            driver.model.transform.rotation * Quaternion.Euler(7f, 0f, 0f));
        effects = new TianlanPlayerEffects(transform, mouth, driver.MainBone, target, particleMaterial, ghostMaterial, arcMaterial);
        host.transform.position += Vector3.up * (1.1f - SkinMinimum(driver.Skins[0]));
        ChooseDisplay(Selected);
        Play(0);
    }

    public void ChooseDisplay(int index)
    {
        if (index < 0 || index >= displays.Length || views == null)
            return;
        Selected = index;
        for (var i = 0; i < views.Length; ++i)
            views[i].model.SetActive(i == index);
        SyncDisplay();
    }

    public void Play(int index)
    {
        if (Falling || index < 0 || index >= clips.Length)
            return;
        effects.Clear(views[Selected].mesh);
        Motion = index;
        driver.Play(index);
        Seek(clips[index].startSeconds);
    }

    public void Seek(float seconds)
    {
        if (Falling)
            return;
        var clip = clips[Motion];
        SourceTime = Mathf.Clamp(seconds, clip.startSeconds, clip.endSeconds);
        driver.SampleEmbedded(SourceTime);
        SyncDisplay();
        effects.MoveEmitters();
        foreach (var cue in clip.events)
        {
            var first = cue.frames[0] / (float)animationFps;
            var end = (cue.frames[1] + 1) / (float)animationFps;
            effects.Set(cue.effect, SourceTime >= first && SourceTime < end, views[Selected].mesh);
        }
    }

    public bool CueActive(string effect) => effects.IsActive(effect);
    public int CueParticles(string effect) => effects.ParticleCount(effect);
    public bool DecoyVisible => effects.DecoyVisible;
    public bool TargetArcsVisible => effects.TargetArcsVisible;
    public void SetCueRenderProbe(string cue, bool alternate) => effects.SetRenderProbe(cue, alternate);

    public void Release(Vector3 euler)
    {
        if (Falling)
            return;
        var before = driver.Bones.Select(bone => (bone.localPosition,bone.localRotation)).ToArray();
        driver.Freeze();
        for (var index = 0; index < driver.Bones.Length; index++)
        {
            driver.Bones[index].localPosition = before[index].localPosition;
            driver.Bones[index].localRotation = before[index].localRotation;
        }
        effects.Clear(views[Selected].mesh);
        driver.transform.rotation = Quaternion.Euler(euler);
        driver.transform.position += Vector3.up * (1.75f - SkinMinimum(driver.Skins[0]));
        var anchor = driver.MainBone;
        dropStart = anchor.position;
        var beforeAngle = anchor.rotation;
        dynamics = S0Ragdoll.Create(driver.model.transform, true)
            ?? throw new InvalidOperationException("无法将天澜姿势交给动力链");
        fitted = TianlanFittedColliders.Create(dynamics, driver.Skins, scratch);
        shapes = fitted.Shapes;
        Landing = new DropState
        {
            bodies = dynamics.bodies.Length, shapes = shapes.Length,
            joints = dynamics.bodies.Count(body => body.GetComponent<ConfigurableJoint>()),
            fallbackBoxes = fitted.FallbackBoxes,
            startPositionGapM = Vector3.Distance(dropStart, dynamics.mainBody.position),
            startRotationGapDegrees = Quaternion.Angle(beforeAngle,dynamics.mainBody.rotation)
        };
        TianlanFittedColliders.TuneBeforeRelease(dynamics.bodies);
        Physics.SyncTransforms();
        foreach (var body in dynamics.bodies)
            body.linearVelocity = Vector3.right * 1.6f;
        dynamics.mainBody.AddForce(Vector3.forward * 1.35f, ForceMode.VelocityChange);
        SyncDisplay();
    }

    public void ObservePhysics()
    {
        if (!Falling || Landing.Settled)
            return;
        Landing.steps++;
        if (Landing.groundStep == 0 && shapes.Min(shape => shape.bounds.min.y) <= .025f)
        {
            Landing.groundStep = Landing.steps;
            TianlanFittedColliders.DampOnLanding(dynamics.bodies);
        }
        Landing.maxSpeedMps = dynamics.bodies.Max(body => body.linearVelocity.magnitude);
        Landing.mainDropM = dropStart.y - dynamics.mainBody.position.y;
        Landing.stableSteps = Landing.groundStep > 0 && Landing.maxSpeedMps < .38f ? Landing.stableSteps + 1 : 0;
        if (Landing.Settled)
        {
            SyncDisplay();
            Landing.lowestSkinM = SkinMinimum(views[Selected].mesh);
        }
    }

    float SkinMinimum(SkinnedMeshRenderer skin)
    {
        skin.BakeMesh(scratch);
        var minimum = float.PositiveInfinity;
        foreach (var point in scratch.vertices)
            minimum = Mathf.Min(minimum,skin.transform.TransformPoint(point).y);
        return minimum;
    }

    void SyncDisplay()
    {
        var view = views[Selected];
        view.model.transform.SetPositionAndRotation(driver.model.transform.position, driver.model.transform.rotation);
        for (var index = 0; index < view.joints.Length; index++)
        {
            var source = driver.Bones[index];
            var visible = view.joints[index];
            visible.localPosition = source.localPosition;
            visible.localRotation = source.localRotation;
        }
    }

    void FixedUpdate()
    {
        if (!Auditing)
            ObservePhysics();
    }

    void LateUpdate()
    {
        if (driver)
            SyncDisplay();
    }

    void Update()
    {
        if (Auditing || !driver)
            return;
        var keyboard = Keyboard.current;
        if (keyboard != null)
        {
            if (keyboard.digit1Key.wasPressedThisFrame) ChooseDisplay(0);
            if (keyboard.digit2Key.wasPressedThisFrame) ChooseDisplay(1);
            if (keyboard.digit3Key.wasPressedThisFrame) ChooseDisplay(2);
            if (keyboard.qKey.wasPressedThisFrame) Play(0);
            if (keyboard.wKey.wasPressedThisFrame) Play(1);
            if (keyboard.eKey.wasPressedThisFrame) Play(2);
            if (keyboard.tKey.wasPressedThisFrame) Play(3);
            if (keyboard.spaceKey.wasPressedThisFrame) Release(Vector3.zero);
            if (keyboard.rKey.wasPressedThisFrame) ResetActor();
        }
        if (Falling)
            return;
        var clip = clips[Motion];
        var next = SourceTime + Time.deltaTime;
        if (next > clip.endSeconds)
        {
            effects.Clear(views[Selected].mesh);
            next = clip.startSeconds;
        }
        Seek(next);
    }

    void OnGUI()
    {
        if (!driver || Auditing)
            return;
        if (titleStyle == null)
        {
            chinese = Font.CreateDynamicFontFromOSFont(new[] {"PingFang SC","STHeiti","Arial Unicode MS"}, 20);
            titleStyle = new GUIStyle(GUI.skin.label) {font = chinese, fontSize = 24};
            textStyle = new GUIStyle(GUI.skin.label) {font = chinese, fontSize = 16};
            buttonStyle = new GUIStyle(GUI.skin.button) {font = chinese, fontSize = 15};
        }
        GUILayout.BeginArea(new Rect(25,22,670,180),GUI.skin.box);
        GUILayout.Label("天澜圣兽 · 人界分身",titleStyle);
        var state = Falling ? (Landing.Settled ? "已稳定落地" : "动力链落地中") : clips[Motion].label;
        GUILayout.Label($"小说补做    {displays[Selected].name}    {state}",textStyle);
        GUILayout.BeginHorizontal();
        for (var i = 0; i < displays.Length; i++)
            if (GUILayout.Button($"{i+1}  {displays[i].name}",buttonStyle)) ChooseDisplay(i);
        GUILayout.EndHorizontal();
        GUILayout.BeginHorizontal();
        if (GUILayout.Button("Q  盘身",buttonStyle)) Play(0);
        if (GUILayout.Button("W  追索",buttonStyle)) Play(1);
        if (GUILayout.Button("E  青焰",buttonStyle)) Play(2);
        if (GUILayout.Button("T  白雾及低吼",buttonStyle)) Play(3);
        if (GUILayout.Button("空格  释放",buttonStyle)) Release(Vector3.zero);
        if (GUILayout.Button("R  重置",buttonStyle)) ResetActor();
        GUILayout.EndHorizontal();
        if (CueActive(TianlanPlayerEffects.Roar))
            GUILayout.Label("低吼使演示靶的雷遁电弧暂熄",textStyle);
        GUILayout.EndArea();
    }

    void OnDestroy()
    {
        effects?.Dispose();
        fitted?.Dispose();
        dynamics?.Dispose();
        if (scratch) Destroy(scratch);
        if (chinese) Destroy(chinese);
    }
}

using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;

[DisallowMultipleComponent]
public sealed class S4OuterSeaTransportRoute : MonoBehaviour
{
    public CharacterController actor;
    public Transform actorDisplay;
    public Camera view;
    public S4OuterSeaTransport[] daisEffects;
    public Light daisLight;
    public Renderer lightColumn;
    public Transform hallStart;
    public Transform arrivalLanding;
    public Transform arrivalExit;
    public LayerMask solidLayers;
    public TextAsset inputsFingerprint;
    public bool sharedWorld;

    static readonly int BeamPower = Shader.PropertyToID("_Power");
    MaterialPropertyBlock columnProperties;
    const float WalkSpeed = 3.2f;
    const float TransferTime = 1.2f;
    const float FallAcceleration = 19f;
    const float DaisReach = .75f;
    float verticalSpeed;
    float heading;
    float transitTime = -1f;
    float flashOpacity;
    bool cameraSnap;
    bool destinationBlocked;
    GUIStyle instructionsStyle;

    public bool ExternalControls { get; set; }
    public bool InTransit => transitTime >= 0f;
    public float TransitElapsed => transitTime;
    public bool HasArrived { get; private set; }
    public int TransferCount { get; private set; }
    public int Recoveries { get; private set; }
    public Vector3 LastLanding { get; private set; }
    public Transform DaisAnchor => daisEffects[0].ArrivalPoint;
    public bool CanActivate => !HasArrived && !InTransit && actor.isGrounded
        && Mathf.Abs(actor.transform.position.y - DaisAnchor.position.y) < .16f
        && PlanarDistance(actor.transform.position, DaisAnchor.position) < DaisReach;

    void Awake()
    {
        foreach (var effect in daisEffects)
            effect.Bind();
        columnProperties = new MaterialPropertyBlock();
        SetColumn(0f);
        if (!sharedWorld)
        {
            SetFootPose(hallStart.position);
            ApplyLighting();
        }
    }

    void Update()
    {
        if (sharedWorld || ExternalControls)
            return;
        var keys = Keyboard.current;
        var mouse = Mouse.current;
        Vector2 motion = Vector2.zero;
        float yawChange = 0f;
        if (keys != null)
        {
            motion.x = (keys.dKey.isPressed ? 1 : 0) - (keys.aKey.isPressed ? 1 : 0);
            motion.y = (keys.wKey.isPressed ? 1 : 0) - (keys.sKey.isPressed ? 1 : 0);
            yawChange = ((keys.rightArrowKey.isPressed ? 1 : 0) - (keys.leftArrowKey.isPressed ? 1 : 0))
                * 105f * Time.deltaTime;
        }
        if (mouse != null && mouse.rightButton.isPressed)
            yawChange += mouse.delta.ReadValue().x * .19f;
        Advance(motion, yawChange, keys != null && keys.eKey.wasPressedThisFrame, Time.deltaTime);
    }

    public void Advance(Vector2 motion, float yawChange, bool use, float deltaSeconds)
    {
        float dt = Mathf.Clamp(deltaSeconds, 0f, .08f);
        if (InTransit)
        {
            AdvanceTransit(dt);
            return;
        }

        heading += yawChange;
        var direction = Quaternion.Euler(0f, heading, 0f) * new Vector3(motion.x, 0f, motion.y);
        direction = Vector3.ClampMagnitude(direction, 1f);
        if (direction.sqrMagnitude > .01f)
            actorDisplay.rotation = Quaternion.Slerp(actorDisplay.rotation, Quaternion.LookRotation(direction), dt * 14f);
        verticalSpeed = actor.isGrounded ? -2.1f : Mathf.Max(-18f, verticalSpeed - FallAcceleration * dt);
        actor.Move((direction * WalkSpeed + Vector3.up * verticalSpeed) * dt);
        if (actor.transform.position.y < -4f)
        {
            Recoveries++;
            SetFootPose(HasArrived ? LastLanding : hallStart.position);
        }
        if (use)
            TryBegin();
    }

    public bool TryBegin()
    {
        if (!CanActivate)
            return false;
        destinationBlocked = !TryLandingPosition(out _);
        if (destinationBlocked)
            return false;
        foreach (var effect in daisEffects)
            effect.Activate();
        transitTime = 0f;
        return true;
    }

    public void AdvanceTransit(float dt)
    {
        if (!InTransit)
            return;
        float previous = transitTime;
        transitTime += dt;
        if (previous < TransferTime && transitTime >= TransferTime)
        {
            if (TryLandingPosition(out var landing))
            {
                LastLanding = landing;
                HasArrived = true;
                TransferCount++;
                heading = 0f;
                SetFootPose(landing);
                if (!sharedWorld)
                    ApplyLighting();
            }
            else
                destinationBlocked = true;
        }
        if (transitTime >= S4OuterSeaTransport.Duration)
        {
            StopTransit();
            return;
        }
        float pulse = Mathf.Sin(Mathf.PI * transitTime / S4OuterSeaTransport.Duration);
        daisLight.intensity = Mathf.Lerp(3.6f, 17.8f, pulse);
        SetColumn(pulse);
        flashOpacity = Mathf.SmoothStep(0f, 1f, Mathf.InverseLerp(.64f, .99f, pulse));
    }

    void StopTransit()
    {
        transitTime = -1f;
        flashOpacity = 0f;
        daisLight.intensity = 3.6f;
        SetColumn(0f);
        foreach (var effect in daisEffects)
            effect.StopEffect();
    }

    public void ResetRoute()
    {
        StopTransit();
        destinationBlocked = false;
        HasArrived = false;
        TransferCount = 0;
        LastLanding = default;
    }

    void SetColumn(float amount)
    {
        lightColumn.enabled = amount > .001f;
        columnProperties.SetFloat(BeamPower, amount);
        lightColumn.SetPropertyBlock(columnProperties);
    }

    bool TryLandingPosition(out Vector3 landing)
    {
        landing = default;
        if (!Physics.Raycast(arrivalLanding.position + Vector3.up, Vector3.down, out var ground,
                1.6f, solidLayers, QueryTriggerInteraction.Ignore)
            || !ground.collider.name.StartsWith("Solid_ArrivalCourt")
            || ground.normal.y < .94f)
            return false;
        landing = ground.point + Vector3.up * .022f;
        float radius = actor.radius - .025f;
        return !Physics.CheckCapsule(landing + Vector3.up * (radius + .047f),
            landing + Vector3.up * (actor.height - radius), radius, solidLayers, QueryTriggerInteraction.Ignore);
    }

    void SetFootPose(Vector3 position)
    {
        actor.enabled = false;
        actor.transform.position = position;
        actor.enabled = true;
        if (actorDisplay)
            actorDisplay.rotation = Quaternion.Euler(0f, heading, 0f);
        verticalSpeed = 0f;
        cameraSnap = true;
        Physics.SyncTransforms();
    }

    void ApplyLighting()
    {
        RenderSettings.fog = HasArrived;
        RenderSettings.fogMode = FogMode.ExponentialSquared;
        RenderSettings.fogDensity = .028f;
        RenderSettings.fogColor = new Color(.09f, .17f, .26f);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = HasArrived ? new Color(.30f, .38f, .50f) : new Color(.21f, .29f, .38f);
        view.backgroundColor = HasArrived ? new Color(.09f, .17f, .26f) : new Color(.019f, .039f, .070f);
    }

    void LateUpdate()
    {
        if (sharedWorld)
            return;
        var rotation = Quaternion.Euler(0f, heading, 0f);
        var target = actor.transform.position + Vector3.up * 1.52f;
        var offset = rotation * new Vector3(.82f, .99f, -4.45f);
        if (Physics.SphereCast(target, .16f, offset.normalized, out var obstacle, offset.magnitude,
                solidLayers, QueryTriggerInteraction.Ignore))
            offset = offset.normalized * Mathf.Max(.42f, obstacle.distance - .15f);
        var spot = target + offset;
        view.transform.position = cameraSnap ? spot : Vector3.Lerp(view.transform.position, spot, 1f - Mathf.Exp(-15f * Time.deltaTime));
        var look = target + rotation * new Vector3(.18f, .17f, 1.5f);
        view.transform.rotation = Quaternion.LookRotation(look - view.transform.position);
        cameraSnap = false;
    }

    void OnGUI()
    {
        if (flashOpacity > .001f)
        {
            Color original = GUI.color;
            GUI.color = new Color(.57f, .87f, 1f, flashOpacity);
            GUI.DrawTexture(new Rect(0f, 0f, Screen.width, Screen.height), Texture2D.whiteTexture);
            GUI.color = original;
        }
        if (sharedWorld || ExternalControls)
            return;
        instructionsStyle ??= new GUIStyle(GUI.skin.label)
        {
            font = Font.CreateDynamicFontFromOSFont(new[] { "PingFang SC", "Heiti SC", "Arial Unicode MS" }, 19),
            fontSize = 19,
            alignment = TextAnchor.MiddleCenter,
            normal = { textColor = new Color(.86f, .94f, 1f) },
        };
        string text = HasArrived ? "沿石道向前" : "WASD 移动  ·  方向键或按住右键转视角";
        if (CanActivate)
            text = destinationBlocked ? "落脚处受阻" : "E  启动传送阵";
        else if (InTransit && !HasArrived)
            text = "传送阵启动中";
        var area = new Rect(Screen.width * .5f - 246f, Screen.height - 67f, 492f, 40f);
        var previous = GUI.color;
        GUI.color = new Color(.015f, .041f, .068f, .72f);
        GUI.DrawTexture(area, Texture2D.whiteTexture);
        GUI.color = previous;
        GUI.Label(area, text, instructionsStyle);
    }

    static float PlanarDistance(Vector3 a, Vector3 b) => new Vector2(a.x - b.x, a.z - b.z).magnitude;
}

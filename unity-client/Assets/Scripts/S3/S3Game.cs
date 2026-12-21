using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Diagnostics;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering.Universal;

namespace S3
{
    public sealed partial class S3Game : MonoBehaviour
    {
        const long InitialSeed = 4611686020453509204L;
        static readonly (string rule, string title)[] Spells =
        {
            ("metal", "金"), ("wood", "木"), ("water", "水"), ("fire", "火"), ("earth", "土"),
        };
        static readonly string[] Realms = { "凡人", "炼气", "筑基", "结丹", "元婴" };
        [SerializeField] Camera sceneCamera;
        [SerializeField] Light sun;
        [SerializeField] Shader groundShader, waterShader, objectShader, mistShader, boltShader, skyShader, grassShader;

        readonly Queue<JObject> inputs = new();
        Material ground, water, sky, previousSky, grass;
        S3ChunkStream stream;
        S3WorldLoop loop;
        S3FlightCamera cameraRig;
        S3WorldViews views;
        S5LandmarkViews landmarks;
        S5EcologyViews ecology;
        S3Effects effects;
        S3Qa qa;
        S5CampaignQa campaignQa;
        S3VideoCapture video;
        S5WorldLaunch m2;
        bool flying, boost, crouch, run, panel, reposition = true, referenceOnly;
        Vector3 movement;
        string seedText = InitialSeed.ToString(CultureInfo.InvariantCulture);
        string savePath, status = "";
        bool isolatedSave;
        string noticeText = "";
        float noticeUntil;
        string cultivationNotice
        {
            get => Time.unscaledTime < noticeUntil ? noticeText : "";
            set { noticeText = value; noticeUntil = Time.unscaledTime + 4; }
        }
        bool wasFlying, sentFlight;
        bool Swimming => Cultivation && loop.Clock.Latest?["player"]?.Value<string>("stance") == "swimming";
        GUIStyle stripStyle;
        int selectedSpell = 3;
        bool selectingEvent;
        readonly List<CampaignChoice> campaignChoices = new();
        int campaignChoice;
        int previousVsync;
        bool previousBackground;
        Font font;
        GUIStyle title, body, button, field;
        double pumpMs, syncMs, playerMs;
        bool Cultivation => m2.Enabled && !m2.M1Layout;

        void Awake()
        {
            previousVsync = QualitySettings.vSyncCount;
            previousBackground = Application.runInBackground;
            QualitySettings.vSyncCount = 0;
            Application.targetFrameRate = -1;
            var cameraData = sceneCamera.GetUniversalAdditionalCameraData();
            cameraData.requiresDepthTexture = false;
            cameraData.requiresColorTexture = false;
            var args = Environment.GetCommandLineArgs();
            m2 = S5WorldLaunch.Read(args);
            savePath = Path.Combine(Application.persistentDataPath, m2.Enabled ? "修仙存档.json" : "山海存档.json");
            var testSave = Array.IndexOf(args, "-s6QaLoad");
            if (testSave >= 0 && testSave + 1 < args.Length)
            {
                savePath = Path.GetFullPath(args[testSave + 1]);
                isolatedSave = true;
            }
            ground = new Material(groundShader);
            water = new Material(waterShader);
            if (grassShader) grass = new Material(grassShader);
            previousSky = RenderSettings.skybox;
            if (skyShader)
            {
                sky = new Material(skyShader);
                RenderSettings.skybox = sky;
                sceneCamera.clearFlags = CameraClearFlags.Skybox;
            }
            cameraRig = new S3FlightCamera(sceneCamera);
            referenceOnly = Array.IndexOf(args, "-s3Reference") >= 0;
            qa = S3Qa.FromArguments();
            campaignQa = Cultivation ? S5CampaignQa.FromArguments(args) : null;
            if (qa != null || campaignQa != null) Application.runInBackground = true;
            Begin(InitialSeed);
            var record = Array.IndexOf(args, "-s3QaVideo");
            var output = Array.IndexOf(args, "-s3Qa");
            if (qa?.CapturesEnabled == true && record >= 0 && record + 1 < args.Length && output >= 0 && output + 1 < args.Length)
                video = new S3VideoCapture(this, args[output + 1], args[record + 1]);
        }

        void Begin(long seed)
        {
            ResetAscension();
            StopAllCoroutines();
            ReleaseValley();
            ReleaseMap();
            loop?.Dispose();
            stream?.Dispose();
            views?.Dispose();
            landmarks?.Dispose();
            ecology?.Dispose();
            effects?.Dispose();
            effects = new S3Effects(transform, mistShader, boltShader);
            S5WorldArt art = null;
            if (Cultivation && m2.ArtEnabled)
            {
                art = Resources.Load<S5WorldArt>("S5WorldArt");
                if (!art) throw new InvalidOperationException("请先导入已验收的 S4 地标清单");
            }
            views = new S3WorldViews(transform, objectShader, ground, art);
            stream = new S3ChunkStream(transform, ground, water, grass);
            loop = new S3WorldLoop(stream, seed, referenceOnly, m2);
            BindMap();
            ResetVitals();
            loop.WorldReplaced += ResetVitals;
            loop.WorldReplaced += ResetFeedback;
            loop.WorldReplaced += views.ResetPickups;
            loop.ControlReceived += (op, ok) =>
            {
                if (op == "load") loadingSave = ok;
                if (op == "save" || (op == "load" && !ok))
                    cultivationNotice = (op == "load" ? "读取" : "保存") + (ok ? "成功" : "失败");
            };
            loop.SnapshotReceived += UpdateViews;
            if (Cultivation)
            {
                loop.CultivationResults += ReportCultivation;
                loop.CampaignReceived += ReadCampaignChoices;
                loop.QueryReceived += ResolveEventEntrance;
                loop.WorldReplaced += ClearCampaignChoices;
            }
            landmarks = null;
            ecology = null;
            if (art)
            {
                landmarks = new S5LandmarkViews(transform, art);
                loop.WorldReplaced += landmarks.Reset;
                loop.SnapshotReceived += landmarks.Sync;
                loop.QueryReceived += landmarks.Receive;
                ecology = new S5EcologyViews(transform, art);
                loop.WorldReplaced += ecology.Reset;
                loop.SnapshotReceived += ecology.Sync;
                loop.QueryReceived += ecology.Receive;
            }
            if (qa != null)
            {
                loop.SnapshotReceived += qa.Observe;
                loop.StepSent += qa.Action;
                loop.ControlReceived += qa.ControlResult;
                qa.ViewProbe = views.Evidence;
                qa.Control = loop.Enqueue;
            }
            campaignQa?.Bind(loop, m2.ReferenceOnly);
            inputs.Clear();
            cultivationNotice = "";
            selectingEvent = false;
            ClearCampaignChoices();
            flying = false;
            reposition = true;
        }

        bool loadingSave;
        void ResetFeedback()
        {
            ResetAscension();
            StopAllCoroutines();
            wasFlying = sentFlight = false;
            if (loadingSave) SetPanel(false);
            cultivationNotice = loadingSave ? "读取成功" : "";
            packOpen = false;
            packIndex = 0;
            pendingPickup = pickupMessage = null;
            ReceiveSense(null);
        }

        void Update()
        {
            var started = Stopwatch.GetTimestamp();
            syncMs = 0;
            if (mapQueryPending && loop.Ready && campaignQa == null) QueryMap();
            if (qa == null && campaignQa == null) ReadInput();
            Func<JArray> actions = campaignQa != null ? campaignQa.Inputs : qa != null ? qa.Inputs : Actions;
            loop.Pump(Time.realtimeSinceStartupAsDouble, actions);
            pumpMs = Milliseconds(started);
            qa?.Frame(loop, effects.TransientCount, pumpMs, syncMs, playerMs);
            campaignQa?.Frame(loop);
            if (loop.Error != null && !panel) SetPanel(true);
        }

        void LateUpdate()
        {
            if (!loop.Ready) return;
            ecology?.Render(Time.unscaledDeltaTime);
            var started = Stopwatch.GetTimestamp();
            var now = Time.realtimeSinceStartupAsDouble;
            var state = loop.Clock.Latest;
            var position = loop.Clock.SamplePosition(now);
            Shader.SetGlobalVector("_S3WorldCenter", position);
            var velocity = S3Wire.ToUnity(state["player"]["vel"]);
            views.RenderPlayer(position, state["player"], velocity, loop.Clock.SampleWind(now), now, ascending || state["cultivation"]?.Value<bool>("meditating") == true);
            qa?.FrameCamera(cameraRig, state, Time.unscaledDeltaTime);
            UpdateValley();
            cameraRig.Follow(position, Time.unscaledDeltaTime, reposition, stream.Clearance);
            reposition = false;
            playerMs = Milliseconds(started);
        }

        static double Milliseconds(long started) => (Stopwatch.GetTimestamp() - started) * 1000.0 / Stopwatch.Frequency;

        void ReadInput()
        {
            if (PlayerDead) { ReadDeathInput(); return; }
            var keyboard = Keyboard.current;
            if (keyboard == null) return;
            if (keyboard.escapeKey.wasPressedThisFrame) SetPanel(!panel);
            movement = Vector3.zero;
            boost = crouch = run = false;
            if (panel || !loop.Ready || ascending) return;
            if (Cultivation && ReadPack(keyboard)) return;
            if (Cultivation) ReadMapInput();

            if (Mouse.current != null)
            {
                var rotation = Mouse.current.rightButton.isPressed ? Mouse.current.delta.ReadValue() : Vector2.zero;
                cameraRig.Rotate(rotation, Mouse.current.scroll.ReadValue().y);
                if (Cultivation)
                {
                    if (loop.CanCultivate("magic") && Mouse.current.leftButton.wasPressedThisFrame)
                    {
                        var target = views.SpellAim(sceneCamera, out var point, out var distance, out var label);
                        if (label != null && distance > 32f) cultivationNotice = $"{label}超出 32 米射程";
                        else loop.Cultivate("magic", new JObject { ["kind"] = "begin_cast", ["spell"] = Spells[selectedSpell].rule,
                            ["target"] = target, ["aim"] = S3Wire.ToWorld(point), ["strength"] = 1.0, ["windup_ticks"] = 5 });
                    }
                }
                else if (Aim(out var aim))
                {
                    if (Mouse.current.leftButton.isPressed)
                        Queue("fire", position: sceneCamera.transform.position,
                            vector: aim - sceneCamera.transform.position, amount: 4200, source: "player", coalesce: true);
                    if (keyboard.xKey.wasPressedThisFrame) Queue("water", position: aim, amount: 18);
                    if (keyboard.tKey.wasPressedThisFrame) Queue("lightning", position: aim);
                    if (keyboard.rKey.wasPressedThisFrame && views.TargetUnderCrosshair(sceneCamera, out var strike))
                        Queue("impact", strike.Replace(":rock_fuel:", ":trial_rock:"), amount: 80000, source: "player");
                }
            }
            if (keyboard.eKey.wasPressedThisFrame)
            {
                if (!Cultivation || views.Carried != null || views.ItemDistance <= PickupReach || !TryChoice("E"))
                    HandlePickup();
            }
            if (Cultivation && keyboard.gKey.wasPressedThisFrame && !TryChoice("G"))
                cultivationNotice = "请先祭起风雷翅并腾空";
            if (Cultivation && keyboard.qKey.wasPressedThisFrame && !TryChoice("Q"))
                cultivationNotice = views.GardenHint ?? "附近没有可使用的法宝目标";
            if (Cultivation && keyboard.rKey.wasPressedThisFrame && !TryChoice("R"))
                cultivationNotice = "请先祭起青竹蜂云剑";

            if (keyboard.fKey.wasPressedThisFrame && Cultivation && !flying &&
                loop.Clock.Latest["cultivation"] is JObject flight && (flight.Value<int>("realm") == 0 || flight.Value<float>("mana") <= 2))
                cultivationNotice = flight.Value<int>("realm") == 0 ? "引气入道后才能御剑" : "灵力不足，按 B 吐纳";
            else if (keyboard.fKey.wasPressedThisFrame)
            {
                flying = !flying;
                if (!flying) Queue("land", "player");
            }
            if (!flying && !Swimming && keyboard.spaceKey.wasPressedThisFrame) Queue("jump", "player");
            if (keyboard.f5Key.wasPressedThisFrame) Save();
            if (keyboard.f9Key.wasPressedThisFrame) Load();
            if (Cultivation)
            {
                if (keyboard.bKey.wasPressedThisFrame) loop.ToggleMeditation();
                if (keyboard.nKey.wasPressedThisFrame && loop.Clock.Latest["cultivation"] is JObject practice)
                    loop.Cultivate("practice", new JObject { ["kind"] = practice.Value<int>("realm") == 0 ? "initiate_practice" : "breakthrough" });
                if (keyboard.vKey.wasPressedThisFrame)
                    loop.Cultivate("player_sense", new JObject { ["kind"] = "probe_spirit" });
                if (loop.CanCultivate("magic"))
                {
                    if (keyboard.digit1Key.wasPressedThisFrame) selectedSpell = 0;
                    if (keyboard.digit2Key.wasPressedThisFrame) selectedSpell = 1;
                    if (keyboard.digit3Key.wasPressedThisFrame) selectedSpell = 2;
                    if (keyboard.digit4Key.wasPressedThisFrame) selectedSpell = 3;
                    if (keyboard.digit5Key.wasPressedThisFrame) selectedSpell = 4;
                }
                if (loop.CanCultivate("society") && keyboard.jKey.wasPressedThisFrame && !selectingEvent)
                {
                    selectingEvent = true;
                    loop.Enqueue(new JObject { ["op"] = "m2_geography",
                        ["position"] = loop.Clock.Latest["player"]["pos"].DeepClone() });
                }
                if (campaignChoices.Count > 0)
                {
                    if (keyboard.upArrowKey.wasPressedThisFrame)
                        campaignChoice = (campaignChoice + campaignChoices.Count - 1) % campaignChoices.Count;
                    if (keyboard.downArrowKey.wasPressedThisFrame)
                        campaignChoice = (campaignChoice + 1) % campaignChoices.Count;
                    if (campaignChoices.Count > 1 && keyboard.kKey.wasPressedThisFrame)
                    {
                        var choice = campaignChoices[campaignChoice];
                        ApplyChoice(choice);
                    }
                }
            }
            else
            {
                if (keyboard.digit1Key.wasPressedThisFrame) Queue("weather", vector: Vector3.zero);
                if (keyboard.digit2Key.wasPressedThisFrame) Queue("weather", vector: new Vector3(.85f, 0, 0));
                if (keyboard.digit3Key.wasPressedThisFrame) Queue("weather", vector: new Vector3(1, 1, 0));
                if (keyboard.gKey.wasPressedThisFrame) Queue("wind", vector: cameraRig.Forward * 36, source: "player");
                if (keyboard.hKey.wasPressedThisFrame) Queue("wind", vector: cameraRig.Forward * -36, source: "player");
            }

            float horizontal = Axis(keyboard.aKey.isPressed, keyboard.dKey.isPressed);
            float vertical = Axis(keyboard.sKey.isPressed, keyboard.wKey.isPressed);
            bool shift = keyboard.leftShiftKey.isPressed;
            bool ctrl = keyboard.leftCtrlKey.isPressed;
            movement = cameraRig.Forward * vertical + Vector3.Cross(Vector3.up, cameraRig.Forward) * horizontal;
            if (flying || Swimming) movement.y = Axis(ctrl, keyboard.spaceKey.isPressed);
            // 从水中召剑时先浮起，即使手指仍按着刚才的下降键。
            if (flying && Swimming) movement.y = 1;
            else if (Cultivation && flying && !ctrl && movement.y == 0 && movement.sqrMagnitude > .01f)
            {
                // 贴地平飞时预留制动和越坡空间。只调整操纵方向，仍由世界检查灵力和碰撞。
                movement.y = .45f * Mathf.InverseLerp(3.5f, 1f, stream.Clearance);
            }
            movement = Vector3.ClampMagnitude(movement, 1);
            boost = shift;
            crouch = ctrl && !Swimming;
            run = shift;
        }

        static int Axis(bool negative, bool positive) => (positive ? 1 : 0) - (negative ? 1 : 0);

        bool Aim(out Vector3 aim)
        {
            var ray = sceneCamera.ViewportPointToRay(new Vector3(.5f, .5f, 0));
            if (Physics.Raycast(ray, out var hit, 45, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore))
            {
                aim = hit.point;
                return true;
            }
            aim = ray.GetPoint(40);
            return true;
        }

        void Queue(string kind, string target = null, Vector3? position = null, Vector3? vector = null,
            float amount = 0, string source = null, bool coalesce = false)
        {
            if (inputs.Count >= 24) return;
            if (coalesce)
                foreach (var queued in inputs)
                    if (queued.Value<string>("kind") == kind) return;
            var action = new JObject { ["kind"] = kind };
            if (target != null) action["target"] = target;
            if (position.HasValue) action["position"] = S3Wire.ToWorld(position.Value);
            if (vector.HasValue) action["vector"] = S3Wire.ToWorld(vector.Value);
            if (amount != 0) action["amount"] = amount;
            if (source != null) action["source"] = source;
            inputs.Enqueue(action);
        }

        JArray Actions()
        {
            var result = new JArray();
            sentFlight = flying;
            var mode = flying ? "fly" : Swimming ? "move" : crouch ? "crouch" : run ? "run" : "move";
            if (flying || movement.sqrMagnitude > .001f || crouch)
            {
                result.Add(new JObject
                {
                    ["kind"] = mode, ["target"] = "player", ["vector"] = S3Wire.ToWorld(movement),
                    ["amount"] = flying ? (boost ? 55 : 18) : 0,
                });
            }
            while (inputs.Count > 0) result.Add(inputs.Dequeue());
            return result;
        }

        void UpdateViews(JObject state)
        {
            var started = Stopwatch.GetTimestamp();
            views.Sync(state);
            var stance = state["player"].Value<string>("stance");
            // WorldReplaced 发生在新快照生效前。只在首帧恢复御剑输入，避免收剑后被旧姿态重新打开。
            if (loadingSave)
            {
                flying = stance == "flying" && !state["player"].Value<bool>("sword_gliding");
                loadingSave = false;
            }
            // 只对已经发出的飞行请求判定拒绝。上一拍的步行回包不能取消刚按下的 F。
            if (Cultivation && flying && sentFlight && stance != "flying")
            {
                flying = false;
                if (!wasFlying)
                    cultivationNotice = state["cultivation"]?.Value<float>("mana") < 3
                        ? "起飞灵力不足，落地吐纳后重试" : "未能起飞，请检查负重、净空和禁飞区域";
                else if (stance == "swimming") cultivationNotice = "已入水，按 F 御剑出水";
                else if (state["player"].Value<bool>("sword_gliding")) cultivationNotice = "灵力耗尽，正在滑降";
                else if (!crouch) cultivationNotice = "御剑已中断，按 F 后按住空格升高";
            }
            sentFlight = false;
            wasFlying = stance == "flying";
            effects.Sync(state);
            var speed = S3Wire.ToUnity(state["player"]["vel"]).magnitude;
            status = $"{speed:F1} m/s";
            var air = state["ambient"];
            var light = air.Value<float>("light");
            var daylight = Mathf.Clamp01(light);
            var overcast = Mathf.Clamp01(air.Value<float>("rain") * .75f + air.Value<float>("fog") * .3f);
            sun.intensity = Mathf.Lerp(.78f, 1.55f, daylight) * Mathf.Lerp(1, .55f, overcast);
            sun.color = Color.Lerp(new Color(1f, .82f, .63f), new Color(1f, .96f, .84f), daylight);
            RenderSettings.ambientSkyColor = Color.Lerp(new Color(.51f, .61f, .72f), new Color(.65f, .76f, .84f), daylight);
            RenderSettings.ambientEquatorColor = new Color(.44f, .51f, .48f);
            RenderSettings.ambientGroundColor = new Color(.32f, .30f, .23f);
            var horizon = Color.Lerp(new Color(.45f, .57f, .68f), new Color(.72f, .82f, .85f), daylight);
            horizon = Color.Lerp(horizon, new Color(.38f, .46f, .52f), overcast);
            RenderSettings.fogColor = horizon;
            RenderSettings.fogDensity = .0095f + (air.Value<float>("fog") + air.Value<float>("rain")) * .010f;
            Shader.SetGlobalVector("_S3Horizon", QualitySettings.activeColorSpace == ColorSpace.Linear
                ? (Vector4)horizon.linear : (Vector4)horizon);
            if (sky)
            {
                sky.SetColor("_Horizon", horizon);
                sky.SetColor("_Zenith", Color.Lerp(new Color(.16f,.33f,.51f),new Color(.13f,.39f,.68f),daylight));
                sky.SetColor("_CloudTint", Color.Lerp(new Color(.68f,.72f,.77f),new Color(.91f,.92f,.93f),daylight));
                sky.SetVector("_SunDir", -sun.transform.forward);
                sky.SetFloat("_Day", daylight);
            }
            sceneCamera.backgroundColor = RenderSettings.fogColor;
            var wake = state["render"]["player"].Value<float>("wake");
            if (wake > .01f && state.Value<long>("tick") % 8 == 0)
            {
                var p = S3Wire.ToUnity(state["player"]["pos"]);
                water.SetVector("_Ripple", new Vector4(p.x, p.z, Time.time, wake));
            }
            syncMs = Milliseconds(started);
        }

        void ReportCultivation(JArray results)
        {
            foreach (var result in results)
            {
                if (result is JObject sense && sense.Value<string>("kind") == "probe_spirit")
                {
                    cultivationNotice = "";
                    ReceiveSense(sense);
                    continue;
                }
                if (result.Value<string>("kind") is "breakthrough" or "initiate_practice"
                    && result.Value<bool>("applied") && result.Value<string>("event_id") is string milestone
                    && ascensions.Add(milestone))
                    StartCoroutine(Ascend(result.Value<int>("realm")));
                if (result.Value<string>("spell") is string element && result.Value<bool>("applied"))
                {
                    if (result.Value<string>("phase") == "windup")
                        effects.Sparks(views.Hand, element);
                    else if (result["endpoint"] != null)
                        StartCoroutine(effects.Cast(views.Hand, S3Wire.ToUnity(result["endpoint"]), element,
                            result.Value<string>("target") != "@point"));
                    cultivationNotice = "";
                    continue;
                }
                if (result.Value<string>("kind") is "store_item" or "retrieve_item")
                {
                    if (!result.Value<bool>("applied")) cultivationNotice = result.Value<string>("reason");
                    else
                    {
                        bool storing = result.Value<string>("kind") == "store_item";
                        cultivationNotice = (storing ? "收入储物袋  " : "取出  ") + ItemName(result.Value<string>("item"));
                        effects.Sparks(views.PouchPoint, "metal");
                        if (storing) packIndex = 0;
                    }
                    continue;
                }
                if (result.Value<bool>("ok") && result.Value<string>("kind") is "apply_green_liquid" or "harvest_herb")
                {
                    bool growing = result.Value<string>("kind") == "apply_green_liquid";
                    StartCoroutine(effects.Cast(growing ? views.Hand : views.PlantPoint,
                        growing ? views.PlantPoint : views.PouchPoint, "wood", true));
                }
                if (result.Value<bool>("applied") && result.Value<string>("kind") is "pass_ruin_gate" or "claim_ruin" or "equip_relic")
                    effects.Sparks(views.Hand, "metal", .42f);
                if (result.Value<string>("kind") == "burst_wings")
                {
                    if (result.Value<bool>("applied"))
                    {
                        views.BurstWings();
                        effects.Sparks(S3Wire.ToUnity(result["start"]), "water", .52f);
                        cultivationNotice = "";
                    }
                    else cultivationNotice = result.Value<string>("reason");
                    continue;
                }
                var name = result.Value<string>("kind") switch
                {
                    "initiate_practice" => "引气", "breakthrough" => "突破", "probe_spirit" => "神识探查",
                    "enter_event" => "入境", "teleport" => "传送", "pass_ruin_gate" => "通关",
                    "break_formation" => "破阵", "claim_ruin" => "取鼎", "harvest_herb" => "采药",
                    "form_sword_array" => "展开剑阵", "detach_relic" => "收回法宝", "equip_relic" => "祭宝",
                    "apply_green_liquid" => "催熟", _ => result["spell"] == null ? null : "施法",
                };
                if (name == null) continue;
                if (result.Value<bool>("applied") || result.Value<bool>("accepted") || result.Value<bool>("ok"))
                {
                    cultivationNotice = result.Value<string>("phase") == "windup" ? "正在凝聚术法" : name + "已完成";
                    if (result.Value<string>("kind") == "teleport")
                    {
                        ReceiveSense(null);
                        flying = false;
                        reposition = true;
                        ClearCampaignChoices();
                    }
                }
                else cultivationNotice = result.Value<string>("reason") switch
                {
                    "requirements_not_met" when name is ("引气" or "突破") => PracticeHint(),
                    "spirit_too_low" => "此处灵气不足，前往灵眼或灵脉",
                    "event_closed" => "秘境尚未开启",
                    "entrance_out_of_reach" => "请靠近秘境入口",
                    "insufficient_mana" => "灵力不足",
                    "realm_too_low" => "境界不足，先在灵眼按 N 引气",
                    "blocked" => "术法被阻挡", "interrupted" => "施法被打断",
                    "out_of_range" => "超出 32 米射程", "miss" => "目标已离开落点",
                    "busy" or "duplicate" or "cooldown" => "请等本次施法结束",
                    "invalid_target" => "目标已失效",
                    "plant_immature" => "灵草尚未成熟",
                    "plant_mature" => "灵草已经成熟",
                    "dose_unavailable" => "小绿瓶尚无可用的绿液",
                    string reason when name is ("传送" or "通关" or "破阵" or "取鼎" or "收回法宝" or "祭宝") && !string.IsNullOrEmpty(reason) => reason,
                    _ => name + "条件未满足",
                };
            }
        }

        public readonly struct CampaignChoice
        {
            public string Label { get; }
            public string Domain { get; }
            public JObject Action { get; }
            public string Key => Action.Value<string>("kind") + ":" + Label;

            public CampaignChoice(string label, string domain, JObject action)
            {
                Label = label;
                Domain = domain;
                Action = action;
            }

            public static void Read(JObject reply, List<CampaignChoice> output)
            {
                output.Clear();
                if (reply["scene"]?["interactions"] is not JArray choices) return;
                foreach (var option in choices)
                {
                    var label = option.Value<string>("label");
                    var domain = option.Value<string>("domain");
                    if (string.IsNullOrEmpty(label) || domain is not ("relics" or "resources") ||
                        option["action"] is not JObject action || string.IsNullOrEmpty(action.Value<string>("kind"))) continue;
                    output.Add(new CampaignChoice(label, domain, action));
                }
            }
        }

        static string ChoiceKey(CampaignChoice choice) => choice.Action?.Value<string>("kind") switch
        {
            "equip_relic" or "apply_green_liquid" => "Q",
            "form_sword_array" or "detach_relic" => "R",
            "burst_wings" => "G",
            _ => "E"
        };

        void ApplyChoice(CampaignChoice choice)
        {
            var action = (JObject)choice.Action.DeepClone();
            if (action.Value<string>("kind") == "burst_wings")
                action["direction"] = S3Wire.ToWorld(cameraRig.Forward);
            loop.Cultivate(choice.Domain, action);
        }

        bool TryChoice(string key)
        {
            if (campaignChoices.Count == 0) return false;
            var choice = campaignChoices[campaignChoice];
            if (ChoiceKey(choice) != key) choice = campaignChoices.Find(c => ChoiceKey(c) == key);
            if (choice.Action == null) return false;
            ApplyChoice(choice);
            return true;
        }

        void ReadCampaignChoices(JObject reply)
        {
            var selected = campaignChoices.Count > 0 ? campaignChoices[campaignChoice].Key : null;
            CampaignChoice.Read(reply, campaignChoices);
            campaignChoice = 0;
            if (selected != null)
                for (var index = 0; index < campaignChoices.Count; index++)
                    if (campaignChoices[index].Key == selected)
                    {
                        campaignChoice = index;
                        break;
                    }
        }

        void ClearCampaignChoices()
        {
            campaignChoices.Clear();
            campaignChoice = 0;
        }

        void ResolveEventEntrance(JObject reply)
        {
            if (!selectingEvent || reply.Value<string>("op") != "m2_geography") return;
            selectingEvent = false;
            if (reply["geography"]?["landmarks"] is JArray sites)
            {
                foreach (var site in sites)
                {
                    var name = site.Value<string>("id") switch
                    {
                        "bloody-forbidden-ring" => "blood_trial",
                        "xutian-inner-hall" => "xutian",
                        _ => null,
                    };
                    if (name == null) continue;
                    loop.Cultivate("society", new JObject { ["kind"] = "enter_event", ["event"] = name });
                    return;
                }
            }
            cultivationNotice = "请前往血色禁地或虚天殿入口";
        }

        void Save()
        {
            if (PlayerDead) return;
            if (isolatedSave) { cultivationNotice = "验收存档只读"; return; }
            Directory.CreateDirectory(Application.persistentDataPath);
            loop.Enqueue(new JObject { ["op"] = "save", ["path"] = savePath });
        }

        void Load()
        {
            if (!File.Exists(savePath)) { cultivationNotice = "还没有快速存档"; return; }
            inputs.Clear();
            loop.Enqueue(new JObject { ["op"] = "load", ["path"] = savePath });
            reposition = true;
            flying = false;
            selectingEvent = false;
            ClearCampaignChoices();
        }

        void SetPanel(bool open)
        {
            panel = open;
            Cursor.visible = true;
        }

        void DrawControls(float width, float height)
        {
            stripStyle ??= new GUIStyle(body) { alignment = TextAnchor.MiddleCenter, wordWrap = false };
            var y = height - 47;
            var tips = Swimming ? "空格 上浮    Ctrl 下潜    F 御剑出水" :
                wasFlying ? "空格 上升    Ctrl 下降    F 收剑" : "Shift 加速    空格 跳跃    F 御剑";
            var legend = $"WASD 移动    {tips}    V 神识    1–5 {Spells[selectedSpell].title}    左键施法    Tab 储物袋    F5 保存    F9 读取    Esc 菜单    {status}";
            var span = stripStyle.CalcSize(new GUIContent(legend)).x + 36;
            var strip = new Rect((width - span) / 2, y, span, 31);
            Ink(strip, VitalPanel, 15);
            GUI.Label(strip, legend, stripStyle);
            if (campaignChoices.Count > 0)
            {
                var choice = campaignChoices[campaignChoice];
                var select = campaignChoices.Count > 1 ? $"   ↑↓ {campaignChoice + 1}/{campaignChoices.Count}  K 确认" : "";
                DrawMessage(width, y - 32, $"{ChoiceKey(choice)}  {choice.Label}{select}");
            }
            if (views.GardenHint != null && !packOpen) DrawMessage(width, y - 96, views.GardenHint);
            if (!string.IsNullOrEmpty(cultivationNotice)) DrawMessage(width, y - 64, cultivationNotice);
        }

        void DrawMessage(float width, float y, string text)
        {
            var rect = new Rect(width / 2 - 190, y, 380, 28);
            PickupRect(rect, VitalPanel);
            GUI.Label(rect, text, stripStyle);
        }

        void OnGUI()
        {
            if (!panel && !PlayerDead && Event.current.type != EventType.Repaint) return;
            var scale = Mathf.Min(Screen.width / 960f, Screen.height / 540f);
            scale = Mathf.Min(scale, 1.65f);
            GUI.matrix = Matrix4x4.Scale(new Vector3(scale, scale, 1));
            if (title == null)
            {
                font = Font.CreateDynamicFontFromOSFont(Application.platform switch
                {
                    RuntimePlatform.WindowsPlayer or RuntimePlatform.WindowsEditor => "Microsoft YaHei",
                    RuntimePlatform.OSXPlayer or RuntimePlatform.OSXEditor => "Arial Unicode MS",
                    _ => "Noto Sans CJK SC"
                }, 18);
                title = new GUIStyle(GUI.skin.label) { font = font, fontSize = 32 };
                body = new GUIStyle(GUI.skin.label) { font = font, fontSize = 14, wordWrap = true };
                button = new GUIStyle(GUI.skin.button) { font = font, fontSize = 15 };
                field = new GUIStyle(GUI.skin.textField) { font = font, fontSize = 17 };
            }
            if (PlayerDead) { DrawDeath(); return; }
            if (Cultivation && !panel)
            {
                if (!loop.Ready) { GUI.Label(new Rect(24, 20, 360, 35), "正在载入脚下区块…", body); return; }
                DrawVitals();
                DrawSense();
                DrawValley();
                DrawMap();
                if (!packOpen) DrawPickup();
                DrawPack(Screen.width / scale);
                DrawControls(Screen.width / scale, Screen.height / scale);
                return;
            }
            GUI.Label(new Rect(24, 18, 310, 50), Cultivation ? "山海 · 修仙试玩" : "山海 · 自然物理试玩", title);
            GUI.Label(new Rect(26, 68, 610, 46),
                "WASD 行走  Shift 奔跑／疾飞  空格 跳跃／上升  Ctrl 蹲伏／下降\nF 御剑  右键转镜  E 拾取／投掷  Esc 选项", body);
            var controls = Cultivation ? "B 吐纳" : "1 晴  2 雨  3 雷暴  T 引雷  G／H 转风  左键 火流  X 泼水  R 重击";
            if (loop.CanCultivate("practice")) controls += "  N 引气／突破";
            if (loop.CanCultivate("player_sense")) controls += "  V 神识";
            if (loop.CanCultivate("society")) controls += "  J 入境";
            if (loop.CanCultivate("magic"))
                controls += $"  1～5 切换五行  左键施法（{Spells[selectedSpell].title}）";
            GUI.Label(new Rect(26, 116, 700, 28), controls, body);
            if (loop.Ready)
            {
                GUI.Label(new Rect(26, 145, 430, 28), $"{status}   区块 {loop.LoadedChunks}   {loop.Notice}", body);
                if (Cultivation && cultivationNotice.Length > 0)
                    GUI.Label(new Rect(26, 171, 430, 25), cultivationNotice, body);
                if (!panel) DrawPickup();
            }
            else GUI.Label(new Rect(26, 145, 430, 28), "正在载入脚下区块…", body);
            if (!panel) return;

            GUILayout.BeginArea(new Rect(24, 200, 390, Mathf.Min(445, Screen.height / scale - 214)), GUI.skin.box);
            GUILayout.Label("世界种子", body);
            seedText = GUILayout.TextField(seedText, 19, field);
            if (GUILayout.Button("开局", button) && long.TryParse(seedText, NumberStyles.None, CultureInfo.InvariantCulture, out var seed))
            {
                Begin(seed);
                SetPanel(false);
            }
            if (loop.Ready)
            {
                if (GUILayout.Button("保存世界", button)) Save();
                if (File.Exists(savePath) && GUILayout.Button("读取世界", button)) Load();
                if (!m2.Enabled && !referenceOnly && GUILayout.Button("切换环境与物理的参考推演", button))
                {
                    var neural = loop.Clock.Latest["modules"].Value<string>("A") == "reference";
                    Switch("A", neural ? "weather" : "reference");
                    Switch("B", neural ? "forces" : "reference");
                    Switch("C", neural ? "matter" : "reference");
                    Switch("T", neural ? "fast" : "reference");
                }
            }
            if (loop.Error != null) GUILayout.Label(loop.Error, body);
            GUILayout.EndArea();
        }

        void Switch(string stage, string backend) => loop.Enqueue(
            new JObject { ["op"] = "switch_module", ["stage"] = stage, ["backend"] = backend });

        void OnDestroy()
        {
            QualitySettings.vSyncCount = previousVsync;
            Application.runInBackground = previousBackground;
            ReleaseValley();
            ReleaseMap();
            loop?.Dispose();
            stream?.Dispose();
            views?.Dispose();
            landmarks?.Dispose();
            ecology?.Dispose();
            effects?.Dispose();
            video?.Dispose();
            qa?.Dispose();
            campaignQa?.Dispose();
            RenderSettings.skybox = previousSky;
            if (sky) Destroy(sky);
            if (grass) Destroy(grass);
            if (ground) Destroy(ground);
            if (water) Destroy(water);
            if (font) Destroy(font);
        }
    }
}

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.LowLevel;
using UnityEngine.Video;

namespace WorldModel
{
    public sealed partial class WorldGame : MonoBehaviour
    {
        private const double WorldStep = 1.0 / 24;
        private const int DefaultScreenWidth = 1920;
        private const int DefaultScreenHeight = 1080;
        private const int YinyuePreview = 6;
        private static readonly string[] ScenarioNames =
            {"松谷开局", "剑气试炼", "离火鸦穿火", "灵狐火线", "墨蛟相遇", "紫灵相遇", "银月观赏"};
        private static readonly string[] ScenarioIds =
            {"", "sword_qi", "crow_fire_lane", "fox_fire_boundary", "mo_jiao_encounter", "zi_ling_encounter"};

        private readonly Queue<JObject> inputs = new();
        private readonly HashSet<string> playedEncounters = new();
        private readonly Dictionary<string, float> recentSummons = new();
        private Camera eyes;
        private WorldView view;
        private ShortcutBindings bindings;
        private WorldClient client;
        private VideoPlayer video;
        private double videoDeadline;
        private bool showingVideo;
        private string videoPath = "";
        private string notice = "";
        private string seed = "37";
        private int scenario;
        private int requestId;
        private bool live;
        private bool steeringSuppressed;
        private bool flight;
        private float yaw;
        private float pitch;
        private float sentYaw;
        private float sentPitch;
        private bool orbiting;
        private float orbitYaw;
        private float orbitPitch;
        private float cameraZoom = 1;
        private double nextStep;
        private double lastFrameAt;
        private JObject snapshot;
        private JObject previous;
        private Task<JObject> pending;
        private bool starting;
        private Task<JObject> prepared;
        private Preparation preparation;
        private bool menu = true;
        private bool controls;
        private bool typing;
        private bool focusCommand;
        private bool acquiringKey;
        private int editing = -2;
        private Key chosenKey;
        private string commandText = "";
        private string typedCommand = "";
        private string templatePreview = "";
        private Vector2 keyScroll;
        private Font font;
        private GUIStyle title;
        private GUIStyle dim;
        private GUIStyle textField;
        private Keyboard smokeKeyboard;
        private int smokePhase;
        private double smokeDeadline;
        private bool smokeCast;
        private float smokeAltitude;
        private Vector3 smokeStart;
        private int smokeTick;
        private bool smokeRun;

        private sealed class Preparation
        {
            public int BindingIndex;
            public Key BindingKey;
            public string Text;
            public JObject Context;
            public JObject Opened;
            public int Id;
        }

        private JObject openedAim;
        private Quaternion Rotation => Quaternion.Euler(-pitch * Mathf.Rad2Deg, yaw * Mathf.Rad2Deg, 0);
        private bool InControl => live && !menu && !controls && !typing && !showingVideo && Application.isFocused;

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
        private static void Attach()
        {
            if (FindAnyObjectByType<WorldGame>() == null)
                new GameObject("WorldModel").AddComponent<WorldGame>();
        }

        private void Start()
        {
            string[] args = Environment.GetCommandLineArgs();
            RestoreDesktopResolution(args);
            Application.targetFrameRate = 60;
            eyes = Camera.main;
            if (eyes == null)
            {
                var head = new GameObject("Main Camera");
                head.tag = "MainCamera";
                eyes = head.AddComponent<Camera>();
                head.AddComponent<AudioListener>();
            }
            eyes.nearClipPlane = 0.04f;
            eyes.farClipPlane = 180;
            eyes.fieldOfView = 69;
            Light sun = Array.Find(FindObjectsByType<Light>(), item => item.type == LightType.Directional);
            if (sun == null)
            {
                sun = new GameObject("Directional Light").AddComponent<Light>();
                sun.type = LightType.Directional;
            }
            sun.transform.rotation = Quaternion.Euler(39, -44, 0);
            view = new WorldView(eyes, sun);
            bindings = new ShortcutBindings(Path.Combine(Application.persistentDataPath, "shortcuts.json"));
            videoPath = PlayerPrefs.GetString("EncounterVideo");
            video = gameObject.AddComponent<VideoPlayer>();
            video.playOnAwake = false;
            video.renderMode = VideoRenderMode.APIOnly;
            video.audioOutputMode = VideoAudioOutputMode.Direct;
            video.loopPointReached += player =>
            {
                Debug.Log($"墨蛟相遇过场播完（第 {player.frame} 帧）");
                EndVideo();
            };
            video.errorReceived += (_, message) => FailVideo("墨蛟相遇过场播放失败：" + message);
            video.prepareCompleted += player => { if (showingVideo) { videoDeadline = double.PositiveInfinity; player.Play(); } };
            if (bindings.LoadError != null)
                notice = bindings.LoadError;
            if (args.Contains("-worldmodel-smoke-test"))
                BeginSmokeTest();
        }

        private static void RestoreDesktopResolution(string[] args)
        {
            if (Application.isEditor || args.Any(arg =>
                string.Equals(arg, "-screen-width", StringComparison.OrdinalIgnoreCase) ||
                string.Equals(arg, "-screen-height", StringComparison.OrdinalIgnoreCase)))
                return;

            if (Screen.width < DefaultScreenWidth || Screen.height < DefaultScreenHeight || Screen.width < Screen.height)
                Screen.SetResolution(DefaultScreenWidth, DefaultScreenHeight, Screen.fullScreenMode);
        }

        private void Update()
        {
            if (view == null)
                return;
            var keyboard = smokeRun ? smokeKeyboard : Keyboard.current;
            if (showingVideo)
            {
                if (keyboard?.escapeKey.wasPressedThisFrame == true)
                    EndVideo();
                else if (Time.realtimeSinceStartupAsDouble > videoDeadline)
                    FailVideo("墨蛟相遇过场加载超时");
                return;
            }
            if (keyboard != null)
                ReadInput(keyboard);
            PollPreparation();
            if (live)
                UpdateLive(keyboard);
            if (smokeRun && !showingVideo)
                AdvanceSmokeTest();
        }

        private void ReadInput(Keyboard keyboard)
        {
            if (acquiringKey)
            {
                if (keyboard.escapeKey.wasPressedThisFrame)
                    acquiringKey = false;
                else
                    foreach (var key in keyboard.allKeys)
                    {
                        if (!key.wasPressedThisFrame)
                            continue;
                        acquiringKey = false;
                        if (!ShortcutBindings.CanBind(key.keyCode) || bindings.Taken(key.keyCode, editing))
                            notice = "该键位已占用或用于操纵，试试其他键";
                        else
                            chosenKey = key.keyCode;
                        break;
                    }
                return;
            }
            if (keyboard.escapeKey.wasPressedThisFrame)
            {
                if (typing)
                    CloseCommand();
                else if (controls)
                {
                    controls = false;
                    menu = !live;
                }
                else if (live && !starting)
                    menu = !menu;
                SyncCursor();
                return;
            }
            if (!live || starting || snapshot == null)
                return;
            if (!InControl && !smokeRun)
                return;
            if (!smokeRun)
            {
                ReadMouse(Mouse.current);
                if (orbiting)
                    return;
            }
            if (keyboard.enterKey.wasPressedThisFrame || keyboard.numpadEnterKey.wasPressedThisFrame)
            {
                openedAim = AimContext();
                typedCommand = "";
                typing = focusCommand = true;
                SyncCursor();
                return;
            }

            foreach (var binding in bindings.Items)
                if (keyboard[binding.Key].wasPressedThisFrame)
                    Dispatch(binding.Template, binding.Text);
        }

        private void ReadMouse(Mouse mouse)
        {
            if (mouse == null)
            {
                orbiting = false;
                return;
            }

            float scroll = mouse.scroll.ReadValue().y;
            cameraZoom = Mathf.Clamp(cameraZoom * Mathf.Exp(-scroll * 0.16f), 0.55f, 1.8f);
            Vector2 rotation = mouse.delta.ReadValue() * 0.0028f;
            if (mouse.rightButton.isPressed)
            {
                if (!orbiting)
                {
                    orbitYaw = yaw;
                    orbitPitch = pitch;
                    orbiting = true;
                }
                Turn(ref orbitYaw, ref orbitPitch, rotation);
            }
            else if (orbiting)
                orbiting = false;
            else
                Turn(ref yaw, ref pitch, rotation);
        }

        private static void Turn(ref float yaw, ref float pitch, Vector2 rotation)
        {
            yaw = Mathf.Repeat(yaw + rotation.x + Mathf.PI, 2 * Mathf.PI) - Mathf.PI;
            pitch = Mathf.Clamp(pitch + rotation.y, -1.42f, 1.42f);
        }

        private void Dispatch(JArray template, string text, Preparation request = null)
        {
            if (snapshot == null || !live || snapshot["entities"]?["han-li"]?["alive"].Flag(true) == false)
                return;
            if (template[0]["kind"].Text() == "toggle_flight")
            {
                flight = !flight;
                notice = flight ? "御剑已开启" : "已停止御剑";
                return;
            }

            JObject action = request?.Context ?? AimContext();
            action["kind"] = request == null ? "shortcut" : "language_request";
            action["request_id"] = request?.Id ?? ++requestId;
            var commands = (JArray)template.DeepClone();
            foreach (JObject command in commands.OfType<JObject>())
                if (command["kind"].Text() == "summon")
                    command["arrival_direction"] = action["view_direction"]?.DeepClone();
            action["template"] = commands;
            if (request?.Opened != null)
                action["opened_context"] = request.Opened;
            inputs.Enqueue(action);
            notice = "已提交 · " + text;
        }

        private JObject AimContext()
        {
            Vector3 direction = view.AimFromPlayer(snapshot, out string target);
            return new JObject { ["region_id"] = snapshot?["entities"]?["han-li"]?["region"].Text("pine_valley"),
                ["aim_ray"] = WorldData.ProtocolPoint(direction), ["aim_target"] = target,
                ["view_direction"] = WorldData.ProtocolPoint(eyes.transform.forward) };
        }

        private void StartWorld()
        {
            if (prepared != null || starting)
                return;
            if (!long.TryParse(seed, out long worldSeed) || worldSeed < 0 || worldSeed > long.MaxValue - 2)
            {
                notice = "种子须是有效的非负整数";
                return;
            }
            try
            {
                if (pending != null)
                {
                    client?.Dispose();
                    client = null;
                    pending = null;
                }
                client ??= new WorldClient();
                live = true;
                starting = true;
                flight = true;
                steeringSuppressed = false;
                cameraZoom = 1;
                inputs.Clear();
                playedEncounters.Clear();
                recentSummons.Clear();
                snapshot = previous = null;
                requestId = 0;
                notice = "创世中…";
                JObject conditions = scenario == 0 || scenario == YinyuePreview ? new JObject { ["spawn_region"] = "pine_valley" }
                    : new JObject { ["scene"] = ScenarioIds[scenario] };
                pending = client.Call(new JObject { ["op"] = "start", ["seed"] = worldSeed, ["conditions"] = conditions });
                menu = false;
                controls = false;
                SyncCursor();
            }
            catch (Exception error)
            {
                OnFailure(error.Message);
            }
        }

        private void UpdateLive(Keyboard keyboard)
        {
            if (pending != null && pending.IsCompleted)
            {
                try
                {
                    JObject result = pending.GetAwaiter().GetResult();
                    pending = null;
                    if (!result["ok"].Flag())
                    {
                        OnFailure(result["error"].Text("世界推演失败"));
                        return;
                    }
                    previous = snapshot;
                    snapshot = (JObject)result["snapshot"];
                    lastFrameAt = Time.realtimeSinceStartupAsDouble;
                    if (starting)
                    {
                        starting = false;
                        view.Reset((JObject)result["initial"]);
                        Vector3 direction = snapshot["entities"]["han-li"]["direction"].Point(Vector3.forward);
                        sentYaw = yaw = Mathf.Atan2(direction.x, direction.z);
                        sentPitch = pitch = Mathf.Asin(Mathf.Clamp(direction.normalized.y, -1, 1));
                        nextStep = lastFrameAt;
                        notice = "山域已生成";
                        if (scenario == YinyuePreview)
                        {
                            bool placedYinyue = view.PlaceYinyuePreview((JObject)result["initial"]);
                            notice = placedYinyue ? "银月在前方地面" : "本地银月素材尚未安装";
                            if (placedYinyue)
                                pitch = -0.44f;
                        }
                        SyncCursor();
                        Debug.Log("WorldModel live ready " + snapshot["world_id"]);
                    }
                    if (result["events"] is JArray events)
                        foreach (JObject item in events.OfType<JObject>())
                            ReceiveEvent(item, events, result["applied_actions"] as JArray);
                    if (result["language_feedback"] is JArray feedback && feedback.Count > 0)
                    {
                        string kind = feedback[^1]["kind"].Text(feedback[^1]["reason"].Text());
                        if (kind == "invalid_target")
                            notice = "目标已失效";
                    }
                }
                catch (Exception error)
                {
                    OnFailure(error.Message);
                    return;
                }
            }
            if (snapshot == null || showingVideo)
                return;
            double now = Time.realtimeSinceStartupAsDouble;
            Quaternion? orbitRotation = orbiting
                ? Quaternion.Euler(-orbitPitch * Mathf.Rad2Deg, orbitYaw * Mathf.Rad2Deg, 0)
                : null;
            view.Render(previous ?? snapshot, snapshot,
                Mathf.Clamp01((float)((now - lastFrameAt) / WorldStep)), Rotation, flight, orbitRotation, cameraZoom);
            if (pending != null || now < nextStep)
                return;
            nextStep = Math.Max(nextStep + WorldStep, now - WorldStep * 2);
            bool accept = (InControl || smokeRun) && keyboard != null;
            var actions = new JArray();
            float yawDelta = Mathf.DeltaAngle(sentYaw * Mathf.Rad2Deg, yaw * Mathf.Rad2Deg) * Mathf.Deg2Rad;
            float pitchDelta = pitch - sentPitch;
            if (accept || !steeringSuppressed)
            {
                float Axis(bool positive, bool negative) => (positive ? 1 : 0) - (negative ? 1 : 0);
                bool moving = accept && flight;
                actions.Add(new JObject {
                    ["kind"] = "steer", ["yaw"] = yawDelta, ["pitch"] = pitchDelta, ["brake"] = !moving,
                    ["throttle"] = moving ? Axis(keyboard.wKey.isPressed, keyboard.sKey.isPressed) : 0,
                    ["strafe"] = moving ? Axis(keyboard.dKey.isPressed, keyboard.aKey.isPressed) : 0,
                    ["lift"] = moving ? Axis(keyboard.spaceKey.isPressed, keyboard.leftCtrlKey.isPressed || keyboard.rightCtrlKey.isPressed) : 0,
                    ["boost"] = moving && (keyboard.leftShiftKey.isPressed || keyboard.rightShiftKey.isPressed),
                });
                if (accept)
                    actions.Add(new JObject { ["kind"] = "look",
                        ["direction"] = WorldData.ProtocolPoint(orbiting ? eyes.transform.forward : Rotation * Vector3.forward) });
                sentYaw = yaw;
                sentPitch = pitch;
            }
            steeringSuppressed = !accept;
            while (inputs.Count > 0 && actions.Count < 32)
                actions.Add(inputs.Dequeue());
            pending = client.Call(new JObject { ["op"] = "step", ["actions"] = actions });
        }

        private void ReceiveEvent(JObject item, JArray events, JArray applied)
        {
            string kind = item["kind"].Text();
            JToken details = item["details"];
            switch (kind)
            {
                case "spell_cast":
                    PlayCast(item, events, applied);
                    if (details["spell"].Text() == "sword_qi")
                        smokeCast = true;
                    break;
                case "spell_hit":
                    notice = "命中 · " + WorldData.Entity(details["target"].Text());
                    view.PlayHit(details);
                    break;
                case "spell_miss":
                    notice = "术法未命中";
                    break;
                case "weather_set":
                    notice = "已改变天气";
                    break;
                case "summon_arrival":
                    string id = details["target_id"].Text();
                    if (previous?["entities"] is JObject prior && snapshot["entities"]?[id] is JObject arrived)
                        prior[id] = arrived.DeepClone();
                    recentSummons[id] = Time.unscaledTime + 8;
                    notice = "到场 · " + WorldData.Entity(id);
                    break;
                case "summon_rejected":
                case "language_rejected":
                    notice = details["message"].Text("指令未生效");
                    break;
                case "veil_removed":
                    notice = "紫灵摘下面纱";
                    break;
                case "mo_jiao_encounter":
                    StartEncounterVideo(item, details);
                    break;
            }
        }

        private void PlayCast(JObject item, JArray events, JArray applied)
        {
            JToken details = item["details"];
            string id = details["action_id"].Text();
            string spell = details["spell"].Text();
            var entities = (previous ?? snapshot)["entities"];
            string caster = item["entity_ids"]?[0].Text("han-li") ?? "han-li";
            Vector3 feet = entities[caster]?["position"].Point() ?? default;
            Vector3 origin = feet + Vector3.up * WorldData.SpellOriginHeight;
            JToken action = applied?.FirstOrDefault(candidate => candidate["kind"].Text() == "cast" &&
                candidate["action_id"].Text() == id && candidate["spell"].Text() == spell);
            string target = action?["target"].Text() ?? "";
            Vector3 direction = (action?["direction"] ?? action?["aim_ray"]).Point();
            if (direction == Vector3.zero)
            {
                Vector3 aim = action?["aim"].Point() ?? default;
                if (action?["aim"] is not JArray)
                    aim = entities[target] is JObject named ? WorldView.SpellTargetCenter(named) : origin + eyes.transform.forward;
                direction = aim - origin;
            }
            direction.Normalize();
            float effort = details["effort"].Number(0.65f);
            float reach = spell == "lightning" ? 22 + 12 * effort : 12 + 8 * effort;
            reach = Mathf.Clamp(action?["reach"].Number(reach) ?? reach, 0, reach);
            Ray path = new(origin, direction);
            Vector3 end = path.GetPoint(view.TerrainDistance(path, reach));
            JToken contact = events.FirstOrDefault(eventItem => eventItem["kind"].Text() == "spell_hit" &&
                eventItem["details"]?["action_id"].Text() == id && eventItem["details"]?["spell"].Text() == spell);
            end = contact?["details"]?["position"].Point(end) ?? end;
            Vector3 right = Vector3.Cross(Vector3.up, Vector3.ProjectOnPlane(direction, Vector3.up)).normalized;
            Vector3 hand = feet + Vector3.up * 0.83f + right * 0.36f;
            view.PlaySpell(hand, end, spell);
        }

        private void StartEncounterVideo(JObject item, JToken details)
        {
            string target = details["target_id"].Text();
            int tick = (int)details["death_tick"];
            JToken entity = snapshot["entities"]?[target];
            if (item["world_id"].Text() != snapshot["world_id"].Text() || snapshot["tick"].Number() != tick
                || entity == null || entity["alive"].Flag(true) || entity["death_cause"].Text() != "encounter"
                || entity["death_tick"].Number() != tick || !playedEncounters.Add(target + ":" + tick))
                return;
            view.Render(snapshot, snapshot, 0, Rotation, flight, zoom: cameraZoom);
            string path = File.Exists(videoPath) ? videoPath : DefaultEncounterVideoPath();
            if (!File.Exists(path))
            {
                notice = "三人相遇，墨蛟已死 · 缺少过场视频";
                Debug.LogWarning(notice);
                return;
            }
            showingVideo = true;
            view.SetAudioPaused(true);
            video.url = new Uri(Path.GetFullPath(path)).AbsoluteUri;
            videoDeadline = Time.realtimeSinceStartupAsDouble + 8;
            SyncCursor();
            Debug.Log($"墨蛟相遇过场开始加载（第 {tick} 步）");
            video.Prepare();
        }

        private static string DefaultEncounterVideoPath()
        {
            string relative = Path.Combine("encounters", "mo-jiao-encounter.mp4");
            string bundled = Path.Combine(Application.streamingAssetsPath, relative);
            return Application.isEditor && !File.Exists(bundled)
                ? Path.Combine(Application.dataPath, "..", "..", "assets", relative)
                : bundled;
        }

        private void FailVideo(string message)
        {
            if (!showingVideo)
                return;
            notice = message;
            Debug.LogWarning(notice);
            EndVideo();
        }

        private void EndVideo()
        {
            video.Stop();
            showingVideo = false;
            view.SetAudioPaused(false);
            nextStep = Time.realtimeSinceStartupAsDouble;
            SyncCursor();
        }

        private void SubmitPreparation(string text, bool shortcut)
        {
            if (prepared != null || string.IsNullOrWhiteSpace(text))
                return;
            if (shortcut && (!ShortcutBindings.CanBind(chosenKey) || bindings.Taken(chosenKey, editing)))
            {
                notice = "请先选择未占用的键";
                return;
            }
            try
            {
                client ??= new WorldClient();
                preparation = new Preparation { BindingIndex = editing, BindingKey = chosenKey, Text = text,
                    Context = shortcut ? null : AimContext(), Opened = shortcut ? null : openedAim,
                    Id = shortcut ? 0 : ++requestId };
                if (!shortcut)
                    CloseCommand();
                prepared = client.Call(new JObject { ["op"] = "prepare", ["text"] = text });
                notice = "正在检查指令…";
            }
            catch (Exception error)
            {
                notice = error.Message;
            }
        }

        private void PollPreparation()
        {
            if (prepared == null || !prepared.IsCompleted)
                return;
            try
            {
                var result = prepared.GetAwaiter().GetResult();
                if (!result["ok"].Flag() || result["template"] is not JArray template || !ShortcutBindings.Valid(template))
                {
                    notice = result["error"].Text("指令模板无法保存");
                    return;
                }
                if (preparation.Context == null)
                {
                    bindings.Apply(preparation.BindingIndex, preparation.BindingKey, preparation.Text, template);
                    templatePreview = Preview(template);
                    notice = "已保存 · " + preparation.Text;
                    editing = -2;
                }
                else
                    Dispatch(template, preparation.Text, preparation);
            }
            catch (Exception error)
            {
                notice = error.Message;
            }
            finally
            {
                prepared = null;
                preparation = null;
            }
        }

        private static string Preview(JArray list) => string.Join(" → ", list.Select(action => action["kind"].Text() switch
        {
            "toggle_flight" => "开关御剑",
            "cast" => (action["spell"].Text() == "lightning" ? "引雷" : "剑气") + "（按下时的准星）",
            "wait_for_hit" => "等待本次命中",
            "set_weather" => (action["scope"].Text() == "global" ? "全域" : "当前区域") +
                (action["goal"].Text() == "rain" ? "降雨" : "放晴"),
            "summon" => "召唤" + WorldData.Entity(action["target"].Text()),
            _ => action["kind"].Text()
        }));

        private void OnFailure(string error)
        {
            Debug.LogError("WorldModel: " + error);
            pending = null;
            client?.Dispose();
            client = null;
            live = starting = typing = false;
            snapshot = previous = null;
            if (smokeRun)
                Application.Quit(1);
            notice = error;
            menu = true;
            SyncCursor();
        }

        private void CloseCommand()
        {
            typing = false;
            SyncCursor();
        }

        private void SyncCursor()
        {
            bool capture = live && !starting && !menu && !controls && !typing && !showingVideo && !smokeRun;
            if (!capture)
                orbiting = false;
            Cursor.lockState = capture ? CursorLockMode.Locked : CursorLockMode.None;
            Cursor.visible = !capture;
        }

        private void OnApplicationFocus(bool focus)
        {
            if (focus)
                SyncCursor();
            else
                orbiting = false;
        }

        private void OnDestroy()
        {
            client?.Dispose();
            view?.Release();
            Cursor.lockState = CursorLockMode.None;
            Cursor.visible = true;
        }

        private void BeginSmokeTest()
        {
            smokeRun = true;
            if (!Application.isEditor)
                Application.runInBackground = true;
            smokeDeadline = Time.realtimeSinceStartupAsDouble + 85;
            smokeKeyboard = InputSystem.AddDevice<Keyboard>();
            InputSystem.EnableDevice(smokeKeyboard);
            try
            {
                AssertBindings();
                AssertThirdPersonAim();
                bindings = new ShortcutBindings(Path.Combine(Application.temporaryCachePath, Guid.NewGuid() + ".json"));
                videoPath = "";
                smokeKeyboard.MakeCurrent();
                Debug.Log("WorldModel smoke: shortcut persistence OK");
                StartWorld();
            }
            catch (Exception error)
            {
                Debug.LogError("WorldModel smoke: " + error);
                Application.Quit(1);
            }
        }

        private static void AssertBindings()
        {
            string temp = Path.Combine(Application.temporaryCachePath, Guid.NewGuid() + ".json");
            var check = new ShortcutBindings(temp);
            try
            {
                if (check.Items[0].Key != Key.Q || check.Items[1].Key != Key.E || !check.Taken(Key.E, 0) ||
                    ShortcutBindings.CanBind(Key.W))
                    throw new Exception("默认键位或冲突检查异常");
                check.Apply(0, Key.G, check.Items[0].Text, check.Items[0].Template);
                check.Apply(1, Key.Z, check.Items[1].Text, check.Items[1].Template);
                var reloaded = new ShortcutBindings(temp);
                if (reloaded.Items[0].Key != Key.G || reloaded.Items[1].Key != Key.Z)
                    throw new Exception("改键后重新加载失败");
            }
            finally
            {
                File.Delete(temp);
            }
        }

        private void AssertThirdPersonAim()
        {
            var slope = new JArray();
            for (int row = 0; row < 9; row++)
                slope.Add(new JArray(Enumerable.Repeat(row == 6 ? 6 : 0, 9)));
            view.Reset(new JObject { ["terrain"] = new JObject
            {
                ["origin_xz"] = new JArray(-8, -8), ["spacing"] = 2, ["heights"] = slope
            } });
            var player = new JObject { ["position"] = WorldData.ProtocolPoint(new Vector3(0, 0.5f, 6)) };
            var entities = new JObject { ["han-li"] = player };
            var frame = new JObject { ["entities"] = entities };
            view.Render(frame, null, 0, Quaternion.identity, true);
            float openDistance = 6 - eyes.transform.position.z;
            Vector3 seen = eyes.transform.position + eyes.transform.forward * 8;
            Vector3 shift = Vector3.right * 0.3f;
            entities["fox-1"] = new JObject
            {
                ["kind"] = "fire_fox", ["position"] = WorldData.ProtocolPoint(seen - Vector3.up * 0.15f)
            };
            var next = (JObject)frame.DeepClone();
            next["entities"]["fox-1"]["position"] = WorldData.ProtocolPoint(seen - Vector3.up * 0.15f + shift);
            view.Render(frame, next, 0, Quaternion.identity, true);
            Vector3 origin = player["position"].Point() + Vector3.up * 0.42f;
            Vector3 direction = view.AimFromPlayer(next, out string target);
            if (target != "fox-1" || Vector3.Cross(direction, (seen + shift - origin).normalized).magnitude > 0.005f)
                throw new Exception("第三人称准星没有从韩立的位置对准移动中的可见目标");

            entities.Remove("fox-1");
            player["position"] = WorldData.ProtocolPoint(new Vector3(0, 0.5f, 0));
            view.Render(frame, null, 0, Quaternion.identity, true);
            float blockedDistance = -eyes.transform.position.z;
            if (openDistance < 4 || blockedDistance >= 3)
                throw new Exception("后方山坡没有收近镜头");
            player["position"] = WorldData.ProtocolPoint(new Vector3(0, 0.5f, 6));
            view.Render(frame, null, 0, Quaternion.identity, true);
            if (6 - eyes.transform.position.z >= openDistance - 0.005f)
                throw new Exception("镜头脱离地形遮挡时没有平滑拉回");

            view.Render(frame, null, 0, Quaternion.Euler(0, 180, 0), true);
            Vector3 hidden = new(eyes.transform.position.x, eyes.transform.position.y - 0.15f, -7);
            entities["fox-1"] = new JObject { ["kind"] = "fire_fox", ["position"] = WorldData.ProtocolPoint(hidden) };
            view.Render(frame, null, 0, Quaternion.Euler(0, 180, 0), true);
            view.AimFromPlayer(frame, out target);
            if (target != null)
                throw new Exception("第三人称准星选中了山坡背后的目标");
            Debug.Log("WorldModel smoke: follow camera avoids terrain and crosshair aims from Han Li");
        }

        private void AdvanceSmokeTest()
        {
            if (Time.realtimeSinceStartupAsDouble > smokeDeadline)
            {
                float altitude = snapshot?["entities"]?["han-li"]?["position"].Point().y ?? 0;
                Debug.LogError($"WorldModel smoke: timed out, phase={smokePhase}, flight={flight}, " +
                    $"cast={smokeCast}, altitude={altitude:0.000}, initial={smokeAltitude:0.000}");
                smokeRun = false;
                Application.Quit(1);
                return;
            }
            if (snapshot == null || starting)
                return;
            Vector3 player = snapshot["entities"]["han-li"]["position"].Point();
            int tick = (int)snapshot["tick"];
            string dragonDeath = snapshot["entities"]["mo-jiao"]?["death_cause"].Text();
            switch (smokePhase)
            {
                case 0:
                    if (!SmokePlayerInView(player))
                        return;
                    string screenshot = Environment.GetEnvironmentVariable("WORLDMODEL_SMOKE_SCREENSHOT");
                    if (!string.IsNullOrEmpty(screenshot))
                        ScreenCapture.CaptureScreenshot(screenshot);
                    smokeStart = player;
                    InputSystem.QueueStateEvent(smokeKeyboard, new KeyboardState(Key.W));
                    break;
                case 1 when Vector2.Distance(new Vector2(player.x, player.z), new Vector2(smokeStart.x, smokeStart.z)) > 0.2f:
                    Debug.Log("WorldModel smoke: W moved Han Li without E");
                    InputSystem.QueueStateEvent(smokeKeyboard, new KeyboardState(Key.E));
                    smokeTick = tick;
                    break;
                case 2 when !flight && tick >= smokeTick + 6:
                    InputSystem.QueueStateEvent(smokeKeyboard, new KeyboardState(Key.Digit3));
                    break;
                case 3 when recentSummons.ContainsKey("nangong-wan"):
                    InputSystem.QueueStateEvent(smokeKeyboard, new KeyboardState(Key.Digit4));
                    break;
                case 4 when dragonDeath == "encounter":
                    if (!SmokeSummonInView("nangong-wan") || !SmokeSummonInView("mo-jiao"))
                    {
                        Debug.LogError("WorldModel smoke: summoned actors were outside the viewport");
                        smokeRun = false;
                        Application.Quit(1);
                        return;
                    }
                    Debug.Log("WorldModel smoke: 3 and 4 summoned both characters into the viewport, including the defeated dragon");
                    smokeAltitude = player.y;
                    InputSystem.QueueStateEvent(smokeKeyboard, new KeyboardState(Key.Q, Key.E, Key.Space));
                    break;
                case 5 when smokeCast && flight && player.y - smokeAltitude > 0.12f:
                    if (!SmokePlayerInView(player))
                        return;
                    InputSystem.QueueStateEvent(smokeKeyboard, new KeyboardState());
                    Debug.Log("WorldModel smoke: Q emitted sword_qi; E enabled F-driven flight and Space raised altitude");
                    Debug.Log("WORLDMODEL_SMOKE_OK");
                    smokeRun = false;
                    Application.Quit();
                    break;
                default:
                    return;
            }
            smokePhase++;
        }

        private bool SmokeSummonInView(string id)
        {
            return view.TryGetActorViewport(id, out _);
        }

        private bool SmokePlayerInView(Vector3 player)
        {
            if (view.TryGetActorViewport("han-li", out Vector3 body) && body.y < 0.58f &&
                Vector3.Dot(player - eyes.transform.position, eyes.transform.forward) > 0.25f)
                return true;
            Debug.LogError("WorldModel smoke: Han Li must be visible in front of the follow camera");
            smokeRun = false;
            Application.Quit(1);
            return false;
        }
    }
}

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
    public sealed class S3Game : MonoBehaviour
    {
        const long InitialSeed = 4611686020453509204L;
        [SerializeField] Camera sceneCamera;
        [SerializeField] Light sun;
        [SerializeField] Shader groundShader, waterShader, objectShader, mistShader, boltShader, skyShader, grassShader;

        readonly Queue<JObject> inputs = new();
        Material ground, water, sky, previousSky, grass;
        S3ChunkStream stream;
        S3WorldLoop loop;
        S3FlightCamera cameraRig;
        S3WorldViews views;
        S3Effects effects;
        S3Qa qa;
        S3VideoCapture video;
        bool flying, boost, crouch, run, panel, reposition = true, referenceOnly;
        Vector3 movement;
        string seedText = InitialSeed.ToString(CultureInfo.InvariantCulture);
        string savePath, status = "";
        int previousVsync;
        bool previousBackground;
        Font font;
        GUIStyle title, body, button, field;
        double pumpMs, syncMs, playerMs;

        void Awake()
        {
            previousVsync = QualitySettings.vSyncCount;
            previousBackground = Application.runInBackground;
            QualitySettings.vSyncCount = 0;
            Application.targetFrameRate = -1;
            var cameraData = sceneCamera.GetUniversalAdditionalCameraData();
            cameraData.requiresDepthTexture = false;
            cameraData.requiresColorTexture = false;
            savePath = Path.Combine(Application.persistentDataPath, "山海存档.json");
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
            referenceOnly = Array.IndexOf(Environment.GetCommandLineArgs(), "-s3Reference") >= 0;
            qa = S3Qa.FromArguments();
            if (qa != null) Application.runInBackground = true;
            Begin(InitialSeed);
            var args = Environment.GetCommandLineArgs();
            var record = Array.IndexOf(args, "-s3QaVideo");
            var output = Array.IndexOf(args, "-s3Qa");
            if (qa != null && record >= 0 && record + 1 < args.Length && output >= 0 && output + 1 < args.Length)
                video = new S3VideoCapture(this, args[output + 1], args[record + 1]);
        }

        void Begin(long seed)
        {
            loop?.Dispose();
            stream?.Dispose();
            views?.Dispose();
            effects?.Dispose();
            effects = new S3Effects(transform, mistShader, boltShader);
            views = new S3WorldViews(transform, objectShader, ground);
            stream = new S3ChunkStream(transform, ground, water, grass);
            loop = new S3WorldLoop(stream, seed, referenceOnly);
            loop.SnapshotReceived += UpdateViews;
            if (qa != null)
            {
                loop.SnapshotReceived += qa.Observe;
                loop.StepSent += qa.Action;
                loop.ControlReceived += qa.ControlResult;
                qa.ViewProbe = views.Evidence;
                qa.Control = loop.Enqueue;
            }
            inputs.Clear();
            flying = false;
            reposition = true;
        }

        void Update()
        {
            var started = Stopwatch.GetTimestamp();
            syncMs = 0;
            if (qa == null) ReadInput();
            loop.Pump(Time.realtimeSinceStartupAsDouble, qa == null ? Actions : qa.Inputs);
            pumpMs = Milliseconds(started);
            qa?.Frame(loop, effects.TransientCount, pumpMs, syncMs, playerMs);
            if (loop.Error != null && !panel) SetPanel(true);
        }

        void LateUpdate()
        {
            if (!loop.Ready) return;
            var started = Stopwatch.GetTimestamp();
            var now = Time.realtimeSinceStartupAsDouble;
            var state = loop.Clock.Latest;
            var position = loop.Clock.SamplePosition(now);
            Shader.SetGlobalVector("_S3WorldCenter", position);
            var velocity = S3Wire.ToUnity(state["player"]["vel"]);
            views.RenderPlayer(position, state["player"], velocity, loop.Clock.SampleWind(now), now);
            qa?.FrameCamera(cameraRig, state, Time.unscaledDeltaTime);
            cameraRig.Follow(position, Time.unscaledDeltaTime, reposition);
            reposition = false;
            playerMs = Milliseconds(started);
        }

        static double Milliseconds(long started) => (Stopwatch.GetTimestamp() - started) * 1000.0 / Stopwatch.Frequency;

        void ReadInput()
        {
            var keyboard = Keyboard.current;
            if (keyboard == null) return;
            if (keyboard.escapeKey.wasPressedThisFrame) SetPanel(!panel);
            movement = Vector3.zero;
            boost = crouch = run = false;
            if (panel || !loop.Ready) return;

            if (Mouse.current != null)
            {
                var rotation = Mouse.current.rightButton.isPressed ? Mouse.current.delta.ReadValue() : Vector2.zero;
                cameraRig.Rotate(rotation, Mouse.current.scroll.ReadValue().y);
                var targeted = Aim(out var aim);
                if (targeted && Mouse.current.leftButton.isPressed)
                    Queue("fire", position: sceneCamera.transform.position,
                        vector: aim - sceneCamera.transform.position, amount: 4200, source: "player", coalesce: true);
                if (targeted && keyboard.xKey.wasPressedThisFrame) Queue("water", position: aim, amount: 18);
                if (targeted && keyboard.tKey.wasPressedThisFrame) Queue("lightning", position: aim);
                if (keyboard.rKey.wasPressedThisFrame && views.TargetUnderCrosshair(sceneCamera, out var strike))
                    Queue("impact", strike.Replace(":rock_fuel:", ":trial_rock:"), amount: 80000, source: "player");
                if (keyboard.eKey.wasPressedThisFrame)
                {
                    var carried = views.Carried;
                    if (carried != null)
                        Queue("throw", carried, vector: (sceneCamera.transform.forward + Vector3.up * .35f).normalized, amount: 20);
                    else if (views.TargetUnderCrosshair(sceneCamera, out var name))
                        Queue("pickup", name, source: "player");
                }
            }

            if (keyboard.fKey.wasPressedThisFrame)
            {
                flying = !flying;
                if (!flying) Queue("land", "player");
            }
            if (!flying && keyboard.spaceKey.wasPressedThisFrame) Queue("jump", "player");
            if (keyboard.digit1Key.wasPressedThisFrame) Queue("weather", vector: Vector3.zero);
            if (keyboard.digit2Key.wasPressedThisFrame) Queue("weather", vector: new Vector3(.85f, 0, 0));
            if (keyboard.digit3Key.wasPressedThisFrame) Queue("weather", vector: new Vector3(1, 1, 0));
            if (keyboard.gKey.wasPressedThisFrame) Queue("wind", vector: cameraRig.Forward * 36, source: "player");
            if (keyboard.hKey.wasPressedThisFrame) Queue("wind", vector: cameraRig.Forward * -36, source: "player");
            if (keyboard.f5Key.wasPressedThisFrame) Save();
            if (keyboard.f9Key.wasPressedThisFrame) Load();

            float horizontal = Axis(keyboard.aKey.isPressed, keyboard.dKey.isPressed);
            float vertical = Axis(keyboard.sKey.isPressed, keyboard.wKey.isPressed);
            bool shift = keyboard.leftShiftKey.isPressed;
            bool ctrl = keyboard.leftCtrlKey.isPressed;
            movement = cameraRig.Forward * vertical + Vector3.Cross(Vector3.up, cameraRig.Forward) * horizontal;
            if (flying) movement.y = Axis(ctrl, keyboard.spaceKey.isPressed);
            movement = Vector3.ClampMagnitude(movement, 1);
            boost = shift;
            crouch = ctrl;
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
            var mode = flying ? "fly" : crouch ? "crouch" : run ? "run" : "move";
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

        void Save()
        {
            Directory.CreateDirectory(Application.persistentDataPath);
            loop.Enqueue(new JObject { ["op"] = "save", ["path"] = savePath });
        }

        void Load()
        {
            if (!File.Exists(savePath)) return;
            loop.Enqueue(new JObject { ["op"] = "load", ["path"] = savePath });
            reposition = true;
            flying = false;
        }

        void SetPanel(bool open)
        {
            panel = open;
            Cursor.visible = true;
        }

        void OnGUI()
        {
            if (!panel && Event.current.type != EventType.Repaint) return;
            if (title == null)
            {
                font = Font.CreateDynamicFontFromOSFont("Arial Unicode MS", 18);
                title = new GUIStyle(GUI.skin.label) { font = font, fontSize = 32 };
                body = new GUIStyle(GUI.skin.label) { font = font, fontSize = 14, wordWrap = true };
                button = new GUIStyle(GUI.skin.button) { font = font, fontSize = 15 };
                field = new GUIStyle(GUI.skin.textField) { font = font, fontSize = 17 };
            }
            GUI.Label(new Rect(24, 18, 310, 50), "山海 · 自然物理试玩", title);
            GUI.Label(new Rect(26, 68, 610, 46),
                "WASD 行走  Shift 奔跑／疾飞  空格 跳跃／上升  Ctrl 蹲伏／下降\nF 御剑  右键转镜  E 拾取／投掷  Esc 选项", body);
            GUI.Label(new Rect(26, 116, 540, 28), "1 晴  2 雨  3 雷暴  T 引雷  G／H 转风  左键 火流  X 泼水  R 重击", body);
            if (loop.Ready)
            {
                GUI.Label(new Rect(26, 145, 430, 28), $"{status}   区块 {loop.LoadedChunks}   {loop.Notice}", body);
                GUI.Label(new Rect(Screen.width * .5f - 4, Screen.height * .5f - 10, 20, 20), "·", body);
            }
            else GUI.Label(new Rect(26, 145, 430, 28), "正在载入脚下区块…", body);
            if (!panel) return;

            GUILayout.BeginArea(new Rect(24, 190, 390, 445), GUI.skin.box);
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
                if (!referenceOnly && GUILayout.Button("切换环境与物理的参考推演", button))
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
            loop?.Dispose();
            stream?.Dispose();
            views?.Dispose();
            effects?.Dispose();
            video?.Dispose();
            qa?.Dispose();
            RenderSettings.skybox = previousSky;
            if (sky) Destroy(sky);
            if (grass) Destroy(grass);
            if (ground) Destroy(ground);
            if (water) Destroy(water);
            if (font) Destroy(font);
        }
    }
}

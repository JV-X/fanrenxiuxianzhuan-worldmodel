using System.Globalization;
using System.IO;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.InputSystem;

namespace S3
{
    public sealed partial class S3Game
    {
        enum DeathChoice { None, Loading, DeadSave, LoadFailed, ConfirmRestart }
        DeathChoice deathChoice;
        GUIStyle deathTitle, deathBody;
        bool PlayerDead => loop?.Clock.Latest?["player"]?["health"]?.Value<float>() <= 0f;

        void ReadDeathInput()
        {
            movement = Vector3.zero;
            flying = boost = crouch = run = selectingEvent = false;
            inputs.Clear();
            cultivationNotice = "";
            SetPanel(false);

            var keyboard = Keyboard.current;
            if (keyboard == null || (deathChoice == DeathChoice.Loading && loop.Error == null)) return;
            if (deathChoice == DeathChoice.ConfirmRestart)
            {
                if (keyboard.escapeKey.wasPressedThisFrame) deathChoice = DeathChoice.None;
                else if (keyboard.enterKey.wasPressedThisFrame || keyboard.numpadEnterKey.wasPressedThisFrame)
                    RestartAfterDeath();
                return;
            }
            if (keyboard.f9Key.wasPressedThisFrame) LoadAfterDeath();
            else if (keyboard.rKey.wasPressedThisFrame) deathChoice = DeathChoice.ConfirmRestart;
        }

        void LoadAfterDeath()
        {
            if (!File.Exists(savePath) || loop.Error != null) return;
            deathChoice = DeathChoice.Loading;
            loop.ControlReceived += DeathLoadResult;
            Load();
        }

        void DeathLoadResult(string operation, bool succeeded)
        {
            if (operation != "load") return;
            loop.ControlReceived -= DeathLoadResult;
            if (!succeeded) deathChoice = DeathChoice.LoadFailed;
            // ControlReceived 早于 Clock 更新，须等读取的快照抵达后再判定。
            else loop.SnapshotReceived += CheckDeathSave;
        }

        void CheckDeathSave(JObject snapshot)
        {
            loop.SnapshotReceived -= CheckDeathSave;
            deathChoice = PlayerDead ? DeathChoice.DeadSave : DeathChoice.None;
        }

        void RestartAfterDeath()
        {
            var seed = loop.Clock.Latest.Value<long?>("seed") ?? InitialSeed;
            seedText = seed.ToString(CultureInfo.InvariantCulture);
            deathChoice = DeathChoice.None;
            Begin(seed);
        }

        void DrawDeath()
        {
            deathTitle ??= new GUIStyle(title)
            {
                alignment = TextAnchor.MiddleCenter, fontSize = 30,
                normal = { textColor = new Color(1f, .84f, .57f) },
            };
            deathBody ??= new GUIStyle(body)
            {
                alignment = TextAnchor.MiddleCenter, fontSize = 16, wordWrap = true,
                normal = { textColor = new Color(.9f, .94f, .92f) },
            };
            var inverse = GUI.matrix.inverse;
            var origin = inverse.MultiplyPoint3x4(Vector3.zero);
            var edge = inverse.MultiplyPoint3x4(new Vector3(Screen.width, Screen.height));
            var screen = Rect.MinMaxRect(origin.x, origin.y, edge.x, edge.y);
            var x = screen.center.x - 248;
            var y = screen.center.y - 108;
            var tint = GUI.color;
            GUI.color = new Color(.015f, .03f, .045f, .62f);
            GUI.DrawTexture(screen, Texture2D.whiteTexture);
            GUI.color = new Color(.055f, .11f, .125f, .97f);
            GUI.DrawTexture(new Rect(x, y, 496, 216), Texture2D.whiteTexture);
            GUI.color = tint;

            bool confirm = deathChoice == DeathChoice.ConfirmRestart;
            bool loading = deathChoice == DeathChoice.Loading && loop.Error == null;
            bool canLoad = loop.Error == null && File.Exists(savePath);
            var message = deathChoice switch
            {
                DeathChoice.ConfirmRestart => "将放弃本次未保存的进度，使用相同种子重新开局。\n原存档会保留，直到你主动保存。",
                _ when loop.Error != null => "世界运行中断，请重新开局。原存档会保留。",
                DeathChoice.Loading => "正在读取存档…",
                DeathChoice.LoadFailed => "读取失败，请检查存档或重新开局。原存档会保留。",
                DeathChoice.DeadSave => "存档中的角色已身亡。请重新开局，原存档会保留。",
                _ when !canLoad => "没有可读取的存档。请重新开局。",
                _ => "生命已耗尽。读取上次存档，或重新开局。",
            };
            GUI.Label(new Rect(x + 24, y + 22, 448, 44), confirm ? "确认重新开局？" : "身陨", deathTitle);
            GUI.Label(new Rect(x + 24, y + 70, 448, 54), message, deathBody);
            var left = new Rect(x + 32, y + 146, 208, 42);
            var right = new Rect(x + 256, y + 146, 208, 42);
            if (confirm)
            {
                if (GUI.Button(left, "取消  Esc", button)) deathChoice = DeathChoice.None;
                if (GUI.Button(right, "确认开局  Enter", button)) RestartAfterDeath();
                return;
            }
            var enabled = GUI.enabled;
            GUI.enabled = enabled && canLoad && !loading;
            if (GUI.Button(left, "读取存档  F9", button)) LoadAfterDeath();
            GUI.enabled = enabled && !loading;
            if (GUI.Button(right, "重新开局  R", button)) deathChoice = DeathChoice.ConfirmRestart;
            GUI.enabled = enabled;
        }
    }
}

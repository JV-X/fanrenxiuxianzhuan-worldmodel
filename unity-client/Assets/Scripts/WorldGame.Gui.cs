using System;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;

namespace WorldModel
{
    public sealed partial class WorldGame
    {
        private static readonly Color Ink = new(0.027f, 0.055f, 0.057f, 0.96f);
        private static readonly Color Jade = new(0.63f, 0.87f, 0.77f);
        private static readonly Color Muted = new(0.72f, 0.79f, 0.77f);

        private void MakeStyles()
        {
            if (title != null)
                return;
            font = Resources.Load<Font>("Fonts/WorldModelHan");
            if (font != null)
                GUI.skin.font = font;
            title = new GUIStyle(GUI.skin.label) { fontSize = 24, fontStyle = FontStyle.Bold };
            title.normal.textColor = Jade;
            dim = new GUIStyle(GUI.skin.label) { wordWrap = true };
            dim.normal.textColor = Muted;
            textField = new GUIStyle(GUI.skin.textField) { padding = new RectOffset(8, 8, 6, 6) };
        }

        private void OnGUI()
        {
            if (showingVideo)
            {
                if (Event.current.type == EventType.Repaint)
                {
                    var screen = new Rect(0, 0, Screen.width, Screen.height);
                    DrawRect(screen, Color.black);
                    if (video.isPrepared && video.frame >= 0 && video.texture != null)
                        GUI.DrawTexture(screen, video.texture, ScaleMode.ScaleToFit, false);
                }
                return;
            }
            if (view == null)
                return;
            MakeStyles();
            var matrix = GUI.matrix;
            float scale = Mathf.Clamp(Mathf.Min(Screen.width / 1050f, Screen.height / 720f), 0.57f, 2.5f);
            GUI.matrix = Matrix4x4.Scale(new Vector3(scale, scale, 1));
            float width = Screen.width / scale;
            float height = Screen.height / scale;
            try
            {
                if (controls)
                    DrawSettings(width, height);
                else if (menu)
                    DrawWorldMenu(width, height);
                else if (typing)
                    DrawCommand(width, height);
                else if (live && !starting)
                    DrawLive(width, height);
                else
                {
                    var panel = new Rect(18, 18, Mathf.Min(570, width - 36), 105);
                    Panel(panel);
                    GUILayout.BeginArea(Inner(panel));
                    GUILayout.Label(notice, dim);
                    if (!starting && GUILayout.Button("创建山域")) menu = true;
                    GUILayout.EndArea();
                }
            }
            finally
            {
                GUI.matrix = matrix;
            }
        }

        private void DrawLive(float width, float height)
        {
            if (orbiting)
            {
                DrawBottomHint(width, height, 310, "滚轮缩放 · 松开右键恢复瞄准");
                return;
            }

            DrawStatus(width);

            foreach (var summon in recentSummons)
                if (Time.unscaledTime < summon.Value && view.TryGetActorViewport(summon.Key, out Vector3 point))
                {
                    string label = WorldData.Entity(summon.Key);
                    if (snapshot["entities"]?[summon.Key]?["alive"].Flag(true) == false)
                        label += "（已死）";
                    var content = new GUIContent(label);
                    float labelHeight = HudLabelHeight(dim, content, 105);
                    GUI.Label(new Rect(point.x * width - 41, (1 - point.y) * height - labelHeight - 11, 105, labelHeight), content, dim);
                }

            DrawRect(new Rect(width / 2 - 7, height / 2, 14, 1.4f), Jade);
            DrawRect(new Rect(width / 2, height / 2 - 7, 1.4f, 14), Jade);
            DrawBottomHint(width, height, 900, string.Join("    ", bindings.Items.Take(7)
                .Select(b => ShortcutBindings.KeyName(b.Key) + "  " + b.Text)));
        }

        private void DrawStatus(float width)
        {
            const float margin = 18;
            const float padding = 12;
            const float spacing = 4;
            var player = snapshot["entities"]["han-li"];
            var region = new GUIContent(WorldData.Region(player["region"].Text()));
            var time = new GUIContent($"世界 {snapshot["stepped_seconds"].Number():0.0}s");
            var status = new GUIContent($"伤势 {player["injury"].Number():P0}  ·  {(flight ? "御剑中" : "悬停")}  ·  {notice}");
            var hint = new GUIContent("右键绕看韩立 · 滚轮缩放");
            float panelWidth = Mathf.Min(630, width - margin * 2);
            float textWidth = panelWidth - padding * 2;
            float timeWidth = Mathf.Min(textWidth * 0.45f, Mathf.Ceil(dim.CalcSize(time).x));
            float regionWidth = textWidth - timeWidth - spacing;
            float headerHeight = Mathf.Max(HudLabelHeight(title, region, regionWidth), HudLabelHeight(dim, time, timeWidth));
            float statusHeight = HudLabelHeight(dim, status, textWidth);
            float hintHeight = HudLabelHeight(dim, hint, textWidth);
            float panelHeight = headerHeight + statusHeight + hintHeight + spacing * 2 + padding * 2;
            var panel = new Rect(margin, margin, panelWidth, panelHeight);
            Panel(panel);

            Rect inner = Inner(panel, padding);
            GUI.Label(new Rect(inner.x, inner.y, regionWidth, headerHeight), region, title);
            GUI.Label(new Rect(inner.xMax - timeWidth, inner.y, timeWidth, headerHeight), time, dim);
            float statusY = inner.y + headerHeight + spacing;
            GUI.Label(new Rect(inner.x, statusY, textWidth, statusHeight), status, dim);
            GUI.Label(new Rect(inner.x, statusY + statusHeight + spacing, textWidth, hintHeight), hint, dim);
        }

        private void DrawBottomHint(float width, float height, float maxWidth, string text)
        {
            const float margin = 18;
            const float padding = 7;
            float panelWidth = Mathf.Min(width - margin * 2, maxWidth);
            var content = new GUIContent(text);
            float panelHeight = HudLabelHeight(dim, content, panelWidth - padding * 2) + padding * 2;
            var panel = new Rect(margin, height - margin - panelHeight, panelWidth, panelHeight);
            Panel(panel);
            GUI.Label(Inner(panel, padding), content, dim);
        }

        private static float HudLabelHeight(GUIStyle style, GUIContent content, float width)
        {
            return Mathf.Ceil(Mathf.Max(style.CalcHeight(content, width), style.lineHeight)) + 4;
        }

        private void DrawWorldMenu(float width, float height)
        {
            var panel = Center(width, height, 620, 365);
            Panel(panel);
            GUILayout.BeginArea(Inner(panel));
            GUILayout.BeginHorizontal();
            GUILayout.Label("创建山域", title);
            GUILayout.FlexibleSpace();
            if (live && GUILayout.Button("继续游戏", GUILayout.Width(95))) { menu = false; SyncCursor(); }
            GUILayout.EndHorizontal();
            GUILayout.Space(7);
            GUILayout.Label("选择开局");
            scenario = GUILayout.SelectionGrid(scenario, ScenarioNames, 3);
            GUILayout.Space(5);
            GUILayout.BeginHorizontal();
            GUILayout.Label("世界种子", GUILayout.Width(85));
            seed = GUILayout.TextField(seed, 19, textField);
            if (GUILayout.Button("随机", GUILayout.Width(78))) seed = UnityEngine.Random.Range(1, int.MaxValue).ToString();
            GUILayout.EndHorizontal();
            GUILayout.BeginHorizontal();
            GUILayout.Label("相遇视频", GUILayout.Width(85));
            string path = GUILayout.TextField(videoPath, 512, textField);
            if (path != videoPath)
            {
                videoPath = path;
                PlayerPrefs.SetString("EncounterVideo", videoPath);
            }
            GUILayout.EndHorizontal();
            GUILayout.Label("默认播放内置过场。可填本地 MP4 路径更换视频。", dim);
            GUILayout.Space(10);
            GUILayout.BeginHorizontal();
            if (GUILayout.Button("进入实时试玩", GUILayout.Height(32)))
                StartWorld();
            if (GUILayout.Button("快捷键设置", GUILayout.Height(32)))
            { controls = true; menu = false; }
            GUILayout.EndHorizontal();
            GUILayout.Label(notice, dim);
            GUILayout.EndArea();
        }

        private void DrawSettings(float width, float height)
        {
            var panel = Center(width, height, 680, 555);
            Panel(panel);
            GUILayout.BeginArea(Inner(panel));
            GUILayout.BeginHorizontal();
            GUILayout.Label("快捷键设置", title);
            GUILayout.FlexibleSpace();
            if (GUILayout.Button("返回", GUILayout.Width(78))) { controls = false; acquiringKey = false; menu = !live; SyncCursor(); }
            GUILayout.EndHorizontal();
            keyScroll = GUILayout.BeginScrollView(keyScroll, GUILayout.Height(229));
            for (int i = 0; i < bindings.Items.Count; i++)
            {
                var entry = bindings.Items[i];
                GUILayout.BeginHorizontal();
                GUILayout.Label(ShortcutBindings.KeyName(entry.Key), GUILayout.Width(54));
                GUILayout.Label(entry.Text, GUILayout.ExpandWidth(true));
                GUI.enabled = prepared == null;
                if (GUILayout.Button("编辑", GUILayout.Width(58))) Edit(i, entry.Key, entry.Text);
                if (GUILayout.Button("删除", GUILayout.Width(58)))
                {
                    try { bindings.Remove(i); editing = -2; acquiringKey = false; }
                    catch (Exception error) { notice = error.Message; }
                    GUI.enabled = true;
                    GUILayout.EndHorizontal();
                    break;
                }
                GUI.enabled = true;
                GUILayout.EndHorizontal();
            }
            GUILayout.EndScrollView();
            GUILayout.BeginHorizontal();
            GUI.enabled = prepared == null;
            if (GUILayout.Button("新增绑定", GUILayout.Width(120))) Edit(-1, Key.None, "");
            if (GUILayout.Button("恢复默认", GUILayout.Width(120)))
            {
                try { bindings.Reset(); editing = -2; acquiringKey = false; notice = "已恢复默认键位"; }
                catch (Exception error) { notice = error.Message; }
            }
            GUI.enabled = true;
            GUILayout.EndHorizontal();
            if (editing >= -1)
            {
                GUILayout.Space(9);
                GUILayout.BeginHorizontal();
                if (GUILayout.Button(acquiringKey ? "请按键…" : ShortcutBindings.KeyName(chosenKey), GUILayout.Width(120))
                    && prepared == null)
                {
                    acquiringKey = true;
                    GUI.FocusControl(null);
                }
                commandText = GUILayout.TextField(commandText, 250, textField);
                if (GUILayout.Button("检查并保存", GUILayout.Width(108)) && !acquiringKey)
                    SubmitPreparation(commandText, true);
                GUILayout.EndHorizontal();
                GUILayout.Label("例如：让这里下雨，再朝准星使重剑气", dim);
            }
            if (templatePreview.Length > 0) GUILayout.Label(templatePreview, dim);
            GUILayout.Label(notice, dim);
            GUILayout.EndArea();
        }

        private void Edit(int id, Key key, string text)
        {
            editing = id;
            chosenKey = key;
            commandText = text;
            templatePreview = "";
            acquiringKey = false;
        }

        private void DrawCommand(float width, float height)
        {
            var panel = new Rect(18, height - 135, Mathf.Min(width - 36, 720), 115);
            Panel(panel);
            GUILayout.BeginArea(Inner(panel));
            GUILayout.Label("输入指令", title);
            GUILayout.BeginHorizontal();
            GUI.SetNextControlName("世界指令");
            typedCommand = GUILayout.TextField(typedCommand, 250, textField);
            if (focusCommand && Event.current.type == EventType.Repaint)
            {
                GUI.FocusControl("世界指令");
                focusCommand = false;
            }
            var entry = Event.current;
            bool enter = entry.type == EventType.KeyDown && (entry.keyCode is KeyCode.Return or KeyCode.KeypadEnter);
            if (GUILayout.Button("执行", GUILayout.Width(80)) || enter)
            {
                if (enter) entry.Use();
                SubmitPreparation(typedCommand, false);
            }
            GUILayout.EndHorizontal();
            GUILayout.Label("例如：引雷、全域下雨、召唤南宫婉", dim);
            GUILayout.EndArea();
        }

        private static Rect Center(float width, float height, float w, float h) =>
            new((width - Mathf.Min(w, width - 36)) / 2, (height - h) / 2, Mathf.Min(w, width - 36), h);

        private static Rect Inner(Rect rect, float padding = 12) =>
            new(rect.x + padding, rect.y + padding, rect.width - padding * 2, rect.height - padding * 2);

        private static void Panel(Rect rect)
        {
            DrawRect(rect, Ink);
            DrawRect(new Rect(rect.x, rect.y, rect.width, 1), new Color(0.38f, 0.63f, 0.55f, 0.75f));
        }

        private static void DrawRect(Rect rect, Color color)
        {
            var previous = GUI.color;
            GUI.color = color;
            GUI.DrawTexture(rect, Texture2D.whiteTexture);
            GUI.color = previous;
        }
    }
}

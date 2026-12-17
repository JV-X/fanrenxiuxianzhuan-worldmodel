using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public sealed partial class S3Game
    {
        const float FullHealth = 100f;
        static readonly Color VitalPanel = new Color32(8, 21, 25, 235);
        static readonly Color VitalText = new Color32(244, 238, 214, 255);
        static readonly Color VitalGold = new Color32(236, 202, 135, 255);
        static readonly Color VitalTrack = new Color32(62, 77, 85, 255);
        static readonly Color HealthFill = new Color32(220, 66, 55, 255);
        static readonly Color ManaFill = new Color32(56, 182, 197, 255);
        static readonly Color VitalWarning = new Color32(255, 158, 126, 255);

        GUIStyle vitalLabel, vitalHeading, vitalValue;
        float? lastVitalHealth;
        float recentDamage, damageUntil;

        void ResetVitals()
        {
            lastVitalHealth = null;
            damageUntil = recentDamage = 0f;
        }

        void DrawVitals()
        {
            if (Event.current.type != EventType.Repaint || loop?.Clock.Latest is not JObject state ||
                state["player"]?["health"] is not JToken healthToken) return;

            var health = healthToken.Value<float>();
            var practice = state["cultivation"] as JObject;
            var realm = Mathf.Clamp(practice?.Value<int>("realm") ?? 0, 0, Realms.Length - 1);
            var mana = practice?.Value<float>("mana") ?? 0f;
            var cap = practice?.Value<int>("mana_cap") ?? 0;
            var now = Time.unscaledTime;
            if (lastVitalHealth is float previous && previous > health)
            {
                // 连续受伤时合并短时间内的损失，避免逐帧跳出零碎伤害。
                recentDamage = (now < damageUntil ? recentDamage : 0f) + (previous - health);
                damageUntil = now + 2.5f;
            }
            lastVitalHealth = health;

            if (vitalLabel == null)
            {
                vitalLabel = new GUIStyle(body)
                {
                    fontSize = 14, wordWrap = false, alignment = TextAnchor.MiddleLeft,
                    padding = new RectOffset(), normal = { textColor = VitalText }
                };
                vitalLabel.hover.textColor = VitalText;
                vitalHeading = new GUIStyle(vitalLabel) { fontSize = 16 };
                vitalValue = new GUIStyle(vitalLabel) { alignment = TextAnchor.MiddleRight };
            }

            var original = GUI.color;
            var low = health <= FullHealth * .4f;
            var progress = practice?.Value<double>("progress") ?? 0;
            var meditating = practice?.Value<bool>("meditating") == true;
            Ink(new Rect(18, 16, 282, 132), VitalPanel, 12);
            Ink(new Rect(32, 47, 254, 1), new Color(.85f,.71f,.45f,.55f), 0);
            GUI.color = VitalGold;
            GUI.Label(new Rect(32, 20, 180, 25), $"韩立   ·   {Realms[realm]}", vitalHeading);
            GUI.color = low || now < damageUntil ? VitalWarning : VitalGold;
            var warning = low ? (health <= 0 ? "身亡" : "气血告急") : meditating ? "吐纳中" : "";
            if (now < damageUntil) warning += $"  −{recentDamage:0.#}";
            GUI.Label(new Rect(138, 20, 148, 25), warning, vitalValue);
            GUI.color = Color.white;
            DrawVitalRow(52, "生命", health / FullHealth, $"{health:0.#} / {FullHealth:0}", HealthFill);
            DrawVitalRow(75, "灵力", cap > 0 ? mana / cap : 0, cap > 0 ? $"{mana:0.#} / {cap}" : "未引气", ManaFill);
            DrawVitalRow(98, "修为", (float)progress, $"{System.Math.Floor(progress * 1000) / 10:0.#}%", VitalGold);
            GUI.color = VitalGold;
            GUI.Label(new Rect(32, 121, 260, 22), realm == 0 ? "引气入道后可御剑飞行" : PracticeHint(), vitalLabel);
            GUI.color = original;
        }

        static void Ink(Rect rect, Color color, float radius)
        {
            GUI.DrawTexture(rect, Texture2D.whiteTexture, ScaleMode.StretchToFill, true, 0, color, 0, radius);
        }

        static void VitalRect(Rect bounds, Color color)
        {
            GUI.color = color;
            GUI.DrawTexture(bounds, Texture2D.whiteTexture);
        }

        void DrawVitalRow(float y, string label, float fraction, string amount, Color color)
        {
            GUI.Label(new Rect(32, y, 36, 20), label, vitalLabel);
            GUI.Label(new Rect(196, y, 90, 20), amount, vitalValue);
            var bar = new Rect(70, y + 5, 123, 10);
            Ink(bar, VitalTrack, 5);
            if (fraction <= 0) return;
            bar.width = Mathf.Max(2, bar.width * Mathf.Clamp01(fraction));
            Ink(bar, color, 5);
            Ink(new Rect(bar.x + 1, bar.y + 1, bar.width - 2, 3), new Color(1,1,1,.23f), 2);
        }
    }
}

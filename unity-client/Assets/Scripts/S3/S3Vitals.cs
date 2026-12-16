using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public sealed partial class S3Game
    {
        const float FullHealth = 100f;
        static readonly Color VitalPanel = new Color32(12, 24, 31, 224);
        static readonly Color VitalText = new Color32(244, 238, 214, 255);
        static readonly Color VitalGold = new Color32(236, 202, 135, 255);
        static readonly Color VitalTrack = new Color32(62, 77, 85, 255);
        static readonly Color HealthFill = new Color32(242, 113, 94, 255);
        static readonly Color ManaFill = new Color32(94, 201, 221, 255);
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
            VitalRect(new Rect(20, 16, 320, 76), VitalPanel);
            VitalRect(new Rect(20, 16, 3, 76), low ? HealthFill : VitalGold);
            GUI.color = VitalGold;
            GUI.Label(new Rect(32, 20, 70, 22), Realms[realm], vitalHeading);
            GUI.color = VitalWarning;
            if (now < damageUntil)
                GUI.Label(new Rect(110, 20, 110, 22), $"受伤 -{recentDamage:0.#}", vitalLabel);
            if (low)
                GUI.Label(new Rect(228, 20, 100, 22), health <= 0f ? "已身亡" : "生命垂危", vitalValue);

            DrawVitalRow(43, "生命", health, FullHealth, HealthFill);
            DrawVitalRow(65, "灵力", mana, cap, ManaFill);
            GUI.color = original;
        }

        static void VitalRect(Rect bounds, Color color)
        {
            GUI.color = color;
            GUI.DrawTexture(bounds, Texture2D.whiteTexture);
        }

        void DrawVitalRow(float y, string label, float value, float cap, Color fill)
        {
            var bar = new Rect(72, y + 6, 156, 8);
            VitalRect(bar, VitalTrack);
            if (cap > 0 && value > 0)
            {
                bar.width = Mathf.Max(1f, bar.width * Mathf.Clamp01(value / cap));
                VitalRect(bar, fill);
            }
            GUI.color = Color.white;
            GUI.Label(new Rect(32, y, 36, 20), label, vitalLabel);
            var amount = cap <= 0 ? "未引气" : $"{value:0.#} / {cap:0}";
            GUI.Label(new Rect(232, y, 96, 20), amount, vitalValue);
        }
    }
}

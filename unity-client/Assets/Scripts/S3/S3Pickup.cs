using UnityEngine;

namespace S3
{
    public sealed partial class S3Game
    {
        const float PickupReach = 2f;
        GUIStyle pickupStyle;
        string pickupMessage, pendingPickup;
        float pickupMessageUntil;

        internal static string ItemName(string id) => S5WorldArt.StoryAsset(id) switch
        {
            "ep003-green-vial" => "小绿瓶",
            "outer-sea-permit" => "外海传送凭证",
            "bamboo-cloud-swords-ep087" => "青竹蜂云剑",
            "golden-mother-child-blades-ep011" => "金蚨子母刃",
            "wind-thunder-wings-ep132" => "风雷翅",
            "spirit-pouch" => "灵兽袋",
            "high-grade-alchemy-furnace-ep029" => "炼丹炉",
            "inscribed-gold-talisman-ep042" => "金符",
            "qianyin-array-disc-ep193" or "ep016-boxed-ward-disc" => "阵盘",
            "huangling-ding-ep194" => "黄灵鼎",
            "mist-trace-formation-flag-ep016" => "阵旗",
            "bronze-bowl-lamps-ep058" => "青铜高脚灯",
            "blue-flame-ice-lotus-ep116" => "乾蓝冰焰",
            _ => "物品",
        };

        void HandlePickup()
        {
            if (views.Carried != null)
            {
                Queue("throw", views.Carried, vector: (sceneCamera.transform.forward + Vector3.up * .35f).normalized, amount: 20);
                pendingPickup = pickupMessage = null;
                return;
            }
            var item = Cultivation ? views.NearbyItem : null;
            // 保留对普通箱子等非剧情物品的原有准星操作。
            var target = item != null && views.ItemDistance <= PickupReach ? item : null;
            if (target == null && views.TargetUnderCrosshair(sceneCamera, out var aimed) && aimed != item)
                target = aimed;
            if (target != null)
            {
                Queue("pickup", target, source: "player");
                pendingPickup = target;
                pickupMessageUntil = Time.unscaledTime + .8f;
                pickupMessage = null;
                return;
            }
            pickupMessage = item == null ? "附近没有可拾取的物品" : "请靠近" + ItemName(item) + "再拾取";
            pickupMessageUntil = Time.unscaledTime + 1.6f;
        }

        static void PickupRect(Rect rect, Color color)
        {
            var before = GUI.color;
            GUI.color = color;
            GUI.DrawTexture(rect, Texture2D.whiteTexture);
            GUI.color = before;
        }

        void DrawPickup()
        {
            if (panel || !loop.Ready || PlayerDead || Event.current.type != EventType.Repaint) return;
            var scale = GUI.matrix.m00;
            var x = Screen.width * .5f / scale;
            var y = Screen.height * .5f / scale;
            bool aimed = views.TargetUnderCrosshair(sceneCamera, out _);
            if (Cultivation)
            {
                views.SpellAim(sceneCamera, out _, out var metres, out var label);
                aimed = label != null && metres <= 32f;
                if (label != null)
                    GUI.Label(new Rect(x - 100, y + 16, 240, 28),
                        $"{label}  {metres:F1} 米  {(aimed ? "左键施法" : "超出射程")}", body);
            }
            var color = aimed ? new Color(1f, .8f, .32f) : Color.white;
            // 四条带深色轮廓的短线，中间留空，便于对准小目标。
            for (int i = -1; i <= 1; i += 2)
            {
                var offset = i < 0 ? -10 : 4;
                PickupRect(new Rect(x + offset - 1, y - 2, 8, 4), Color.black);
                PickupRect(new Rect(x - 2, y + offset - 1, 4, 8), Color.black);
                PickupRect(new Rect(x + offset, y - 1, 6, 2), color);
                PickupRect(new Rect(x - 1, y + offset, 2, 6), color);
            }
            if (views.Carried != null) pendingPickup = pickupMessage = null;
            else if (pendingPickup != null && Time.unscaledTime > pickupMessageUntil)
            {
                pendingPickup = null;
                pickupMessage = "未拾取成功，请靠近可携带的物品";
                pickupMessageUntil = Time.unscaledTime + 1.6f;
            }
            var hint = Time.unscaledTime < pickupMessageUntil ? pickupMessage : null;
            if (views.Carried != null)
                hint = views.NearbyItem != null && views.ItemDistance <= PickupReach
                    ? $"先按 E 投出{ItemName(views.Carried)}，再拾取{ItemName(views.NearbyItem)}"
                    : "手持 " + ItemName(views.Carried) + "   E 投掷";
            else if (Cultivation && views.NearbyItem != null)
            {
                if (hint == null)
                    hint = views.ItemDistance <= PickupReach ? "E 拾取 " + ItemName(views.NearbyItem)
                        : $"{ItemName(views.NearbyItem)}   {views.ItemDistance:F1} 米  ·  靠近拾取";
                var point = sceneCamera.WorldToScreenPoint(views.ItemPosition);
                if (point.z > 0)
                {
                    var left = point.x / scale;
                    var top = (Screen.height - point.y) / scale - 30;
                    PickupRect(new Rect(left - 6, top - 1, 12, 5), Color.black);
                    PickupRect(new Rect(left - 5, top, 10, 3), new Color(1f, .8f, .32f));
                }
            }
            if (hint == null) return;
            pickupStyle ??= new GUIStyle(body)
            {
                alignment = TextAnchor.MiddleCenter, wordWrap = false, fontSize = 16,
                normal = { textColor = new Color32(244, 238, 214, 255) }
            };
            var width = pickupStyle.CalcSize(new GUIContent(hint)).x + 28;
            var rect = new Rect(x - width * .5f, y + 60, width, 32);
            PickupRect(rect, new Color(.03f, .07f, .08f, .86f));
            GUI.Label(rect, hint, pickupStyle);
        }
    }
}

using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.InputSystem;

namespace S3
{
    public sealed partial class S3Game
    {
        // 地图直接使用世界服务的 (x,z)，东为 +x，北为 -z。相机的 Unity z 需反号。
        enum Site { Eye, Cave, Sword, Permit, Port, Entrance, Abyss, Trial, Hall, Core, Sea, Mountain,
            Watergate, Front, Battlefield, Garden, Blood, Fortress, Market, Home }
        static readonly (string name, Vector2 point)[] MapSites =
        {
            ("黄枫谷灵眼", new(1216, 256)), ("落云宗洞府", new(2304, 1792)),
            ("魁星岛剑匣", new(4748, 1164)), ("外海凭证", new(4737.4f, 1113)),
            ("魁星岛古阵", new(4736, 1113)), ("虚天殿入口", new(6144, 2248)),
            ("灵渊之地", new(5824, 1933)), ("冰火道", new(6016, 2065)),
            ("虚天殿内门", new(6144, 2255)), ("虚天鼎阵眼", new(6153, 2313)),
            ("外海传送厅", new(7424, 1511)), ("天星城圣山", new(6272, 1152)),
            ("天星城水门", new(6144, 1110)), ("黄龙山防线", new(3328, 2560)),
            ("金鼓原古战场", new(1920, 896)), ("百草园", new(1344, 448)),
            ("血色禁地入口", new(896, 552)), ("燕家堡", new(640, 320)),
            ("太南谷坊市", new(384, 128)), ("神手谷药庐", new(64, 64)),
        };
        const string MapSword = "m2:story:bamboo-cloud-swords-ep087";
        const string MapPermit = "m2:story:outer-sea-permit";
        const string MapTripod = "m2:story:xutian-tripod-ep116";
        static readonly string[] MapCompass = { "北", "东北", "东", "东南", "南", "西南", "西", "西北" };
        readonly Dictionary<Vector2Int, Color32[,]> mapTiles = new();
        readonly List<Vector2Int> expiredMapTiles = new();
        readonly Vector2[] mapPoints = new Vector2[MapSites.Length];
        GUIStyle mapLabel, mapHeading;
        const int Diameter = 160;
        readonly Color32[] dialPixels = new Color32[Diameter * Diameter];
        Texture2D dial;
        Vector2 dialOrigin;
        float dialScale;
        int mapSelection = -1, mapGate;
        bool mapArray, mapCrossed, mapEntered, mapClaimed, mapQueryPending;
        static readonly Color MapGold = new(1f, .83f, .48f);
        static readonly Color MapJade = new(.54f, 1f, .86f);

        void BindMap()
        {
            if (!Cultivation || qa != null) return;
            loop.WorldReplaced += ResetMap;
            loop.QueryReceived += MapResponse;
            loop.CultivationResults += MapProgress;
        }

        void ReleaseMap()
        {
            if (dial) Destroy(dial);
            dialScale = 0;
            mapTiles.Clear();
        }

        void ResetMap()
        {
            ReleaseMap();
            mapSelection = -1;
            mapGate = 0;
            mapEntered = mapArray = mapCrossed = mapClaimed = false;
            for (var i = 0; i < MapSites.Length; i++) mapPoints[i] = MapSites[i].point;
            mapQueryPending = true;
        }

        void QueryMap()
        {
            mapQueryPending = false;
            if (!loop.SupportsCampaign) return;
            // 阵台与机关会按种子寻找平地，以实际落点为准。仅开局和读档各查一次。
            loop.Enqueue(new JObject { ["op"] = "m2_state", ["domain"] = "relics" });
            loop.Enqueue(new JObject { ["op"] = "m2_state", ["domain"] = "society" });
            loop.Enqueue(new JObject { ["op"] = "m2_identity", ["identity"] = MapTripod });
        }

        static Vector2 MapXZ(JToken position) => new(position[0].Value<float>(), position[2].Value<float>());

        void MapResponse(JObject reply)
        {
            if (reply["chunk"] is JObject chunk && chunk["base_water_depth"] is JArray depth)
                CacheMapTile(chunk, depth);
            if (reply.Value<string>("identity") == MapTripod)
                mapClaimed = reply["state"] is JObject item && item.Value<string>("holder") == "m2:player";
            if (reply["scene"] is not JObject scene) return;
            if (scene["state"]?["admissions"] is JObject admissions)
                foreach (var admission in admissions.Properties())
                    if (admission.Name.StartsWith("m2:xutian-admission:") && admission.Name.EndsWith(":player"))
                        mapEntered = true;
            if (scene["ruins"]?["m2:story:xutian"] is not JObject ruin) return;
            mapGate = Mathf.Clamp(ruin["progress"]?.Value<int?>("m2:player") ?? 0, 0, 3);
            if (ruin["gates"] is JArray gates)
                for (var i = 0; i < Mathf.Min(3, gates.Count); i++)
                    mapPoints[(int)Site.Abyss + i] = MapXZ(gates[i]);
            if (scene["formations"]?["m2:story:xutian-core"]?["position"] is JArray core)
                mapPoints[(int)Site.Core] = MapXZ(core);
            if (scene["portals"]?["m2:story:kuixing-port"]?["position"] is JArray port)
            {
                mapPoints[(int)Site.Port] = MapXZ(port);
                mapPoints[(int)Site.Permit] = MapXZ(port) + new Vector2(1.4f, 0);
            }
            if (scene["portals"]?["m2:story:outer-sea-transport-hall"]?["position"] is JArray sea)
                mapPoints[(int)Site.Sea] = MapXZ(sea);
        }

        void MapProgress(JArray results)
        {
            foreach (var result in results)
            {
                if (!result.Value<bool>("applied") && !result.Value<bool>("accepted")) continue;
                switch (result.Value<string>("kind"))
                {
                    case "form_sword_array": mapArray = true; break;
                    case "teleport": mapCrossed = true; break;
                    case "enter_event" when result.Value<string>("event_id")?.StartsWith("m2:xutian-admission:") == true:
                        mapEntered = true;
                        break;
                    case "pass_ruin_gate": mapGate = Mathf.Clamp(result.Value<int>("gate"), 0, 3); break;
                    case "claim_ruin": mapClaimed = true; break;
                }
            }
        }

        void ReadMapInput()
        {
            var keyboard = Keyboard.current;
            if (!Cultivation || keyboard == null || panel || !loop.Ready) return;

            if (keyboard.homeKey.wasPressedThisFrame) mapSelection = -1;
            if (keyboard.tKey.wasPressedThisFrame)
            {
                var state = loop.Clock.Latest;
                var here = MapXZ(state["player"]["pos"]);
                var target = MapDestination(state, here, out _);
                cameraRig.FaceDestination(mapPoints[(int)target] - here);
            }
            if (!keyboard.mKey.wasPressedThisFrame) return;
            mapSelection += keyboard.shiftKey.isPressed ? -1 : 1;
            if (mapSelection < -1) mapSelection = MapSites.Length - 1;
            if (mapSelection >= MapSites.Length) mapSelection = -1;
        }

        Site MapDestination(JObject snapshot, Vector2 here, out string hint)
        {
            bool sword = false, permit = false;
            if (snapshot["entities"] is JArray entities)
                foreach (var entity in entities)
                {
                    if (entity.Value<string>("id") is not (MapSword or MapPermit)) continue;
                    bool isSword = entity.Value<string>("id") == MapSword;
                    bool held = entity.Value<string>("attached_to") == "player" || entity.Value<string>("container_id") == "player";
                    if (isSword) sword = held;
                    else permit = held;
                    if (!held) mapPoints[(int)(isSword ? Site.Sword : Site.Permit)] = MapXZ(entity["pos"]);
                }
            if (snapshot["garden"]?["position"] is JArray herb) mapPoints[(int)Site.Garden] = MapXZ(herb);
            if (snapshot["tripod"] is JObject tripod) mapClaimed = tripod.Value<bool>("owned");
            mapArray |= snapshot["s5_sword_array"] is JObject;
            if (Vector2.Distance(here, mapPoints[(int)Site.Sea]) < 20) mapCrossed = true;
            else if (Vector2.Distance(here, mapPoints[(int)Site.Port]) < 20) mapCrossed = false;
            int realm = snapshot["cultivation"]?.Value<int>("realm") ?? 0;
            var target = mapSelection >= 0 ? (Site)mapSelection :
                mapClaimed ? Site.Home :
                mapEntered || mapGate > 0 ? (Site)((int)Site.Abyss + mapGate) :
                mapCrossed ? Site.Entrance :
                realm < 3 ? Site.Eye : realm == 3 ? Site.Cave :
                permit ? Site.Port : mapArray || views.NearbyItem == MapPermit ? Site.Permit : Site.Sword;
            hint = target switch
            {
                Site.Eye when realm == 0 => "站稳后按 N 引气",
                Site.Eye or Site.Cave or Site.Mountain => "B 吐纳  满修为按 N",
                Site.Sword when sword => "Q 祭剑、R 展开剑阵",
                Site.Sword => "靠近后按 E 拾剑匣",
                Site.Permit when snapshot["s5_sword_array"] is JObject => "按 R 收起剑阵",
                Site.Permit when sword => "靠近后按 E 收入凭证",
                Site.Permit => "按 E 拾取外海凭证",
                Site.Port or Site.Sea => "持凭证按 E 传送",
                Site.Entrance when Vector2.Distance(here, mapPoints[(int)Site.Sea]) < 12 &&
                    snapshot["player"]["pos"][1].Value<float>() < 82 => "在阵台按 F，按住空格升过围墙再前行",
                Site.Blood or Site.Entrance => "开放时按 J 入境",
                Site.Abyss or Site.Trial or Site.Hall => "到达机关后按 E",
                Site.Core => "按 E 破阵、取鼎",
                Site.Garden => "Q 催熟  E 采收",
                Site.Home when mapClaimed => "虚天鼎已入手",
                _ => "右键转向  W 前行",
            };
            return target;
        }

        // 仅保留当前视野附近的缩略图，地表高度与河海来自正常流送的区块。
        void CacheMapTile(JObject chunk, JArray depth)
        {
            if (depth.Count == 0 || chunk["height"] is not JArray heights) return;
            var key = new Vector2Int(chunk["coord"][0].Value<int>(), chunk["coord"][1].Value<int>());
            expiredMapTiles.Clear();
            foreach (var pair in mapTiles)
                if ((pair.Key - stream.Center).sqrMagnitude > 18 || pair.Key == key)
                    expiredMapTiles.Add(pair.Key);
            foreach (var old in expiredMapTiles) mapTiles.Remove(old);
            var n = depth.Count;
            var pixels = new Color32[n,n];
            for (var row = 0; row < n; row++)
                for (var col = 0; col < n; col++)
                {
                    var height = heights[row][col].Value<float>();
                    var waterDepth = depth[row][col].Value<float>();
                    pixels[row, col] = waterDepth > .06f
                        ? Color.Lerp(new Color(.18f,.4f,.49f), new Color(.07f,.23f,.35f), waterDepth / 5)
                        : Color.Lerp(new Color(.10f,.23f,.21f), new Color(.41f,.52f,.36f), (height - 25) / 55);
                    if (waterDepth <= .06f && row > 0 && col > 0)
                    {
                        var slope = height - heights[row - 1][col - 1].Value<float>();
                        var contour = Mathf.Floor(height / 4) != Mathf.Floor((height - slope) / 4);
                        Color shaded = (Color)pixels[row, col] * Mathf.Clamp(1 + slope * .55f, .65f, 1.35f);
                        shaded.a = 1;
                        pixels[row, col] = contour ? Color.Lerp(shaded, VitalGold, .26f) : shaded;
                    }
                }
            mapTiles[key] = pixels;
            dialScale = 0;
        }

        // 在逻辑坐标里合成圆盘，避免缩放矩阵与嵌套裁剪区域一起旋转。
        void RefreshDial(Vector2 here, float scale)
        {
            if (dialScale == scale && (here - dialOrigin).sqrMagnitude * scale * scale < 1) return;
            dialOrigin = here;
            dialScale = scale;
            if (!dial) dial = new Texture2D(Diameter, Diameter, TextureFormat.RGBA32, false)
                { wrapMode = TextureWrapMode.Clamp };
            var blank = new Color32(20, 43, 46, 255);
            for (int y = 0; y < Diameter; y++)
            {
                var z = (here.y + (79.5f - y) / scale) / 128;
                int row = Mathf.FloorToInt(z);
                int last = int.MinValue;
                Color32[,] tile = null;
                for (int x = 0; x < Diameter; x++)
                {
                    var u = (here.x + (x - 79.5f) / scale) / 128;
                    int col = Mathf.FloorToInt(u);
                    if (col != last)
                    {
                        last = col;
                        mapTiles.TryGetValue(new Vector2Int(col, row), out tile);
                    }
                    var n = tile?.GetLength(0) ?? 0;
                    dialPixels[y * Diameter + x] = tile == null ? blank :
                        tile[(int)((z - row) * n), (int)((u - col) * n)];
                }
            }
            dial.SetPixels32(dialPixels);
            dial.Apply(false);
        }

        static void Disc(Vector2 p, float r, Color color) =>
            Ink(new Rect(p.x-r, p.y-r, 2*r, 2*r), color, r);

        static void MapLine(Vector2 from, Vector2 to, float thickness, Color color)
        {
            var d = to - from;
            var matrix = GUI.matrix;
            GUI.matrix = matrix * Matrix4x4.TRS(from, Quaternion.Euler(0, 0, Mathf.Atan2(d.y, d.x) * Mathf.Rad2Deg), Vector3.one);
            Ink(new Rect(0, -thickness/2, d.magnitude, thickness), color, thickness/2);
            GUI.matrix = matrix;
        }

        static void Jewel(Vector2 p, float radius)
        {
            var matrix = GUI.matrix;
            GUI.matrix = matrix * Matrix4x4.TRS(p, Quaternion.Euler(0, 0, 45), Vector3.one);
            Ink(new Rect(-radius, -radius, radius*2, radius*2), VitalPanel, 1);
            radius -= 2;
            Ink(new Rect(-radius, -radius, radius*2, radius*2), MapGold, 1);
            GUI.matrix = matrix;
        }

        void DrawDial(float width, Vector2 here, Vector2 facing, Vector2 delta)
        {
            var center = new Vector2(width - 112, 109);
            float scale = delta.magnitude < 35 ? 2 : .5f;
            RefreshDial(here, scale);
            Disc(center, 87, VitalPanel);
            Disc(center, 84, VitalGold);
            Disc(center, 83, VitalPanel);
            GUI.DrawTexture(new Rect(center.x-80, center.y-80, Diameter, Diameter), dial,
                ScaleMode.StretchToFill, true, 0, Color.white, 0, 80);
            for (int i = 0; i < 24; i++)
            {
                float angle = i * Mathf.PI / 12;
                var radial = new Vector2(Mathf.Cos(angle), Mathf.Sin(angle));
                MapLine(center + radial * 80, center + radial * (i % 6 == 0 ? 72 : 77), 1.5f, VitalGold);
            }
            foreach (var site in mapPoints)
            {
                var point = (site - here) * scale;
                if (point.magnitude is > 10 and < 70) Disc(center + point, 3, Color.white);
            }
            if (views.NearbyItem != null)
            {
                var item = views.ItemPosition;
                var relative = new Vector2(item.x, -item.z) - here;
                Disc(center + relative.normalized * 17, 3, MapJade);
            }
            var offset = Vector2.ClampMagnitude(delta * scale, 66);
            for (float d = 14; d < offset.magnitude - 8; d += 7)
                Disc(center + offset.normalized * d, 1.8f, MapGold);
            if (offset.magnitude > 10) Jewel(center + offset, 7);
            Disc(center, 12, VitalPanel);
            var side = Vector2.Perpendicular(facing) * 6;
            var tip = center + facing * 9;
            MapLine(tip, center - facing * 5 + side, 3.5f, MapJade);
            MapLine(tip, center - facing * 5 - side, 3.5f, MapJade);
            Disc(center + Vector2.up * -82, 12, VitalPanel);
            GUI.Label(new Rect(center.x-16, 15, 32, 24), "北", mapLabel);
            Ink(new Rect(center.x-43, 177, 86, 22), VitalPanel, 11);
            GUI.Label(new Rect(center.x-43, 177, 86, 22), scale > 1 ? "半径 40 米" : "半径 160 米", mapLabel);
            Ink(new Rect(center.x-96, 204, 192, 24), VitalPanel, 12);
            GUI.Label(new Rect(center.x-96, 204, 192, 24), "M 换地标    Home 回主线", mapLabel);
        }

        void DrawMap()
        {
            if (panel || !Cultivation || !loop.Ready || qa != null ||
                Event.current.type != EventType.Repaint) return;
            mapLabel ??= new GUIStyle(vitalLabel) { alignment = TextAnchor.MiddleCenter, fontSize = 13 };
            mapHeading ??= new GUIStyle(mapLabel) { fontSize = 17, normal = { textColor = MapGold } };
            var state = loop.Clock.Latest;
            var here = MapXZ(state["player"]["pos"]);
            var target = MapDestination(state, here, out string hint);
            var delta = mapPoints[(int)target] - here;
            var distance = delta.magnitude;
            var facing = new Vector2(cameraRig.Forward.x, -cameraRig.Forward.z);
            var turn = Vector2.SignedAngle(facing, delta);
            var width = Screen.width / GUI.matrix.m00;
            DrawDial(width, here, facing, delta);

            var bearing = MapCompass[(Mathf.RoundToInt(Mathf.Atan2(delta.x, -delta.y) / (Mathf.PI / 4)) + 8) % 8];
            // 距离只用于转向。是否可操作由世界返回的交互决定，包含高度差与机关进度。
            var near = distance <= 4;
            var choice = campaignChoices.Count > 0 ? campaignChoices[campaignChoice] : default;
            var kind = choice.Action?.Value<string>("kind");
            if (target is Site.Port or Site.Sea or Site.Abyss or Site.Trial or Site.Hall or Site.Core)
            {
                near = target switch
                {
                    Site.Port or Site.Sea => distance < 4 && kind == "teleport",
                    Site.Core => kind is "break_formation" or "claim_ruin",
                    _ => distance < 4 && kind == "pass_ruin_gate"
                };
                if (near) hint = "按 " + ChoiceKey(choice) + " " + choice.Label;
            }
            if (target is Site.Sword or Site.Permit)
            {
                var id = target == Site.Sword ? MapSword : MapPermit;
                near = views.NearbyItem == id && views.ItemDistance <= PickupReach;
                if (near && views.Carried != null) hint = $"先按 E 投出{ItemName(views.Carried)}";
                if (choice.Action?.Value<string>("item") == MapSword)
                {
                    near = true;
                    hint = "按 " + ChoiceKey(choice) + " " + choice.Label;
                }
            }
            var aligned = Mathf.Abs(turn) < 5;
            var steer = aligned ? "沿金标按 W 前行" :
                $"按 T 对准目标   或按住右键向{(turn > 0 ? "右" : "左")}转 {Mathf.Abs(turn):0}°";
            if (distance < 6 && wasFlying)
            {
                near = true;
                hint = "按 Ctrl 下降，近地按 F 收剑";
            }
            else if (!near && distance < 6)
                steer = aligned ? "轻按 W 靠近，停稳后交互" : "按 T 对准目标，轻按 W 靠近";
            else if (near && target is Site.Eye or Site.Cave) hint = PracticeHint();
            else if (!near && state["cultivation"]?.Value<bool>("meditating") == true)
                steer = "按 B 结束吐纳，再按 T 对准目标";
            var task = mapSelection < 0 ? "主线" : "地标";
            if (mapSelection < 0 && mapClaimed) task = "取鼎完成";
            var center = width / 2;
            Ink(new Rect(center-156, 16, 312, 64), VitalPanel, 12);
            GUI.Label(new Rect(center-154, 21, 308, 26),
                $"{task} · {MapSites[(int)target].name}    {bearing}  {distance:0.#} 米", mapHeading);
            GUI.Label(new Rect(center-154, 47, 308, 25), near ? hint : steer, mapLabel);
            if (near || distance < .1f) return;

            // 视野内投影目标方位，视野外将指针贴到对应一侧。
            var point = sceneCamera.WorldToViewportPoint(sceneCamera.transform.position +
                new Vector3(delta.x, 0, -delta.y));
            var x = point.z > 0 ? point.x * width : turn > 0 ? width : 0;
            var h = Screen.height / GUI.matrix.m11;
            var y = Mathf.Clamp((1 - point.y) * h - 42, 144, h * .33f);
            if (x < 48 || x > width-48)
            {
                var dir = x < 48 ? -1 : 1;
                var tip = new Vector2(dir < 0 ? 30 : width-30, h * .49f);
                Disc(tip, 20, VitalPanel);
                MapLine(tip + new Vector2(dir*6,0), tip + new Vector2(-dir*5, -10), 4, MapGold);
                MapLine(tip + new Vector2(dir*6,0), tip + new Vector2(-dir*5, 10), 4, MapGold);
                return;
            }
            y = Mathf.Max(y, x > width-220 ? 257 : x < 310 ? 238 : 144);
            Ink(new Rect(x-5, y, 10, 48), new Color(1,.74f,.24f,.22f), 5);
            Ink(new Rect(x-1, y, 2, 48), MapGold, 1);
            Jewel(new Vector2(x, y), 9);
        }
    }
}

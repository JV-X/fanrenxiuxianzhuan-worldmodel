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
            ("金鼓原古战场", new(1920, 896)), ("百药园", new(1344, 448)),
            ("血色禁地入口", new(896, 552)), ("燕家堡", new(640, 320)),
            ("太南谷坊市", new(384, 128)), ("神手谷药庐", new(64, 64)),
        };
        const string MapSword = "m2:story:bamboo-cloud-swords-ep087";
        const string MapPermit = "m2:story:outer-sea-permit";
        const string MapTripod = "m2:story:xutian-tripod-ep116";
        static readonly string[] MapCompass = { "北", "东北", "东", "东南", "南", "西南", "西", "西北" };
        readonly Dictionary<Vector2Int, Texture2D> mapTiles = new();
        readonly List<Vector2Int> expiredMapTiles = new();
        readonly Vector2[] mapPoints = new Vector2[MapSites.Length];
        GUIStyle mapLabel, mapHeading;
        int mapSelection = -1, mapGate;
        bool mapArray, mapCrossed, mapEntered, mapClaimed, mapQueryPending;
        static readonly Color MapGold = new(1f, .83f, .48f);
        static readonly Color MapJade = new(.54f, 1f, .86f);

        void BindMap()
        {
            if (!Cultivation || qa != null || campaignQa != null) return;
            loop.WorldReplaced += ResetMap;
            loop.QueryReceived += MapResponse;
            loop.CultivationResults += MapProgress;
        }

        void ReleaseMap()
        {
            foreach (var tile in mapTiles.Values) Destroy(tile);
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
            if (mapQueryPending) QueryMap();
            if (keyboard.homeKey.wasPressedThisFrame) mapSelection = -1;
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
                    bool held = entity.Value<string>("attached_to") == "player";
                    if (isSword) sword = held;
                    else permit = held;
                    if (!held) mapPoints[(int)(isSword ? Site.Sword : Site.Permit)] = MapXZ(entity["pos"]);
                }
            mapArray |= snapshot["s5_sword_array"] is JObject;
            mapCrossed |= Vector2.Distance(here, mapPoints[(int)Site.Sea]) < 20;
            int realm = snapshot["cultivation"]?.Value<int>("realm") ?? 0;
            var target = mapSelection >= 0 ? (Site)mapSelection :
                mapClaimed ? Site.Home :
                mapEntered || mapGate > 0 ? (Site)((int)Site.Abyss + mapGate) :
                mapCrossed ? Site.Entrance :
                realm < 3 ? Site.Eye : realm == 3 ? Site.Cave :
                permit ? Site.Port : mapArray ? Site.Permit : Site.Sword;
            hint = target switch
            {
                Site.Eye when realm == 0 => "站稳后按 N 引气",
                Site.Eye or Site.Cave or Site.Mountain => "B 吐纳  满修为按 N",
                Site.Sword when sword => "按 K 祭剑、展开剑阵",
                Site.Sword => "靠近后按 E 拾剑匣",
                Site.Permit when sword => "K 收阵后拾取凭证",
                Site.Permit => "按 E 拾取外海凭证",
                Site.Port or Site.Sea => "持凭证按 K 传送",
                Site.Blood or Site.Entrance => "开放时按 J 入境",
                Site.Abyss or Site.Trial or Site.Hall => "到达机关后按 K",
                Site.Core => "按 K 破阵、取鼎",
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
            foreach (var old in expiredMapTiles)
            {
                Destroy(mapTiles[old]);
                mapTiles.Remove(old);
            }
            var n = depth.Count;
            var tile = new Texture2D(n, n, TextureFormat.RGBA32, false) { wrapMode = TextureWrapMode.Clamp };
            var pixels = new Color32[n * n];
            for (var row = 0; row < n; row++)
                for (var col = 0; col < n; col++)
                {
                    var height = heights[row][col].Value<float>();
                    var waterDepth = depth[row][col].Value<float>();
                    pixels[(n - row - 1) * n + col] = waterDepth > .06f
                        ? Color.Lerp(new Color(.18f,.4f,.49f), new Color(.07f,.23f,.35f), waterDepth / 5)
                        : Color.Lerp(new Color(.17f,.28f,.25f), new Color(.43f,.5f,.36f), (height - 25) / 55);
                }
            tile.SetPixels32(pixels);
            tile.Apply(false, true);
            mapTiles[key] = tile;
        }

        static void MapRect(Rect rect, Color color)
        {
            var previous = GUI.color;
            GUI.color = color;
            GUI.DrawTexture(rect, Texture2D.whiteTexture);
            GUI.color = previous;
        }

        static void MapLine(Vector2 start, Vector2 end, float width, Color color)
        {
            var delta = end - start;
            var matrix = GUI.matrix;
            GUIUtility.RotateAroundPivot(Mathf.Atan2(delta.y, delta.x) * Mathf.Rad2Deg, start);
            MapRect(new Rect(start.x, start.y - width * .5f, delta.magnitude, width), color);
            GUI.matrix = matrix;
        }

        void DrawMap()
        {
            if (panel || !Cultivation || !loop.Ready || qa != null || campaignQa != null ||
                Event.current.type != EventType.Repaint) return;
            mapLabel ??= new GUIStyle(body) { fontSize = 13, alignment = TextAnchor.MiddleCenter, wordWrap = false,
                normal = { textColor = new Color(.89f,.95f,.91f) } };
            mapHeading ??= new GUIStyle(mapLabel) { fontSize = 15, normal = { textColor = MapGold } };
            var snapshot = loop.Clock.Latest;
            var here = MapXZ(snapshot["player"]["pos"]);
            var target = MapDestination(snapshot, here, out string hint);
            var delta = mapPoints[(int)target] - here;
            var distance = delta.magnitude;
            var facing = new Vector2(cameraRig.Forward.x, -cameraRig.Forward.z);
            float turn = Vector2.SignedAngle(facing, delta);
            string steer = distance < 1 ? "已到达" : Mathf.Abs(turn) < 6 ? "直行" :
                $"{(turn > 0 ? "右转" : "左转")}{Mathf.RoundToInt(Mathf.Abs(turn))}°";
            var bearing = MapCompass[(Mathf.RoundToInt(Mathf.Atan2(delta.x, -delta.y) / (Mathf.PI / 4)) + 8) % 8];
            const float width = 204, height = 116;
            var origin = new Vector2(Screen.width / GUI.matrix.m00 - width - 20, 16);
            GUI.BeginGroup(new Rect(origin.x, origin.y, width, height + 104));
            MapRect(new Rect(0,0,width,height+104), new Color(.035f,.1f,.12f,.93f));
            GUI.Label(new Rect(0,2,width,24), (mapSelection < 0 ? "主线 · " : "地标 · ") +
                MapSites[(int)target].name, mapHeading);
            GUI.BeginGroup(new Rect(4,28,width-8,height));
            var center = new Vector2((width - 8) * .5f, height * .5f);
            float scale = distance < 35 ? 2f : .5f;
            foreach (var pair in mapTiles)
            {
                Vector2 p = center + ((Vector2)pair.Key * 128 - here) * scale;
                GUI.DrawTexture(new Rect(p.x, p.y, 128 * scale, 128 * scale), pair.Value);
            }
            for (var i = 0; i < mapPoints.Length; i++)
            {
                var pos = center + (mapPoints[i] - here) * scale;
                MapRect(new Rect(pos.x-2,pos.y-2,4,4), Color.white);
            }
            MapRect(new Rect(4,4,22,21), new Color(0,0,0,.58f));
            GUI.Label(new Rect(4,4,22,21), "北", mapLabel);
            MapRect(new Rect(4,height-27,54,24), new Color(0,0,0,.58f));
            GUI.Label(new Rect(4,height-27,54,20), scale > 1 ? "20 米" : "80 米", mapLabel);
            MapRect(new Rect(11,height-8,40,2), Color.white);
            var offset = delta * scale;
            var edge = Mathf.Max(Mathf.Abs(offset.x) / (center.x - 7), Mathf.Abs(offset.y) / (center.y - 7));
            if (edge > 1) offset /= edge;
            if (offset.magnitude > 9) MapLine(center, center + offset, 1.5f, MapGold);
            MapRect(new Rect(center.x+offset.x-4,center.y+offset.y-4,8,8), MapGold);
            var side = Vector2.Perpendicular(facing) * 5;
            var tip = center + facing * 8;
            MapLine(tip, center - facing * 4 + side, 3, MapJade);
            MapLine(tip, center - facing * 4 - side, 3, MapJade);
            GUI.EndGroup();
            GUI.Label(new Rect(0,height+29,width,20), $"{bearing}  {distance:F1} 米   {steer}", mapHeading);
            GUI.Label(new Rect(0,height+52,width,21), hint, mapLabel);
            GUI.Label(new Rect(0,height+77,width,21), "M 换地标   Home 回主线", mapLabel);
            GUI.EndGroup();
        }
    }
}

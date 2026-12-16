using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public sealed partial class S3Game
    {
        static readonly string[] SenseBearings = { "北", "东北", "东", "东南", "南", "西南", "西", "西北" };
        readonly List<string> senseRows = new(5);
        string senseTitle;
        float senseUntil;

        static string SenseName(string identity) => identity switch
        {
            "m2:story:core-li-feiyu" => "厉飞雨",
            "m2:story:core-qu-hun" => "曲魂",
            "m2:story:core-wang-chan" => "王蝉",
            "m2:story:core-nan-gong-wan" => "南宫婉",
            "m2:story:core-ku-yao" => "窟耀",
            "m2:story:core-yin-yue" => "银月",
            "m2:story:core-bi-shen-shi" => "毕神师",
            "m2:story:le-shang-shi" => "乐上师",
            "m2:story:armored-pavilion-beast" => "驮亭角兽",
            "m2:story:core-zi-ling" => "紫灵",
            "m2:story:core-wen-qing" => "温青",
            "m2:story:ling-yu-ling" => "凌玉灵",
            "m2:story:core-ling-xiao-feng" => "凌啸风",
            "m2:story:core-xuan-gu" => "玄骨",
            "m2:story:core-yuan-yao" => "元瑶",
            "m2:story:core-yin-yue-spirit" => "银月器灵",
            "m2:story:core-ji-yin-ancestor" => "极阴老祖",
            string id when id.StartsWith("m2:crowd:") => "行人",
            _ => "生灵"
        };

        static string SenseBearing(Vector3 direction)
        {
            if (Mathf.Abs(direction.y) > .95f) return direction.y > 0 ? "上方" : "下方";
            if (direction.sqrMagnitude < .0001f) return "身旁";
            var degrees = Mathf.Atan2(direction.x, direction.z) * Mathf.Rad2Deg;
            return SenseBearings[(Mathf.RoundToInt(degrees / 45f) + 8) % 8];
        }

        void ReceiveSense(JObject result)
        {
            senseRows.Clear();
            if (result == null) return;
            senseUntil = Time.unscaledTime + 10f;
            senseTitle = "神识探查";
            if (!result.Value<bool>("applied"))
            {
                senseRows.Add(result.Value<string>("reason") switch
                {
                    "realm_too_low" => "先在灵眼附近按 N 引气入道",
                    "insufficient_mana" => "灵力不足，按 B 吐纳回灵",
                    _ => "当前无法探查"
                });
                return;
            }

            var snapshot = loop.Clock.Latest;
            var clues = result["clues"] as JArray ?? new JArray();
            var radius = result.Value<float?>("radius");
            var spirit = snapshot.Value<float?>("practice_spirit");
            if (spirit.HasValue) senseTitle += $"    此地灵气 {spirit.Value * 100:0.#}%";
            var range = radius.HasValue ? $"周围 {radius.Value:0} 米内" : "附近";
            senseRows.Add(range + (clues.Count == 0 ? "未感知到生灵" : $"感知到 {clues.Count} 道气息"));
            var origin = S3Wire.ToUnity(result["origin"] ?? snapshot["player"]["pos"]);
            // 弱信号仅有粗略方向，不能用场景中实际坐标反推身份和距离。
            foreach (var clue in clues.OrderByDescending(c => c.Value<float>("strength")).Take(4))
            {
                var bearing = SenseBearing(S3Wire.ToUnity(clue["direction"]));
                if (clue["position"] is JArray position)
                {
                    var distance = Vector3.Distance(origin, S3Wire.ToUnity(position));
                    senseRows.Add($"{bearing}    {distance:0.#} 米    {SenseName(clue.Value<string>("identity"))}");
                }
                else senseRows.Add($"{bearing}    气息微弱，距离不明");
            }
        }

        // 在 DrawVitals 之后绘制，沿用生命面板的字体和配色。
        void DrawSense()
        {
            if (Event.current.type != EventType.Repaint || vitalLabel == null || senseRows.Count == 0 ||
                Time.unscaledTime >= senseUntil || panel) return;
            var previous = GUI.color;
            var height = 36 + 22 * senseRows.Count;
            VitalRect(new Rect(20, 165, 320, height), VitalPanel);
            VitalRect(new Rect(20, 165, 3, height), ManaFill);
            GUI.color = ManaFill;
            GUI.Label(new Rect(32, 170, 296, 23), senseTitle, vitalHeading);
            GUI.color = Color.white;
            for (var i = 0; i < senseRows.Count; i++)
                GUI.Label(new Rect(32, 194 + i * 22, 296, 22), senseRows[i], vitalLabel);
            GUI.color = previous;
        }
    }
}

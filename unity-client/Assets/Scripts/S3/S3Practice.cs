using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public sealed partial class S3Game
    {
        string PracticeHint()
        {
            var state = loop?.Clock.Latest;
            if (state?["cultivation"] is not JObject practice || state["player"] is not JObject player)
                return "等待修行状态";
            if (player.Value<float>("health") <= 0) return "身亡后无法修行";

            var realm = practice.Value<int>("realm");
            var breathing = practice.Value<bool>("meditating");
            var grounded = player.Value<string>("stance") == "ground";
            var still = grounded && S3Wire.ToUnity(player["vel"]).magnitude <= .15f;
            var spirit = state.Value<double?>("practice_spirit");
            if (realm == 0)
            {
                if (spirit < .4) return "灵气不足，前往黄枫谷灵眼";
                return still ? "按 N 引气入道" : "落地站稳后按 N 引气入道";
            }

            if (realm >= Realms.Length - 1)
                return breathing ? "已至元婴，按 B 停止吐纳" : "已至元婴，站稳后按 B 回灵";

            var cost = practice.Value<int>("mana_cap") / 2;
            if (practice.Value<double>("progress") < 1 || practice.Value<double>("mana") < cost)
            {
                if (!still) return "站稳后按 B 吐纳，积累修为和灵力";
                if (spirit <= 0) return "此处没有灵气，请移步灵脉";
                if (practice.Value<double>("progress") < 1)
                    return breathing ? "修为满后可尝试突破，按 B 停止吐纳" : "按 B 吐纳，修为满后可尝试突破";
                return breathing ? $"修为已满，突破需要 {cost} 灵力" : $"突破需要 {cost} 灵力，按 B 吐纳";
            }

            if (!grounded) return "修为已满，落地后再突破";
            if (spirit < .4) return "修为已满，前往灵眼或灵脉突破";
            return $"按 N 突破至{Realms[realm + 1]}，消耗 {cost} 灵力";
        }
    }
}

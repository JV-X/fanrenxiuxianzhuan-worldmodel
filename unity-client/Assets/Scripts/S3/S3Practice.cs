using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public sealed partial class S3Game
    {
        readonly System.Collections.Generic.HashSet<string> ascensions = new();
        bool ascending;
        GameObject ritual;

        void ResetAscension()
        {
            ascending = false;
            ascensions.Clear();
            if (ritual) Destroy(ritual);
        }

        System.Collections.IEnumerator Ascend(int realm)
        {
            if (ascending || realm < 1 || realm > 4) yield break;
            ascending = true;
            ritual = new GameObject("突破");
            ritual.transform.SetParent(transform, false);
            var glow = ritual.AddComponent<Light>();
            glow.range = 5f + realm;
            glow.color = realm switch
            {
                1 => new Color(.32f,1f,.76f), 2 => new Color(.33f,.7f,1f),
                3 => new Color(1f,.72f,.18f), _ => new Color(1f,.91f,.56f)
            };
            GameObject infant = null;
            var skins = System.Array.Empty<SkinnedMeshRenderer>();
            if (realm == 4)
            {
                var model = Resources.Load<GameObject>("NascentSoul");
                if (model)
                {
                    infant = Instantiate(model, ritual.transform);
                    skins = infant.GetComponentsInChildren<SkinnedMeshRenderer>(true);
                    infant.SetActive(false);
                }
            }
            float duration = realm == 4 ? 6.8f : .75f + realm*.48f;
            float next = 0;
            for (float age = 0; age < duration && !PlayerDead; age += Time.unscaledDeltaTime)
            {
                Vector3 center = S3Wire.ToUnity(loop.Clock.Latest["player"]["pos"]);
                float t = age/duration;
                float weight = Mathf.Sin(t*Mathf.PI);
                ritual.transform.position = center;
                glow.intensity = weight * (1+realm*1.4f);
                if (age >= next)
                {
                    next += .14f;
                    float angle = age*8;
                    Vector3 radial = new Vector3(Mathf.Cos(angle),0,Mathf.Sin(angle));
                    var offset = radial*(1-t)*realm*.54f + Vector3.up*(t-.3f);
                    effects.Sparks(center + offset, realm == 1 ? "wood" : realm == 2 ? "water" : "metal", .11f);
                    if (realm >= 3) effects.Sparks(center + Vector3.up*.26f, "metal", .18f*weight);
                }
                if (infant && age >= 2.2f)
                {
                    infant.SetActive(true);
                    float rise = Mathf.SmoothStep(0,1,(age-2.2f)/1.1f) * Mathf.SmoothStep(1,0,(age-5.55f)/1.1f);
                    infant.transform.localPosition = Vector3.up * (.08f + rise*(1.13f+.05f*Mathf.Sin(age*4.7f)));
                    infant.transform.localScale = Vector3.one * (.34f*rise);
                    Vector3 toward = Vector3.ProjectOnPlane(sceneCamera.transform.position-center, Vector3.up);
                    if (toward.sqrMagnitude > .001f) infant.transform.rotation = Quaternion.LookRotation(toward);
                    foreach (var skin in skins)
                    {
                        var mesh = skin.sharedMesh;
                        int i = mesh.GetBlendShapeIndex("Clasped");
                        if (i < 0) continue;
                        float full = mesh.GetBlendShapeFrameWeight(i,mesh.GetBlendShapeFrameCount(i)-1);
                        skin.SetBlendShapeWeight(i, full * Mathf.SmoothStep(0,1,(age-4.2f)/.88f));
                    }
                }
                yield return null;
            }
            ascending = false;
            Destroy(ritual);
        }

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

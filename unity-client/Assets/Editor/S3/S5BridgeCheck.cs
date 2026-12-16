using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public static class S5BridgeCheck
    {
        public static void VerifyRuntime()
        {
            Run();
            VerifyPlay();
            VerifyLegacy();
            VerifyLandmark();
            VerifyCaveOmen();
        }

        public static void VerifyWorldArt()
        {
            VerifyEntityArt();
            VerifyEcologyArt();
            VerifyActorConditions();
            VerifyCampaignArt();
            VerifyCampaignBeast();
        }

        public static void VerifyCampaignBeast()
        {
            const string beast = "m2:story:armored-pavilion-beast";
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            S3BridgeCheck.Require(art, "请先导入 S4 驮亭角兽造型");
            var host = new GameObject("M2 跨区角兽检查");
            try
            {
                using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
                using var ecology = new S5EcologyViews(host.transform, art);
                var start = S5WorldLaunch.Start(4611686020453509204L, campaign: true);
                start["position"] = new JArray(3324, 27, 2540);
                start["active_radius"] = 1;
                Read(bridge, start);
                ecology.Sync((JObject)Step(bridge));
                ecology.Receive(EcologyReply(bridge));
                var original = host.GetComponentsInChildren<Transform>().Single(node => node.name == beast);
                var first = Identity();
                var latest = first;
                for (int pass = 0; pass < 2; pass++)
                {
                    ecology.Sync((JObject)Step(bridge, ticks: 100));
                    ecology.Receive(EcologyReply(bridge));
                    latest = Identity();
                    if (!JToken.DeepEquals(first, latest)) break;
                }
                var evidence = ecology.Evidence(beast);
                S3BridgeCheck.Require(!JToken.DeepEquals(first, latest) && evidence?.Value<string>("asset") == "armored-pavilion-beast" &&
                    host.GetComponentsInChildren<Transform>().Single(node => node.name == beast) == original &&
                    (int)Math.Floor(evidence["position"][0].Value<float>() / 128) == latest[0].Value<int>(),
                    "跨区巡逻的角兽视图与世界账本不同步");
                Debug.Log("S5_CAMPAIGN_BEAST_PASS");

                JToken Identity() => Read(bridge, new JObject
                    { ["op"] = "m2_identity", ["identity"] = beast })["state"]["region"];
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        public static void VerifyCaveOmen()
        {
            using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
            var request = S5WorldLaunch.Start(4611686020453509204L, campaign: true);
            request["flat_ground"] = 48;
            request["active_radius"] = 0;
            request["position"] = new JArray(2304, 48.875f, 1792);
            request["m2_practice"] = new JObject { ["realm"] = 3, ["mana"] = 600, ["progress"] = 1 };
            Read(bridge, request);
            var initial = (JObject)Step(bridge, new JObject { ["kind"] = "breakthrough" });
            var host = new GameObject("M2 结婴天兆检查");
            try
            {
                var shader = Shader.Find("Universal Render Pipeline/Particles/Unlit");
                using var effects = new S3Effects(host.transform, shader, shader);
                effects.Sync(initial);
                effects.Sync(initial);
                S3BridgeCheck.Require(initial["cultivation"].Value<int>("realm") == 4 &&
                    ViewCount(host, "结婴天兆") == 1, "落云宗结婴未播放唯一的天兆外观");
                effects.Sync((JObject)Step(bridge, ticks: 240));
                S3BridgeCheck.Require(ViewCount(host, "结婴天兆") == 0, "天兆寿命届满后仍留在场景");
                Debug.Log("S5_CAVE_OMEN_PASS");
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        public static void VerifyLibraryArt()
        {
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            S3BridgeCheck.Require(art && art.HasCompleteLibrary, "请先导入完整 S4 群演、四态件与道具库");
            var host = new GameObject("M2 全库场景检查");
            var shader = Shader.Find("Universal Render Pipeline/Lit");
            var material = new Material(shader);
            try
            {
                using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
                using var ecology = new S5EcologyViews(host.transform, art);
                using var world = new S3WorldViews(host.transform, shader, material, art);
                Read(bridge, S5WorldLaunch.Start(4611686020453509204L, campaign: true));
                var all = Read(bridge, new JObject { ["op"] = "m2_state", ["domain"] = "ecology" });
                const string extra = "m2:crowd:yellow-maple-terrace:0";
                var actor = all["scene"]["creatures"].Single(row => row.Value<string>("id") == extra);
                var point = (JArray)actor["position"];
                var arrived = Arrive(point);
                S3BridgeCheck.Require(ecology.Evidence(extra)?.Value<string>("asset") == actor.Value<string>("species") &&
                    ecology.Evidence(extra).Value<int>("lod") == 0 && ViewCount(host, extra) == 1,
                    "真实区块的群演未使用唯一身份和近档造型");
                var far = (JObject)arrived.DeepClone();
                far["player"]["pos"][0] = point[0].Value<float>() + 83f;
                ecology.Sync(far);
                ecology.Receive(EcologyReply(bridge));
                S3BridgeCheck.Require(ecology.Evidence(extra)?.Value<int>("lod") == 2 && ViewCount(host, extra) == 1,
                    "群演换远档时没有保留同一活动身份");

                const string shed = "m2:story:hundred-herb-shed";
                var garden = Arrive(new JArray(1344, 45, 448));
                // 从实况读回木棚。下方只替换已结算的导出字段，逐一复核四种外观。
                var entities = (JArray)garden["entities"];
                var intact = entities.Single(row => row.Value<string>("id") == shed);
                world.Sync(garden);
                Verify(shed, "intact-");
                intact["burning"] = true;
                world.Sync(garden);
                Verify(shed, "burning-");
                intact["integrity"] = 0f;
                var fragment = (JObject)intact.DeepClone();
                const string chip = shed + ":debris:0";
                fragment["id"] = chip;
                fragment["kind"] = "debris";
                fragment["integrity"] = 1f;
                entities.Add(fragment);
                world.Sync(garden);
                Verify(chip, "burning_fractured-");
                S3BridgeCheck.Require(world.Evidence(shed)?.Value<bool>("visible") == false,
                    "木棚已解体时仍同时显示完整本体");
                fragment["burning"] = false;
                world.Sync(garden);
                Verify(chip, "fractured-");

                const string vanguard = "m2:mulan-vanguard", eye = "m2:qianyin-array-eye";
                Arrive(new JArray(3328, 45, 2560));
                world.Sync((JObject)Step(bridge));
                var contact = Read(bridge, new JObject { ["op"] = "m2_identity", ["identity"] = "m2:huanglong-vanguard-entered" });
                S3BridgeCheck.Require(contact["state"]?.Type == JTokenType.Object &&
                    world.Evidence(vanguard)?.Value<string>("visual_asset") == "man-broad-mulan-oval-1" &&
                    world.Evidence(vanguard).Value<bool>("visible") &&
                    world.Evidence(eye)?.Value<string>("visual_asset") == "huanglong-beam-tower-ep193" &&
                    world.Evidence(eye).Value<bool>("visible"), "黄龙山首次接敌未生成正式战场造型和世界流水");

                const string swordSet = "m2:story:bamboo-cloud-swords-ep087";
                var start = S5WorldLaunch.Start(4611686020453509204L, campaign: true);
                start["position"] = new JArray(4750, .875f, 1164);
                start["flat_ground"] = 0;
                start["active_radius"] = 0;
                start["m2_practice"] = new JObject { ["realm"] = 3, ["mana"] = 300 };
                var port = Read(bridge, start)["snapshot"];
                var box = port["entities"].Single(entity => entity.Value<string>("id") == swordSet);
                var boxPosition = (JArray)box["pos"].DeepClone();
                boxPosition[1] = .875f;
                Arrive(boxPosition);
                Read(bridge, new JObject
                {
                    ["op"] = "step", ["actions"] = new JArray(new JObject
                    {
                        ["kind"] = "pickup", ["source"] = "player", ["target"] = swordSet,
                    }),
                });
                var equipped = Step(bridge, new JObject
                    { ["kind"] = "equip_relic", ["actor"] = "m2:player", ["item"] = swordSet });
                S3BridgeCheck.Require(equipped["m2_results"][0].Value<bool>("applied"), "青竹蜂云剑原件未能祭起");
                var formed = (JObject)Step(bridge, new JObject
                    { ["kind"] = "form_sword_array", ["actor"] = "m2:player", ["item"] = swordSet });
                world.Sync(formed);
                var blades = (JArray)formed["s5_sword_array"]["swords"];
                var bladeIds = host.GetComponentsInChildren<Transform>().Select(node => node.name).ToHashSet();
                S3BridgeCheck.Require(blades.Count == 72 && blades.Values<string>().All(bladeIds.Contains) &&
                    ViewCount(host, swordSet) == 0, "剑阵未呈现世界账本的 72 柄实剑");
                world.Sync((JObject)Step(bridge, new JObject
                    { ["kind"] = "detach_relic", ["actor"] = "m2:player", ["item"] = swordSet }));
                S3BridgeCheck.Require(ViewCount(host, "大庚剑阵") == 0 && ViewCount(host, swordSet) == 1,
                    "收回剑阵后仍保留投影视图或丢失法宝原件");
                Debug.Log("S5_LIBRARY_ART_PASS crowd_lods=2 shed_states=4 battlefield=huanglong-defense swords=72");

                JObject Arrive(JArray destination)
                {
                    var snap = (JObject)Read(bridge, new JObject { ["op"] = "teleport", ["position"] = destination.DeepClone() })["snapshot"];
                    ecology.Sync(snap);
                    ecology.Receive(EcologyReply(bridge));
                    return snap;
                }

                void Verify(string identity, string state)
                {
                    var evidence = world.Evidence(identity);
                    S3BridgeCheck.Require(evidence?.Value<bool>("visible") == true &&
                        evidence.Value<string>("visual_model_path").Contains("/shed/" + state, StringComparison.Ordinal),
                        "木棚没有按真实实体字段选择外观（" + state + "）");
                }
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(material);
                UnityEngine.Object.DestroyImmediate(host);
            }
        }

        public static void Run()
        {
            string root = S3WorldLoop.RuntimeRoot;
            using var bridge = S3WorldProcess.OpenM2(root, true);
            const long seed = 7493989779944605365L;
            var start = new JObject
            {
                ["op"] = "start", ["ruleset"] = "m2", ["seed"] = seed, ["active_radius"] = 0,
                ["m2_world"] = new JObject { ["geography"] = true, ["player_sense"] = new JObject() },
                ["m2_practice"] = new JObject { ["realm"] = 1, ["mana"] = 80 },
            };
            var opened = Read(bridge, start)["snapshot"];
            S3BridgeCheck.Require(opened.Value<string>("ruleset") == "m2" && opened.Value<long>("seed") == seed,
                "M2 开局未保留规则模式或整数种子");
            var openedWorld = (JObject)opened;
            S3BridgeCheck.Require(S3WorldLoop.CanCultivateIn(openedWorld, "practice") &&
                S3WorldLoop.CanCultivateIn(openedWorld, "player_sense") &&
                !S3WorldLoop.CanCultivateIn(openedWorld, "magic") && !S3WorldLoop.CanCultivateIn(openedWorld, "society"),
                "客户端施法、引气、神识或秘境入口未匹配实际场景能力");
            var coord = opened["current_chunk"];
            var chunk = Read(bridge, new JObject { ["op"] = "chunk_data", ["coord"] = coord.DeepClone() });
            S3BridgeCheck.Require(chunk["chunk"]["biome_weights"]?.HasValues == true, "M2 区块未返回群系权重");

            var step = new JObject { ["op"] = "step", ["actions"] = new JArray(),
                ["m2_actions"] = new JArray(new JObject { ["kind"] = "probe_spirit" }) };
            var stepped = Read(bridge, step)["snapshot"];
            var result = stepped["m2_results"]?[0];
            S3BridgeCheck.Require(stepped.Value<long>("tick") == 1 && result?.Value<string>("kind") == "probe_spirit"
                && result.Value<bool>("applied") && result.Value<float>("mana_spent") > 0,
                "M2 神识动作未返回实际结果");
            var mana = stepped["cultivation"].Value<float>("mana");
            S3BridgeCheck.Require(mana == 80f - result.Value<float>("mana_spent"), "M2 回执扣费与正式状态不一致");
            var signals = Read(bridge, new JObject { ["op"] = "m2_state", ["domain"] = "signals" });
            S3BridgeCheck.Require(signals.Value<long>("tick") == 1 && signals["scene"] is JObject,
                "M2 表现状态查询未使用同一世界步");
            var save = Path.Combine(Path.GetTempPath(), "S5 接线存档 " + Guid.NewGuid() + ".json");
            try
            {
                Read(bridge, new JObject { ["op"] = "save", ["path"] = save });
                Read(bridge, step);
                var loaded = Read(bridge, new JObject { ["op"] = "load", ["path"] = save })["snapshot"];
                S3BridgeCheck.Require(loaded.Value<string>("ruleset") == "m2" && loaded.Value<long>("tick") == 1
                    && loaded["cultivation"].Value<float>("mana") == mana, "M2 读档未恢复扣费后时点");
            }
            finally { File.Delete(save); }
            Debug.Log("S5_BRIDGE_PASS");
        }

        public static void VerifyLegacy()
        {
            using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
            var path = Path.Combine(Path.GetTempPath(), "S5 旧档 " + Guid.NewGuid() + ".json");
            try
            {
                Read(bridge, new JObject
                {
                    ["op"] = "start", ["ruleset"] = "m2", ["active_radius"] = 0,
                    ["flat_ground"] = 0, ["m2_practice"] = new JObject { ["realm"] = 1 },
                });
                Read(bridge, new JObject { ["op"] = "save", ["path"] = path });
                Read(bridge, S5WorldLaunch.Start(7493989779944605365L));
                var loaded = (JObject)Read(bridge, new JObject { ["op"] = "load", ["path"] = path })["snapshot"];
                S3BridgeCheck.Require(loaded.Value<string>("ruleset") == "m2" && loaded["m2_results"] == null &&
                    loaded["cultivation"].Value<int>("realm") == 1 && loaded["m2_action_domains"] is JArray { Count: 0 } &&
                    !new[] { "practice", "magic", "player_sense", "society" }.Any(domain => S3WorldLoop.CanCultivateIn(loaded, domain)),
                    "无修仙场景的旧档暴露了不可用的修仙指令");
                var stepped = Read(bridge, new JObject
                {
                    ["op"] = "step", ["meditate"] = true, ["actions"] = new JArray(),
                })["snapshot"];
                S3BridgeCheck.Require(stepped.Value<long>("tick") == 1 && stepped["cultivation"].Value<bool>("meditating") &&
                    stepped["cultivation"].Value<float>("mana") > 0, "旧档未能继续自然步进和吐纳");
            }
            finally { File.Delete(path); }
            Debug.Log("S5_LEGACY_BRIDGE_PASS");
        }

        static void VerifyHarbor(S5LandmarkViews views, Transform root)
        {
            // 真实入口位于两个区块的公共边，构造东西不同坡度，故意先交付入口再交付邻块。
            JObject Chunk(int cx)
            {
                var height = new JArray();
                for (int row = 0; row <= 32; ++row)
                {
                    var line = new JArray();
                    for (int col = 0; col <= 32; ++col)
                        line.Add(32f + ((cx - 37) * 128 + col * 4) * (cx == 37 ? -.06f : -.08f));
                    height.Add(line);
                }
                return new JObject
                {
                    ["op"] = "chunk_data",
                    ["chunk"] = new JObject
                    {
                        ["coord"] = new JArray(cx, 8), ["size_m"] = 128, ["height"] = height,
                        ["landmarks"] = new JArray(new JObject
                        {
                            ["id"] = "coastal-mountain-port", ["owns_entrance"] = cx == 37,
                            ["entrance_xz"] = new JArray(4736, 1098), ["center_xz"] = new JArray(4736, 1152)
                        })
                    }
                };
            }
            views.Sync(new JObject { ["active_chunks"] = new JArray(new JArray(36, 8), new JArray(37, 8)) });
            views.Receive(Chunk(37));
            views.Receive(Chunk(36));
            views.Receive(Chunk(37));
            var port = root.Find("coastal-mountain-port");
            var filters = port.GetComponentsInChildren<MeshFilter>();
            foreach (var part in new[] { "RoadPaving", "Solid_PierPlanks", "Solid_HarborStoneQuay" })
            {
                var filter = filters.Single(item => item.name == part);
                var expected = part == "RoadPaving" ? .0315f : part == "Solid_PierPlanks" ? .085f : .165f;
                var top = filter.sharedMesh.vertices.Select(v => filter.transform.TransformPoint(v))
                    .Select(v => v.y - (32f + (v.x - 4736) * (v.x >= 4736 ? -.06f : -.08f))).ToArray();
                S3BridgeCheck.Require(Mathf.Abs(top.Max() - expected) < .002f &&
                    top.Count(y => Mathf.Abs(y - expected) < .002f) > 8, $"魁星岛 {part} 未按两侧地形贴地");
                if (part != "RoadPaving")
                    S3BridgeCheck.Require(filter.GetComponent<MeshCollider>().sharedMesh == filter.sharedMesh,
                        $"魁星岛 {part} 镜头碰撞仍使用旧网格");
            }
            views.Reset();
        }

        public static void VerifyLandmark()
        {
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            S3BridgeCheck.Require(art, "地标预览缺少已导入清单");
            var host = new GameObject("M2 地标桥接检查");
            try
            {
                using var views = new S5LandmarkViews(host.transform, art);
                using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
                var opened = (JObject)Read(bridge, new JObject
                {
                    ["op"] = "start", ["ruleset"] = "m2", ["active_radius"] = 0,
                    ["m2_world"] = new JObject { ["geography"] = true },
                })["snapshot"];
                views.Sync(opened);
                var reply = Read(bridge, new JObject { ["op"] = "chunk_data", ["coord"] = opened["current_chunk"].DeepClone() });
                views.Receive(reply);
                views.Receive(reply);
                var root = host.transform.GetChild(0);
                var site = root.Find("shenshou-valley");
                var entry = Array.Find(art.landmarks, item => item.id == "shenshou-valley");
                S3BridgeCheck.Require(site && root.childCount == 1 &&
                    !Array.Exists(site.GetComponentsInChildren<Transform>(false), child => child.name == "Solid_Terrain"),
                    "地标回执重复生成或保留了重复地表");
                var point = site.TransformPoint(entry.entrance);
                S3BridgeCheck.Require(Mathf.Abs(point.x - 64f) < .001f && Mathf.Abs(point.z + 6f) < .001f
                    && Vector3.Dot(site.up, Vector3.up) > .999f, "地标入口偏离参考坐标或旋转翻转");
                Physics.SyncTransforms();
                var floor = site.GetComponentsInChildren<Transform>()
                    .Single(node => node.name == "Solid_ApothecaryFloor");
                var collision = floor.GetComponentInChildren<MeshCollider>();
                S3BridgeCheck.Require(collision && HasFloorHit(collision), "镜头与瞄准未获得 S4 药庐的实际网格");
                var moved = (JObject)Read(bridge, new JObject
                {
                    ["op"] = "teleport", ["position"] = new JArray(-576, 100, 64),
                })["snapshot"];
                views.Sync(moved);
                S3BridgeCheck.Require(root.childCount == 0, "地标入口区离场后仍残留模型");

                views.Sync(opened);
                views.Receive(reply);
                views.Reset();
                S3BridgeCheck.Require(root.childCount == 0, "世界切换后仍残留旧地标");

                views.Sync(opened);
                views.Receive(reply);
                var noGeography = (JObject)Read(bridge, new JObject
                {
                    ["op"] = "start", ["ruleset"] = "m2", ["active_radius"] = 0,
                })["snapshot"];
                views.Sync(noGeography);
                var empty = Read(bridge, new JObject { ["op"] = "chunk_data", ["coord"] = noGeography["current_chunk"].DeepClone() });
                S3BridgeCheck.Require(empty["chunk"]["landmarks"] == null, "无地理场景意外返回地标");
                views.Receive(empty);
                S3BridgeCheck.Require(root.childCount == 0, "同区块收到无地标回执后仍残留旧地标");
                VerifyHarbor(views, root);
                Debug.Log("S5_LANDMARK_BRIDGE_PASS");
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        static bool HasFloorHit(MeshCollider floor)
        {
            var bounds = floor.bounds;
            for (int z = 1; z < 5; z++)
                for (int x = 1; x < 5; x++)
                {
                    var point = new Vector3(Mathf.Lerp(bounds.min.x, bounds.max.x, x / 5f),
                        bounds.max.y + 1f, Mathf.Lerp(bounds.min.z, bounds.max.z, z / 5f));
                    if (floor.Raycast(new Ray(point, Vector3.down), out _, bounds.size.y + 2f)) return true;
                }
            return false;
        }

        public static void VerifyPlay()
        {
            using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
            const string target = "m2:unity-spell-target";
            var request = S5WorldLaunch.Start(7493989779944605365L);
            request["flat_ground"] = 0;
            request["active_radius"] = 0;
            request["m2_practice"] = new JObject { ["realm"] = 1, ["mana"] = 100 };
            request["m2_entities"] = new JArray(new JObject
            {
                ["id"] = target, ["pos"] = new JArray(67, .875, 64), ["material"] = "flesh",
                ["half"] = new JArray(.5, .875, .5), ["static"] = true,
            });
            Read(bridge, request);
            var expectedMana = 100f;
            foreach (var spell in new[] { "metal", "wood", "water", "fire", "earth" })
            {
                var started = Step(bridge, new JObject
                {
                    ["kind"] = "begin_cast", ["spell"] = spell, ["target"] = target, ["strength"] = .25,
                });
                var windup = started["m2_results"]?[0];
                S3BridgeCheck.Require(windup?.Value<string>("phase") == "windup" && windup.Value<float>("mana_spent") == 0f,
                    $"{spell} 未进入正式前摇");
                var released = Step(bridge, null, 2);
                var result = released["m2_results"]?[0];
                S3BridgeCheck.Require(result?.Value<string>("phase") == "released" && result.Value<string>("spell") == spell &&
                    result.Value<string>("target") == target && result.Value<float>("mana_spent") > 0,
                    $"{spell} 未在正式前摇结束后命中");
                expectedMana -= result.Value<float>("mana_spent");
                S3BridgeCheck.Require(released["cultivation"].Value<float>("mana") == expectedMana, $"{spell} 扣费与世界存量不符");
                Step(bridge);
            }
            var door = new JArray(6144, .875, 2248);
            var entrance = Read(bridge, new JObject { ["op"] = "m2_geography", ["position"] = door.DeepClone() });
            S3BridgeCheck.Require(entrance["geography"]["landmarks"]?[0]?.Value<string>("id") == "xutian-inner-hall",
                "实际地图未找到虚天殿入口");
            Read(bridge, new JObject { ["op"] = "teleport", ["position"] = door });
            var enter = new JObject { ["kind"] = "enter_event", ["event"] = "xutian" };
            var early = Step(bridge, enter);
            S3BridgeCheck.Require(early["m2_results"]?[0]?.Value<string>("reason") == "event_closed",
                "虚天殿开放前未拒绝入境");
            var remaining = 480 - early.Value<int>("tick");
            while (remaining > 0)
            {
                var batch = Math.Min(remaining, 120);
                Step(bridge, null, batch);
                remaining -= batch;
            }
            var admitted = Step(bridge, enter)["m2_results"]?[0];
            var repeated = Step(bridge, enter)["m2_results"]?[0];
            S3BridgeCheck.Require(admitted?.Value<bool>("accepted") == true && admitted.Value<bool>("new_admission") &&
                repeated?.Value<bool>("accepted") == true && !repeated.Value<bool>("new_admission"),
                "开放后未按正式秘境窗口及唯一里程碑登记");
            Debug.Log("S5_PLAY_BRIDGE_PASS spells=5 xutian=1");
        }

        public static void VerifyEntityArt()
        {
            const string npc = "m2:story:core-wang-chan", jar = "m2:unity-green-vial", bag = "m2:story:spirit-pouch";
            const string actor = "m2:player";
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            S3BridgeCheck.Require(art && art.props?.Length == 17, "请先载入 S4 道具交接清单");
            var host = new GameObject("M2 唯一实体视图检查");
            var shader = Shader.Find("Universal Render Pipeline/Lit");
            var material = new Material(shader);
            var path = Path.Combine(Path.GetTempPath(), "S5 唯一实体 " + Guid.NewGuid() + ".json");
            try
            {
                using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
                using var views = new S3WorldViews(host.transform, shader, material, art);
                var start = S5WorldLaunch.Start(7493989779944605365L);
                start["flat_ground"] = 0;
                start["active_radius"] = 0;
                start["m2_practice"] = new JObject { ["realm"] = 1, ["mana"] = 100 };
                start["m2_world"]["relics"] = new JObject
                {
                    ["items"] = new JObject { [bag] = new JObject { ["kind"] = "bag", ["capacity"] = 1.0 } },
                };
                start["m2_entities"] = new JArray(
                    new JObject { ["id"] = npc, ["kind"] = "character", ["material"] = "flesh",
                        ["pos"] = new JArray(67, .875, 67), ["vel"] = new JArray(1.2, 0, 0),
                        ["half"] = new JArray(.32, .875, .32) },
                    PropEntity(jar, "ep003-green-vial", "metal", 64.68),
                    PropEntity(bag, "container", "cloth", 64.50));
                var opened = (JObject)Read(bridge, start)["snapshot"];
                views.Sync(opened);
                views.Sync(opened);
                S3BridgeCheck.Require(views.Evidence(npc)?.Value<string>("pose") == "walk" &&
                    views.Evidence(jar)?.Value<string>("visual_asset") == "ep003-green-vial" &&
                    views.Evidence(bag)?.Value<string>("visual_asset") == "spirit-pouch" &&
                    ViewCount(host, npc) == ViewCount(host, jar) && ViewCount(host, jar) == 1,
                    "实际角色速度或同一唯一物品多次回执的显示不符");
                var npcView = host.transform.Find("World views/" + npc);
                S3BridgeCheck.Require(npcView && npcView.GetComponentInChildren<Animator>().isHuman,
                    "王蝉的实际视图缺少人形动画骨架");

                var registration = new JArray(new JObject { ["kind"] = "spawn_creature", ["identity"] = actor,
                    ["event_id"] = "unity-spawn-player", ["region"] = new JArray(0, 0) });
                foreach (var item in new[] { jar, bag })
                {
                    registration.Add(new JObject { ["kind"] = "spawn_item", ["identity"] = item,
                        ["event_id"] = "unity-spawn:" + item, ["region"] = new JArray(0, 0) });
                    registration.Add(new JObject { ["kind"] = "transfer_item", ["identity"] = item,
                        ["event_id"] = "unity-holds:" + item, ["holder"] = actor });
                }
                Read(bridge, new JObject { ["op"] = "step", ["m2_events"] = registration });
                var struck = (JObject)Step(bridge, new JObject { ["kind"] = "cast", ["spell"] = "metal",
                    ["target"] = npc, ["strength"] = .25 });
                views.Sync(struck);
                S3BridgeCheck.Require(struck["m2_results"]?[0]?.Value<float>("damage") > 0 &&
                    views.Evidence(npc)?.Value<string>("pose") == "hit-reaction", "实扣伤势未驱动受击动作");

                var store = new JObject { ["kind"] = "store_item", ["actor"] = actor, ["container"] = bag, ["item"] = jar };
                var stored = (JObject)Step(bridge, store);
                views.Sync(stored);
                S3BridgeCheck.Require(stored["m2_results"]?[0]?.Value<bool>("applied") == true &&
                    views.Evidence(jar) == null && ViewCount(host, jar) == 0, "真实收纳后仍显示唯一物品");
                Read(bridge, new JObject { ["op"] = "save", ["path"] = path });
                views.Sync((JObject)Read(bridge, new JObject { ["op"] = "load", ["path"] = path })["snapshot"]);
                S3BridgeCheck.Require(views.Evidence(jar) == null, "读档后的包内物品重新露出");
                store["kind"] = "retrieve_item";
                var retrieved = (JObject)Step(bridge, store);
                views.Sync(retrieved);
                views.Sync(retrieved);
                var identity = Read(bridge, new JObject { ["op"] = "m2_identity", ["identity"] = jar })["state"];
                S3BridgeCheck.Require(retrieved["m2_results"]?[0]?.Value<bool>("applied") == true &&
                    identity?.Value<string>("holder") == actor && ViewCount(host, jar) == 1 &&
                    views.Evidence(jar)?.Value<string>("visual_asset") == "ep003-green-vial", "取出后原身份或视图有重复");
                Debug.Log("S5_ENTITY_ART_PASS actors=1 unique_items=2");
            }
            finally
            {
                File.Delete(path);
                UnityEngine.Object.DestroyImmediate(material);
                UnityEngine.Object.DestroyImmediate(host);
            }
        }

        static JObject PropEntity(string id, string kind, string material, double x) => new()
        {
            ["id"] = id, ["kind"] = kind, ["material"] = material, ["pos"] = new JArray(x, .875, 64),
            ["half"] = new JArray(.15, .12, .15), ["mass"] = .4, ["static"] = true, ["solid"] = false,
        };

        static int ViewCount(GameObject host, string identity) =>
            host.GetComponentsInChildren<Transform>().Count(node => node.name == identity);

        public static void VerifyActorConditions()
        {
            var host = new GameObject("生态状态验收");
            try
            {
                using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
                using var ecology = new S5EcologyViews(host.transform, Resources.Load<S5WorldArt>("S5WorldArt"));
                var shader = Shader.Find("Universal Render Pipeline/Particles/Unlit");
                using var effects = new S3Effects(host.transform, shader, shader);
                var start = S5WorldLaunch.Start(7493989779944605365L);
                start["flat_ground"] = 0;
                start["active_radius"] = 0;
                var actors = new JArray();
                foreach (var condition in new[] { "normal", "poisoned", "frozen", "dying", "death" })
                    actors.Add(new JObject
                    {
                        ["id"] = "m2:" + condition, ["species"] = "ling-yu-ling",
                        ["position"] = new JArray(67 + actors.Count * 3, 0, 64),
                        ["health"] = condition == "death" ? 0 : condition == "dying" ? 20 : 100,
                        ["poison"] = condition == "normal" ? 0 : .5,
                        ["frozen"] = condition == "frozen" ? .9 : 0,
                        ["realm"] = 4, ["escape"] = condition == "death",
                    });
                start["m2_world"]["ecology"] = new JObject { ["creatures"] = actors };
                ecology.Sync((JObject)Read(bridge, start)["snapshot"]);
                var reply = EcologyReply(bridge);
                ecology.Receive(reply);
                var colors = new HashSet<Color>();
                foreach (var actor in actors)
                {
                    var id = actor.Value<string>("id");
                    var body = host.GetComponentsInChildren<Transform>().Single(t => t.name == id);
                    var condition = ecology.Evidence(id).Value<string>("condition");
                    S3BridgeCheck.Require(id == "m2:" + condition, "生态状态不符 " + id);
                    var renderer = body.GetComponentsInChildren<Renderer>().First(r => r.sharedMaterial);
                    var block = new MaterialPropertyBlock();
                    renderer.GetPropertyBlock(block, 0);
                    if (condition == "normal") S3BridgeCheck.Require(block.isEmpty, "正常角色受到其他实例染色");
                    else S3BridgeCheck.Require(!block.isEmpty && colors.Add(block.GetColor(
                        renderer.sharedMaterial.HasProperty("_BaseColor") ? "_BaseColor" : "baseColorFactor")),
                        "缺少独立状态色 " + id);
                }
                var healed = (JObject)reply.DeepClone();
                foreach (var row in healed["scene"]["creatures"])
                    if (row.Value<string>("id") == "m2:poisoned") row["poison"] = 0;
                ecology.Receive(healed);
                var restored = host.GetComponentsInChildren<Transform>().Single(t => t.name == "m2:poisoned");
                S3BridgeCheck.Require(!restored.GetComponentsInChildren<Renderer>().Any(r => r.HasPropertyBlock()),
                    "解毒后仍有染色");
                var escaped = (JObject)Step(bridge);
                effects.Sync(escaped);
                effects.Sync(escaped);
                S3BridgeCheck.Require(ViewCount(host, "元婴遁出") == 1, "遁出外观缺失或重复");
                effects.Sync((JObject)Step(bridge, ticks: 240));
                S3BridgeCheck.Require(ViewCount(host, "元婴遁出") == 0, "遁出结束仍有残留");
                Debug.Log("S5_ACTOR_CONDITIONS_PASS");
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        public static void VerifyEcologyArt()
        {
            const string cleric = "m2:unity-ling-yu-ling";
            const string beast = "m2:story:armored-pavilion-beast";
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            S3BridgeCheck.Require(art, "请先载入 S4 角色与妖兽清单");
            var host = new GameObject("M2 生态角色检查");
            try
            {
                using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
                using var ecology = new S5EcologyViews(host.transform, art);
                var start = S5WorldLaunch.Start(7493989779944605365L);
                start["flat_ground"] = 0;
                start["active_radius"] = 0;
                start["m2_world"]["ecology"] = new JObject
                {
                    ["creatures"] = new JArray(
                        new JObject { ["id"] = cleric, ["species"] = "ling-yu-ling", ["position"] = new JArray(67, 0, 64),
                            ["speed"] = 2, ["waypoints"] = new JArray { new JArray(75, 0, 64) } },
                        new JObject { ["id"] = beast, ["position"] = new JArray(195, 0, 64), ["frozen"] = .95 }),
                };
                var opened = (JObject)Read(bridge, start)["snapshot"];
                S3BridgeCheck.Require(opened["m2_observation_domains"]?.Values<string>().Contains("ecology") == true &&
                    !opened["entities"].Any(entity => entity.Value<string>("id") is cleric or beast),
                    "生态身份没有以独立观察领域提供");
                ecology.Sync(opened);
                var first = EcologyReply(bridge);
                ecology.Receive(first);
                ecology.Receive(first);
                S3BridgeCheck.Require(ecology.Evidence(cleric)?.Value<string>("asset") == "ling-yu-ling" &&
                    ViewCount(host, cleric) == 1 && ecology.Evidence(beast) == null &&
                    first["scene"]["creatures"].Count() == 1, "初始可视生态重复出现或读到了邻区生物");
                var progressed = (JObject)Step(bridge, null, 6);
                ecology.Sync(progressed);
                var walking = EcologyReply(bridge);
                ecology.Receive(walking);
                ecology.Render(1f);
                var moved = ecology.Evidence(cleric);
                S3BridgeCheck.Require(moved?.Value<string>("pose") == "walk" &&
                    moved["position"][0].Value<float>() > 67f && ViewCount(host, cleric) == 1,
                    "生态独立视图没有跟随真实巡逻速度");
                var identity = Read(bridge, new JObject { ["op"] = "m2_identity", ["identity"] = cleric })["state"];
                S3BridgeCheck.Require(identity?.Value<string>("kind") == "creature" && identity.Value<bool>("alive"),
                    "生态视图缺少对应唯一生物账");

                ecology.Sync((JObject)Read(bridge, new JObject
                {
                    ["op"] = "teleport", ["position"] = new JArray(192, .875, 64),
                })["snapshot"]);
                ecology.Receive(EcologyReply(bridge));
                S3BridgeCheck.Require(ecology.Evidence(cleric) == null && ViewCount(host, cleric) == 0 &&
                    ecology.Evidence(beast)?.Value<string>("asset") == "armored-pavilion-beast" &&
                    ecology.Evidence(beast).Value<bool>("frozen") && ViewCount(host, beast) == 1,
                    "跨区后生态视图未卸载或未显示正确的冻结角兽");
                ecology.Reset();
                S3BridgeCheck.Require(ViewCount(host, beast) == 0, "世界加载后仍保留上一个生态视图");
                Debug.Log("S5_ECOLOGY_ART_PASS cleric=1 beast=1");
            }
            finally { UnityEngine.Object.DestroyImmediate(host); }
        }

        static JObject EcologyReply(S3WorldProcess bridge) => Read(bridge,
            new JObject { ["op"] = "m2_state", ["domain"] = "ecology", ["visible_only"] = true });

        public static void VerifyCampaignArt()
        {
            const string junior = "m2:story:core-li-feiyu";
            const string jar = "m2:story:ep003-green-vial";
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            S3BridgeCheck.Require(art, "请先载入 S4 场景资源");
            var host = new GameObject("M2 普通开局表现检查");
            var shader = Shader.Find("Universal Render Pipeline/Lit");
            var material = new Material(shader);
            try
            {
                using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
                using var ecology = new S5EcologyViews(host.transform, art);
                using var world = new S3WorldViews(host.transform, shader, material, art);
                var start = S5WorldLaunch.Start(4611686020453509204L, campaign: true);
                var opened = (JObject)Read(bridge, start)["snapshot"];
                S3BridgeCheck.Require(opened["cultivation"].Value<int>("realm") == 0, "普通世界没有从凡人开始");
                var stepped = (JObject)Step(bridge);
                ecology.Sync(stepped);
                ecology.Receive(EcologyReply(bridge));
                world.Sync(stepped);
                S3BridgeCheck.Require(ecology.Evidence(junior)?.Value<string>("asset") == "core-li-feiyu" &&
                    world.Evidence(jar)?.Value<string>("visual_asset") == "ep003-green-vial" &&
                    ViewCount(host, junior) == 1 && ViewCount(host, jar) == 1,
                    "普通神手谷开局未显示唯一厉飞雨或小绿瓶");
                S3BridgeCheck.Require(world.NearbyItem == jar && world.ItemDistance > 2 && world.ItemDistance <= 6,
                    "出生点应提示靠近小绿瓶");
                var jarState = Read(bridge, new JObject { ["op"] = "m2_identity", ["identity"] = jar })["state"];
                var juniorState = Read(bridge, new JObject { ["op"] = "m2_identity", ["identity"] = junior })["state"];
                S3BridgeCheck.Require(jarState?.Value<string>("kind") == "item" && jarState.Value<string>("holder") == null &&
                    juniorState?.Value<string>("kind") == "creature" && juniorState.Value<bool>("alive"),
                    "普通开局的场景角色或物品没有保持世界身份");
                Debug.Log("S5_CAMPAIGN_ART_PASS start=shenshou-valley actors=1 unique_items=1");
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(material);
                UnityEngine.Object.DestroyImmediate(host);
            }
        }

        public static void VerifyCampaignInteractions()
        {
            const string permit = "m2:story:outer-sea-permit";
            const string port = "m2:story:kuixing-port";
            const string sea = "m2:story:outer-sea-transport-hall";
            const string ruin = "m2:story:xutian";
            const string formation = "m2:story:xutian-core";
            const string tripod = "m2:story:xutian-tripod-ep116";
            const string herb = "m2:story:hundred-herb-garden";
            using var bridge = S3WorldProcess.OpenM2(S3WorldLoop.RuntimeRoot, true);
            var start = S5WorldLaunch.Start(4611686020453509204L, campaign: true);
            start["active_radius"] = 0;
            start["flat_ground"] = 0;
            start["m2_practice"] = new JObject { ["realm"] = 3, ["mana"] = 90 };
            start["m2_field"] = new JObject { ["base_spirit"] = 1.0 };
            var opened = Read(bridge, start)["snapshot"];
            S3BridgeCheck.Require(opened["m2_observation_domains"]?.Values<string>().Contains("campaign") == true,
                "普通世界没有提供机关查询能力");
            Step(bridge);
            var relics = Read(bridge, new JObject { ["op"] = "m2_state", ["domain"] = "relics" })["scene"];
            var choices = new List<S3Game.CampaignChoice>();

            JToken Travel(JToken position) => Read(bridge, new JObject { ["op"] = "teleport", ["position"] = position.DeepClone() })["snapshot"];
            void ReadNearby()
            {
                var reply = Read(bridge, new JObject { ["op"] = "m2_state", ["domain"] = "campaign" });
                S3Game.CampaignChoice.Read(reply, choices);
            }
            JToken Use(string kind, string domain = "relics")
            {
                ReadNearby();
                S3BridgeCheck.Require(choices.Count > 0 && choices[0].Domain == domain &&
                    choices[0].Action.Value<string>("kind") == kind && choices[0].Label.Length > 0,
                    $"附近没有预期的{kind}操作提示");
                return Step(bridge, choices[0].Action);
            }
            JToken Result(JToken response, string kind) => response["m2_results"].Single(row => row.Value<string>("kind") == kind);

            Travel(relics["portals"][port]["position"]);
            var denied = Use("teleport");
            S3BridgeCheck.Require(!Result(denied, "teleport").Value<bool>("applied"), "没有凭证时传送未被拒绝");
            Read(bridge, new JObject { ["op"] = "step", ["actions"] = new JArray(new JObject
            {
                ["kind"] = "pickup", ["target"] = permit, ["source"] = "player",
            }) });
            var arrived = Use("teleport");
            S3BridgeCheck.Require(Result(arrived, "teleport").Value<bool>("applied") &&
                JToken.DeepEquals(arrived["player"]["pos"], relics["portals"][sea]["position"]) &&
                arrived["cultivation"].Value<float>("mana") == 78, "传送没有抵达实际对端或扣费不符");
            var returned = Use("teleport");
            S3BridgeCheck.Require(Result(returned, "teleport").Value<bool>("applied") &&
                JToken.DeepEquals(returned["player"]["pos"], relics["portals"][port]["position"]) &&
                returned["cultivation"].Value<float>("mana") == 66, "双向提示未使用实际对端与同一凭证");

            Travel(new JArray(6144, .875, 2248));
            var enter = new JObject { ["kind"] = "enter_event", ["event"] = "xutian" };
            var early = Step(bridge, enter);
            S3BridgeCheck.Require(!Result(early, "enter_event").Value<bool>("accepted"), "虚天殿提前入境未被拒绝");
            int remaining = 480 - early.Value<int>("tick");
            while (remaining > 0)
            {
                var batch = Math.Min(240, remaining);
                Step(bridge, null, batch);
                remaining -= batch;
            }
            S3BridgeCheck.Require(Result(Step(bridge, enter), "enter_event").Value<bool>("accepted"), "虚天殿开殿后未允许入境");
            var gates = relics["ruins"][ruin]["gates"];
            for (var index = 0; index < gates.Count(); index++)
            {
                Travel(gates[index]);
                S3BridgeCheck.Require(Result(Use("pass_ruin_gate"), "pass_ruin_gate").Value<int>("gate") == index + 1,
                    "虚天殿三道机关未按实际次序结算");
            }
            Travel(relics["formations"][formation]["position"]);
            S3BridgeCheck.Require(Result(Use("break_formation"), "break_formation").Value<bool>("applied"), "内殿阵眼未破开");
            S3BridgeCheck.Require(Result(Use("claim_ruin"), "claim_ruin").Value<string>("item") == tripod, "虚天鼎未通过普通机关取得");
            ReadNearby();
            S3BridgeCheck.Require(!choices.Exists(choice => choice.Action.Value<string>("kind") == "claim_ruin"),
                "已取出的鼎仍留下重复领取提示");

            var field = Read(bridge, new JObject { ["op"] = "m2_state", ["domain"] = "resources" })["scene"]["plants"][herb]["position"];
            Travel(field);
            // 已成熟植株用真实存读档进入近处交互，成长时钟另由冻结考卷验收。
            var save = Path.Combine(Path.GetTempPath(), "S5 灵草回执 " + Guid.NewGuid() + ".json");
            try
            {
                Read(bridge, new JObject { ["op"] = "save", ["path"] = save });
                var data = JObject.Parse(File.ReadAllText(save));
                data["world"]["cultivation_runtime"]["resources"]["plants"][herb]["progress"] = 1.0;
                File.WriteAllText(save, data.ToString());
                Read(bridge, new JObject { ["op"] = "load", ["path"] = save });
            }
            finally { File.Delete(save); }
            S3BridgeCheck.Require(Result(Use("harvest_herb", "resources"), "harvest_herb").Value<bool>("ok"),
                "百药园未通过近处提示实际采收成熟灵草");
            Debug.Log("S5_CAMPAIGN_INTERACTIONS_PASS portals=2 gates=3 tripod=1 harvest=1");
        }

        public static void VerifyCampaignQueryUnderLoad()
        {
            var mode = S5WorldLaunch.Read(new[] { "-s5M2", "-s5Reference" });
            var host = new GameObject("M2 剧情查询");
            var material = new Material(Shader.Find("Hidden/InternalErrorShader"));
            try
            {
                using var chunks = new S3ChunkStream(host.transform, material, material);
                var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
                using var loop = (S3WorldLoop)Activator.CreateInstance(typeof(S3WorldLoop), flags, null,
                    new object[] { chunks, 4611686020453509204L, true, mode }, null);
                long queriedAt = -1;
                loop.CampaignReceived += reply => queriedAt = reply.Value<long>("tick");
                var deadline = System.Diagnostics.Stopwatch.StartNew();
                double clock = 0.0;
                while (queriedAt < 6 && loop.Clock.Tick < 36 && deadline.Elapsed.TotalSeconds < 30 && loop.Error == null)
                {
                    // 每次都有待推进的世界步，检验机关查询仍能出队。
                    loop.Pump(clock += .05, () => new JArray());
                    System.Threading.Thread.Sleep(2);
                }
                S3BridgeCheck.Require(loop.Error == null && loop.SupportsCampaign, loop.Error ?? "普通开局应提供机关查询");
                S3BridgeCheck.Require(queriedAt >= 6, "持续步进挤占了机关查询");
                Debug.Log($"S5_CAMPAIGN_QUERY_PASS tick={queriedAt}");
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(material);
                UnityEngine.Object.DestroyImmediate(host);
            }
        }

        public static void VerifyCampaignEntrancePosition()
        {
            var output = Path.Combine(Path.GetTempPath(), "s5-entrance-" + Guid.NewGuid().ToString("N"));
            try
            {
                var type = typeof(S5WorldLaunch).Assembly.GetType("S3.S5CampaignQa", throwOnError: true);
                var instance = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
                var create = type.GetMethod("FromArguments");
                using var qa = (IDisposable)create.Invoke(null, new object[] { new[] { "-s5Qa", output } });
                var phase = type.GetField("part", instance);
                phase.SetValue(qa, Enum.Parse(phase.FieldType, "XutianEnter"));
                type.GetField("lastActionTick", instance).SetValue(qa, 69_601L);
                type.GetMethod("Observe", instance).Invoke(qa, new object[] { new JObject
                {
                    ["tick"] = 69_601,
                    ["player"] = new JObject { ["pos"] = new JArray(6077.40, 40.01, 2244.0), ["stance"] = "ground" },
                    ["cultivation"] = new JObject { ["realm"] = 4 },
                    ["collision_ready"] = true, ["collision_prefetched"] = true,
                } });
                S3BridgeCheck.Require(phase.GetValue(qa).ToString() == "XutianApproach",
                    "批量等候后走出入口，应先重新靠近再入殿");
                Debug.Log("S5_CAMPAIGN_ENTRANCE_PASS");
            }
            finally
            {
                if (Directory.Exists(output)) Directory.Delete(output, true);
            }
        }

        static JToken Step(S3WorldProcess bridge, JObject action = null, int ticks = 1)
        {
            var data = new JObject { ["op"] = "step", ["ticks"] = ticks };
            if (action != null) data["m2_actions"] = new JArray(action);
            return Read(bridge, data)["snapshot"];
        }

        static JObject Read(S3WorldProcess bridge, JObject request)
        {
            var reply = bridge.Send(request).GetAwaiter().GetResult();
            S3BridgeCheck.Require(reply.Value<bool>("ok"), reply.Value<string>("error"));
            return reply;
        }
    }
}

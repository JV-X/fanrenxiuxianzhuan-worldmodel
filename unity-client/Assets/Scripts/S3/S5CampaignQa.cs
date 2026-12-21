using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    sealed class S5CampaignQa : IDisposable
    {
        const string Port = "m2:story:kuixing-port";
        const string SeaPort = "m2:story:outer-sea-transport-hall";
        const string Permit = "m2:story:outer-sea-permit";
        const string Ruin = "m2:story:xutian";
        const string Core = "m2:story:xutian-core";
        const string Tripod = "m2:story:xutian-tripod-ep116";
        const string NascentSoul = "m2:player-breakthrough:4";
        const string PracticePost = "m2:story:yellow-maple-practice-post";
        const string PavilionBeast = "m2:story:armored-pavilion-beast";
        const string Vanguard = "m2:mulan-vanguard";
        const string FrontVictory = "m2:huanglong-battle-resolved";
        const string SwordSet = "m2:story:bamboo-cloud-swords-ep087";
        static readonly (string name, float strength)[] PracticeSpells =
            { ("metal", .24f), ("wood", .24f), ("earth", .24f), ("fire", .47f), ("water", 1f) };
        static readonly Vector3 SpiritEye = new(1216, 0, -257);
        static readonly Vector3 LuoyunCave = new(2304, 0, -1792);
        static readonly Vector3 YellowDragonFront = new(3324, 0, -2540);
        static readonly Vector3 HolyMountainEye = new(6272, 0, -1152);
        static readonly Vector3 KuixingSwordCase = new(4748, 0, -1164);
        static readonly Vector3 XutianEntrance = new(6144, 0, -2248);

        enum Part
        {
            Road, Initiate, Cultivate, PracticeMagic, CaveApproach, VerifyNascentSoul, FillMana,
            FrontApproach, TrackBeast, VerifyBeast, FrontBattle, VerifyFront, Rise, Distance, RefuelApproach, Refuel, FindRelics,
            SwordApproach, SwordEquip, SwordForm, SwordRelease, PortApproach, PermitPickup, PortSend, PortReturn, PortAgain,
            XutianApproach, XutianEnter, GateApproach, Gate,
            CoreApproach, BreakCore, Claim, Save, Load, Inspect, Finished,
        }

        readonly string output;
        readonly StreamWriter frames, events;
        readonly Dictionary<Part, List<double>> frameTimes = new();
        readonly List<S3Game.CampaignChoice> choices = new();
        readonly HashSet<string> crossed = new(StringComparer.Ordinal);
        readonly double begun = Time.realtimeSinceStartupAsDouble;
        S3WorldLoop world;
        JObject current, saved;
        JToken relics, xutianWindow;
        Vector3 position, flightOrigin;
        Vector2Int breakthroughRegion;
        Vector2Int? beastRegion;
        Vector2Int beastDestination;
        Part part;
        long seenTick = -1, lastActionTick = -1, phaseTick;
        long nextPositionTick = 600;
        long releaseTick;
        float furthest, closest = float.PositiveInfinity;
        float castMana, castHealth;
        int gate, spells, errors, focusLossFrames, invalidResolutions, invalidCollisions, batchedTicks;
        bool finished, referenceOnly, readSave, sentLoad, testedNoPermit, trackedBeast, defendedFront, formedArray;
        string error;
        readonly bool capture = Array.IndexOf(Environment.GetCommandLineArgs(), "-s6Capture") >= 0;
        readonly List<(double time, string name)> captures = new();

        public static S5CampaignQa FromArguments(string[] args)
        {
            int flag = Array.IndexOf(args, "-s5Qa");
            return flag >= 0 && flag + 1 < args.Length ? new S5CampaignQa(Path.GetFullPath(args[flag + 1])) : null;
        }

        S5CampaignQa(string output)
        {
            this.output = output;
            Directory.CreateDirectory(output);
            frames = new StreamWriter(Path.Combine(output, "frames.csv"));
            events = new StreamWriter(Path.Combine(output, "events.ndjson"));
            frames.WriteLine("seconds,phase,tick,frame_ms,focused,width,height");
            Application.logMessageReceived += OnLog;
        }

        public void Bind(S3WorldLoop value, bool reference)
        {
            world = value;
            referenceOnly = reference;
            world.SnapshotReceived += Observe;
            world.QueryReceived += Read;
            world.CampaignReceived += Interact;
            world.ControlReceived += ReadSaveLoad;
            world.StepSent += RecordBatch;
        }

        void Observe(JObject snapshot)
        {
            current = snapshot;
            position = S3Wire.ToUnity(snapshot["player"]["pos"]);
            long tick = snapshot.Value<long>("tick");
            if (part == Part.Load && readSave)
            {
                if (!JToken.DeepEquals(saved, Memory(snapshot)))
                    Fail("读档没有恢复同一个时点、修为、坐标和携物");
                else
                {
                    Change(Part.Inspect, "真实存读档恢复世界");
                    world.Enqueue(new JObject { ["op"] = "m2_identity", ["identity"] = Tripod });
                }
                return;
            }
            if (tick == seenTick || finished) return;
            seenTick = tick;
            if (!snapshot.Value<bool>("collision_ready") || !snapshot.Value<bool>("collision_prefetched"))
                invalidCollisions++;
            if (phaseTick == 0 && tick == 0)
            {
                if (snapshot.Value<string>("ruleset") != "m2" || Realm != 0)
                    Fail("自动路线需从正常 M2 凡人开局");
                else Mark("凡人开局");
            }
            foreach (var result in snapshot["m2_results"] ?? new JArray()) ReadResult(result);
            if (finished) return;
            if (Measure(part) && tick >= nextPositionTick)
            {
                WriteEvent("取样", part.ToString());
                nextPositionTick = tick + 600;
            }
            switch (part)
            {
                case Part.Road when PlanarDistance(position, SpiritEye) <= 2f && Grounded:
                    Change(Part.Initiate, "步行抵达黄枫谷灵眼");
                    break;
                case Part.Initiate:
                    if (Settled && lastActionTick < tick)
                        Send("practice", "initiate_practice");
                    else if (tick - phaseTick > 240)
                        Fail("抵达灵眼后十秒内未能站稳引气");
                    break;
                case Part.Cultivate:
                    if (Realm == 3 && PlanarDistance(position, LuoyunCave) > 2f)
                    {
                        if (Practice.Value<float>("mana") >= Practice.Value<int>("mana_cap") - .2f)
                        {
                            world.QueueMeditationBatch(1, false);
                            Change(spells == PracticeSpells.Length ? Part.CaveApproach : Part.PracticeMagic,
                                spells == PracticeSpells.Length ? "结丹后前往落云宗结婴洞府" : "在黄枫谷木桩练习五行术");
                        }
                        else StayAndMeditate();
                        break;
                    }
                    if (Practice.Value<float>("progress") >= 1f)
                        Send("practice", "breakthrough");
                    else StayAndMeditate();
                    break;
                case Part.PracticeMagic:
                    ObservePracticeMagic(tick);
                    break;
                case Part.CaveApproach when PlanarDistance(position, LuoyunCave) <= 2f && Settled:
                    Change(Part.Cultivate, "落云宗灵眼落地闭关");
                    break;
                case Part.FillMana:
                    if (Practice.Value<float>("mana") >= Practice.Value<int>("mana_cap") - .2f)
                    {
                        world.QueueMeditationBatch(1, false);
                        Change(Part.FrontApproach, "元婴灵力回满，前往黄龙山");
                    }
                    else StayAndMeditate();
                    break;
                case Part.FrontApproach when PlanarDistance(position, YellowDragonFront) <= 2f && Settled:
                    Change(Part.TrackBeast, "抵达黄龙山，追踪驮亭角兽");
                    break;
                case Part.TrackBeast when tick - phaseTick > 600:
                    Fail("未在黄龙山观测到驮亭角兽越过区块");
                    break;
                case Part.TrackBeast:
                    // 观测属于通关动作，帧预算吃紧时也要排到服务请求队列。
                    if (lastActionTick < 0 || tick - lastActionTick >= 8)
                    {
                        world.Enqueue(new JObject { ["op"] = "m2_state", ["domain"] = "ecology", ["visible_only"] = true });
                        lastActionTick = tick;
                    }
                    break;
                case Part.FrontBattle:
                    ObserveFrontBattle(tick);
                    break;
                case Part.Rise when position.y >= flightOrigin.y + 115f:
                    Change(Part.Distance, "御剑升空");
                    break;
                case Part.Distance:
                    if (snapshot["player"].Value<string>("stance") != "flying")
                    {
                        Fail("五公里连续飞行中断");
                        break;
                    }
                    furthest = Mathf.Max(furthest, PlanarDistance(position, flightOrigin));
                    if (furthest >= 5000f)
                    {
                        Change(Part.RefuelApproach, "连续飞行超过五公里，前往天星城灵眼");
                    }
                    break;
                case Part.RefuelApproach when PlanarDistance(position, HolyMountainEye) <= 2f && Settled:
                    Change(Part.Refuel, "抵达天星城圣山灵眼");
                    break;
                case Part.Refuel:
                    if (Practice.Value<float>("mana") >= Practice.Value<int>("mana_cap") - .2f)
                    {
                        world.QueueMeditationBatch(1, false);
                        Change(Part.FindRelics, "圣山吐纳回满灵力");
                        world.Enqueue(new JObject { ["op"] = "m2_state", ["domain"] = "relics" });
                    }
                    else StayAndMeditate();
                    break;
                case Part.SwordApproach when Held(SwordSet):
                    Change(Part.SwordEquip, "捡到魁星岛青竹蜂云剑原件");
                    break;
                case Part.PortApproach when NearGround(Portal(Port), .65f):
                    Change(Part.PortSend, "抵达魁星岛古阵");
                    break;
                case Part.PermitPickup:
                    if (Held(Permit))
                        Change(Part.PortApproach, "拾取唯一传送凭证并返回阵台");
                    break;
                case Part.XutianApproach when AtXutianEntrance:
                    Change(Part.XutianEnter, "抵达虚天殿入口");
                    break;
                case Part.XutianEnter when !AtXutianEntrance:
                    Change(Part.XutianApproach, "等候期间离开入口，重新靠近");
                    break;
                case Part.XutianEnter:
                    if (lastActionTick < tick)
                    {
                        if (xutianWindow != null && TooLateToFinish(tick + 1))
                            world.QueueMeditationBatch(240, false);
                        else Send("society", "enter_event", ("event", "xutian"));
                    }
                    break;
                case Part.GateApproach when NearGround(GatePosition(), .65f):
                    Change(Part.Gate, "抵达秘境机关");
                    break;
                case Part.CoreApproach when NearGround(CorePosition, .65f):
                    Change(Part.BreakCore, "抵达内殿阵眼");
                    break;
            }
        }

        void ReadResult(JToken result)
        {
            var kind = result.Value<string>("kind");
            var applied = result.Value<bool>("applied") || result.Value<bool>("accepted");
            var reason = result.Value<string>("reason");
            switch (part)
            {
                case Part.Initiate when kind == "initiate_practice":
                    if (applied && Realm == 1)
                    {
                        Change(Part.Cultivate, "站稳后正常引气进入炼气");
                        world.Enqueue(new JObject { ["op"] = "save", ["path"] = Path.Combine(output, "灵眼起修检查点.json") });
                    }
                    else if (reason == "requirements_not_met" && seenTick - phaseTick <= 240) break;
                    else Fail("灵眼引气未成功（" + reason + "）");
                    break;
                case Part.Cultivate when kind == "breakthrough":
                    if (!applied) Fail("正常突破未成功（" + reason + "）");
                    else if (Realm == 4)
                    {
                        bool omen = current["transients"].Any(row => row.Value<string>("kind") == "nascent_soul_omen");
                        if (!omen) Fail("落云宗实际结婴未产生天兆");
                        else
                        {
                            breakthroughRegion = new Vector2Int(Mathf.FloorToInt(position.x / 128),
                                Mathf.FloorToInt(-position.z / 128));
                            Change(Part.VerifyNascentSoul, "落云宗实际结婴并产生天兆");
                            world.Enqueue(new JObject { ["op"] = "m2_identity", ["identity"] = NascentSoul });
                        }
                    }
                    else Mark($"正常突破至境界 {Realm}");
                    break;
                case Part.PortSend when kind == "teleport":
                    if (!testedNoPermit)
                    {
                        if (applied) Fail("未拾凭证时古阵错误放行");
                        else
                        {
                            testedNoPermit = true;
                            Change(Part.PermitPickup, "无凭证传送被拒绝");
                        }
                    }
                    else if (applied && NearGround(Portal(SeaPort), 1f))
                        Change(Part.PortReturn, "持凭证成功传往外海");
                    else Fail("魁星岛古阵未传到实际外海落点（" + reason + "）");
                    break;
                case Part.SwordEquip when kind == "equip_relic":
                    if (applied && Held(SwordSet)) Change(Part.SwordForm, "从普通交互祭起同一个法宝原件");
                    else Fail("青竹蜂云剑原件未祭起（" + reason + "）");
                    break;
                case Part.SwordForm when kind == "form_sword_array":
                    var swords = current["s5_sword_array"]?["swords"] as JArray;
                    if (!applied || !result.Value<bool>("complete") || swords == null ||
                        swords.Values<string>().Distinct().Count() != 72 || !JToken.DeepEquals(swords, result["swords"]))
                        Fail("大庚剑阵没有使用 72 柄不同的实剑");
                    else Change(Part.SwordRelease, "展开大庚剑阵并核对 72 柄实剑编号");
                    break;
                case Part.SwordRelease when kind == "detach_relic":
                    if (!applied || Held(SwordSet) || current["s5_sword_array"] != null)
                        Fail("大庚剑阵收回后仍在世界中生效");
                    else
                    {
                        formedArray = true;
                        Change(Part.PortApproach, "收回正式剑阵并腾出挂载点");
                    }
                    break;
                case Part.PortReturn when kind == "teleport":
                    if (applied && NearGround(Portal(Port), 1f))
                        Change(Part.PortAgain, "持原凭证成功返回魁星岛");
                    else Fail("外海古阵未传回实际魁星岛落点（" + reason + "）");
                    break;
                case Part.PortAgain when kind == "teleport":
                    if (applied && NearGround(Portal(SeaPort), 1f))
                        Change(Part.XutianApproach, "再次传往外海继续探索");
                    else Fail("第三次实际传送失败（" + reason + "）");
                    break;
                case Part.XutianEnter when kind == "enter_event":
                    if (applied) Change(Part.GateApproach, "虚天殿开放时获得真实入场资格");
                    else if (reason == "event_closed") world.QueueMeditationBatch(240, false);
                    else Fail("无法入殿（" + reason + "）");
                    break;
                case Part.Gate when kind == "pass_ruin_gate":
                    if (!applied || result.Value<int>("gate") != gate + 1)
                        Fail("秘境门结算失败或顺序错误（" + reason + "）");
                    else
                    {
                        gate++;
                        Change(gate == 3 ? Part.CoreApproach : Part.GateApproach, $"真实通过第 {gate} 道门");
                    }
                    break;
                case Part.BreakCore when kind == "break_formation":
                    if (applied) Change(Part.Claim, "真实破开内殿阵眼");
                    else Fail("阵眼未破开（" + reason + "）");
                    break;
                case Part.Claim when kind == "claim_ruin":
                    if (!applied || result.Value<string>("item") != Tripod)
                        Fail("未取得唯一虚天鼎（" + reason + "）");
                    else
                    {
                        Change(Part.Save, "真实取得唯一虚天鼎");
                        saved = Memory(current);
                        world.Enqueue(new JObject { ["op"] = "save", ["path"] = SavePath });
                    }
                    break;
            }
        }

        void ObservePracticeMagic(long tick)
        {
            var target = current["entities"].FirstOrDefault(row => row.Value<string>("id") == PracticePost);
            if (target == null)
            {
                Fail("黄枫谷五行木桩未加载");
                return;
            }
            var (spell, strength) = PracticeSpells[spells];
            var receipt = current["m2_results"].FirstOrDefault(row => row.Value<string>("spell") == spell &&
                row.Value<string>("target") == PracticePost);
            if (receipt != null)
            {
                if (!receipt.Value<bool>("applied"))
                {
                    Fail($"五行术 {spell} 未受理（{receipt.Value<string>("reason")}）");
                    return;
                }
                if (receipt.Value<string>("phase") == "windup")
                {
                    releaseTick = receipt.Value<long>("release_tick");
                    if (releaseTick <= tick || receipt.Value<float>("mana_spent") != 0)
                        Fail($"五行术 {spell} 前摇提前结算");
                    return;
                }
                var spent = receipt.Value<float>("mana_spent");
                bool effect = spell switch
                {
                    "fire" => target.Value<bool>("burning"),
                    "water" => !target.Value<bool>("burning") && receipt["effects"].Value<float>("steam") > 0,
                    _ => target.Value<float>("health") < castHealth && receipt.Value<float>("damage") > 0,
                };
                if (receipt.Value<string>("phase") != "released" || tick != releaseTick || spent <= 0 ||
                    Mathf.Abs(castMana - Practice.Value<float>("mana") - spent) > .001f || !effect)
                {
                    Fail($"五行术 {spell} 释放、扣费或木桩状态不符");
                    return;
                }
                spells++;
                releaseTick = 0;
                Mark($"五行术 {spell} 实际释放并改变木桩状态");
                if (spells == PracticeSpells.Length) Change(Part.Cultivate, "五行术经真实前摇、释放和扣费");
                return;
            }
            if (lastActionTick < 0 || releaseTick == 0 && tick > lastActionTick + 1)
            {
                castMana = Practice.Value<float>("mana");
                castHealth = target.Value<float>("health");
                world.Cultivate("magic", new JObject
                {
                    ["kind"] = "begin_cast", ["spell"] = spell, ["target"] = PracticePost, ["strength"] = strength,
                });
                lastActionTick = tick;
            }
            else if (releaseTick > 0 && tick >= releaseTick) Fail($"五行术 {spell} 未在指定世界步释放");
        }

        void ObserveFrontBattle(long tick)
        {
            if (tick - phaseTick > 144)
            {
                Fail("黄龙山追击未能触发当轮战场结算");
                return;
            }
            var target = current["entities"].FirstOrDefault(row => row.Value<string>("id") == Vanguard);
            if (target == null)
            {
                Fail("黄龙山慕兰先锋未加载");
                return;
            }
            if (target.Value<float>("health") <= 0f)
            {
                Change(Part.VerifyFront, "正式术法击退慕兰先锋");
                world.Enqueue(new JObject { ["op"] = "m2_state", ["domain"] = "society" });
            }
            else if (tick >= lastActionTick + 4)
            {
                world.Cultivate("magic", new JObject
                {
                    ["kind"] = "begin_cast", ["spell"] = "metal", ["target"] = Vanguard, ["strength"] = 1,
                });
                lastActionTick = tick;
            }
        }

        void StayAndMeditate() => world.QueueMeditationBatch(240, true);

        bool TooLateToFinish(long tick)
        {
            long opens = xutianWindow.Value<long>("opens"), closes = xutianWindow.Value<long>("closes");
            long period = xutianWindow.Value<long>("period");
            if (tick < opens) return false;
            long phase = (tick - opens) % period;
            long duration = closes - opens;
            return phase < duration && duration - phase < 24 * 120;
        }

        public JArray Inputs()
        {
            if (current == null || finished) return new JArray();
            var action = part switch
            {
                Part.Road => Walk(SpiritEye),
                Part.CaveApproach => Flight(AtCurrentGround(LuoyunCave), true),
                Part.FrontApproach => Flight(AtCurrentGround(YellowDragonFront), true),
                Part.Rise => Flight(new Vector3(flightOrigin.x, flightOrigin.y + 120, flightOrigin.z), false),
                Part.Distance => Flight(flightOrigin + Flat(HolyMountainEye - flightOrigin).normalized * 5050 + Vector3.up * 120, false),
                Part.RefuelApproach => Flight(AtCurrentGround(HolyMountainEye), true),
                Part.SwordApproach => ApproachItem(SwordSet, AtCurrentGround(KuixingSwordCase), true),
                Part.PortApproach => Flight(Portal(Port), true),
                Part.PermitPickup => ApproachItem(Permit, Portal(Port), false),
                Part.XutianApproach => LeaveTransportHall(),
                Part.GateApproach => Flight(GatePosition(), true),
                Part.CoreApproach => Flight(CorePosition, true),
                _ => null,
            };
            return action == null ? new JArray() : new JArray(action);
        }

        JObject LeaveTransportHall()
        {
            // 外海阵台四周有墙，先从阵台上方的净空升起，再朝秘境飞行。
            var start = Portal(SeaPort);
            if (PlanarDistance(position, start) < 12f && position.y < start.y + 30f)
                return Flight(start + Vector3.up * 36f, false);
            return Flight(AtCurrentGround(XutianEntrance), true);
        }

        JObject Walk(Vector3 target)
        {
            var delta = Vector3.ProjectOnPlane(target - position, Vector3.up);
            if (delta.magnitude < .2f) return null;
            long tick = current.Value<long>("tick");
            if (tick % 120 == 0)
            {
                if (delta.magnitude >= closest - 1.5f) lastActionTick = tick;
                closest = delta.magnitude;
            }
            bool detour = lastActionTick > 0 && tick - lastActionTick < 72;
            var direction = detour ? Quaternion.AngleAxis(tick / 120 % 2 == 0 ? 67 : -67, Vector3.up) * delta.normalized
                : delta.normalized;
            bool jump = detour && Grounded && tick % 48 < 3;
            return new JObject { ["kind"] = jump ? "jump" : delta.magnitude < 6 ? "move" : "run", ["target"] = "player",
                ["vector"] = S3Wire.ToWorld(direction) };
        }

        JObject Flight(Vector3 to, bool land)
        {
            var planar = PlanarDistance(position, to);
            if (land && planar <= .75f && Mathf.Abs(position.y - to.y) < 1.25f)
                return Grounded ? null : new JObject { ["kind"] = "land", ["target"] = "player" };
            if (land && planar < 3f && Grounded) return Walk(to);
            var guide = to;
            if (land && planar > 35f)
                guide.y = Mathf.Max(position.y, to.y + 80f, current["surface"].Value<float>("height") + 60f);
            return new JObject { ["kind"] = "waypoint", ["target"] = "player", ["position"] = S3Wire.ToWorld(guide),
                ["amount"] = land && planar < 15f ? 7f : 55f };
        }

        JObject ApproachItem(string identity, Vector3 fallback, bool fly)
        {
            var prop = current["entities"].FirstOrDefault(row => row.Value<string>("id") == identity);
            var target = prop == null ? fallback : S3Wire.ToUnity(prop["pos"]);
            if (prop != null && Grounded && Vector3.Distance(position, target) <= 1.9f)
                return new JObject { ["kind"] = "pickup", ["target"] = identity, ["source"] = "player" };
            return fly ? Flight(AtCurrentGround(target), true) : Walk(target);
        }

        void Interact(JObject reply)
        {
            var intended = part switch
            {
                Part.PortSend or Part.PortReturn or Part.PortAgain => "teleport",
                Part.SwordEquip => "equip_relic",
                Part.SwordForm => "form_sword_array",
                Part.SwordRelease => "detach_relic",
                Part.Gate => "pass_ruin_gate",
                Part.BreakCore => "break_formation",
                Part.Claim => "claim_ruin",
                _ => null,
            };
            if (intended == null || reply.Value<long>("tick") <= lastActionTick) return;
            S3Game.CampaignChoice.Read(reply, choices);
            foreach (var choice in choices)
                if (choice.Action.Value<string>("kind") == intended)
                {
                    world.Cultivate(choice.Domain, choice.Action);
                    lastActionTick = reply.Value<long>("tick");
                    return;
                }
        }

        void Read(JObject reply)
        {
            if (part == Part.TrackBeast && reply["scene"]?["creatures"] is JArray creatures)
            {
                var matching = creatures.Where(row => row.Value<string>("id") == PavilionBeast).ToArray();
                if (matching.Length > 1) Fail("发现重复的驮亭角兽编号");
                if (matching.Length != 1) return;
                var point = S3Wire.ToUnity(matching[0]["position"]);
                var region = new Vector2Int(Mathf.FloorToInt(point.x / 128), Mathf.FloorToInt(-point.z / 128));
                beastRegion ??= region;
                if (region != beastRegion.Value)
                {
                    beastDestination = region;
                    Change(Part.VerifyBeast, "在同一只角兽越过区块时追踪其身份");
                    world.Enqueue(new JObject { ["op"] = "m2_identity", ["identity"] = PavilionBeast,
                        ["at_tick"] = reply.Value<long>("tick") });
                }
            }
            else if (part == Part.VerifyBeast && reply.Value<string>("identity") == PavilionBeast)
            {
                var region = reply["state"]?["region"];
                if (region == null || region[0].Value<int>() != beastDestination.x ||
                    region[1].Value<int>() != beastDestination.y || reply["state"].Value<bool>("alive") != true)
                    Fail("角兽越界后的实际账本身份不符");
                else
                {
                    trackedBeast = true;
                    Change(Part.FrontBattle, "跨区后仍是同一只活体角兽");
                }
            }
            else if (part == Part.VerifyFront && reply["scene"]?["state"]?["battles"] is JObject battles)
            {
                xutianWindow = reply["scene"]["windows"]?["xutian"];
                var outcome = battles["huanglong-defense"];
                if (outcome?.Value<string>("event_id") != FrontVictory || outcome.Value<bool>("array_breached") ||
                    !outcome.Value<bool>("attacker_fallen") || outcome.Value<string>("controller") != "tiannan")
                    Fail("黄龙山阵眼、生死或控制权与实际战场结算不符");
                else
                {
                    defendedFront = true;
                    flightOrigin = position;
                    Change(Part.Rise, "黄龙山防线留存，记录原战场结算");
                }
            }
            else if (part == Part.VerifyNascentSoul && reply.Value<string>("op") == "m2_identity" &&
                reply.Value<string>("identity") == NascentSoul)
            {
                var region = reply["state"]?["region"];
                if (region == null || region[0].Value<int>() != breakthroughRegion.x ||
                    region[1].Value<int>() != breakthroughRegion.y)
                    Fail("结婴里程碑未记在落云宗洞府区块");
                else Change(Part.FillMana, "结婴里程碑已写入落云宗世界账本");
            }
            else if (part == Part.FindRelics && reply.Value<string>("op") == "m2_state" && reply["scene"]?["portals"] != null)
            {
                relics = reply["scene"];
                Change(Part.SwordApproach, "载入真实阵台与三处机关位置，前往魁星岛");
            }
            else if (part == Part.Inspect && reply.Value<string>("op") == "m2_identity" && reply.Value<string>("identity") == Tripod)
            {
                if (reply["state"]?.Value<string>("holder") != "m2:player") Fail("读档后的虚天鼎归属不一致");
                else Change(Part.Finished, "读档后唯一虚天鼎仍归玩家");
            }
        }

        void ReadSaveLoad(string op, bool ok)
        {
            if (part == Part.Save && op == "save")
            {
                if (!ok) Fail("实际存档失败");
                else
                {
                    Change(Part.Load, "保存真实世界");
                    sentLoad = true;
                    world.Enqueue(new JObject { ["op"] = "load", ["path"] = SavePath });
                }
            }
            else if (part == Part.Load && sentLoad && op == "load")
            {
                readSave = ok;
                if (!ok) Fail("实际读档失败");
            }
        }

        void RecordBatch(JObject request)
        {
            if (request.Value<int?>("ticks") is int ticks && ticks > 1) batchedTicks += ticks;
        }

        void Send(string domain, string kind, params (string key, string value)[] values)
        {
            var action = new JObject { ["kind"] = kind };
            foreach (var (key, value) in values) action[key] = value;
            world.Cultivate(domain, action);
            lastActionTick = current.Value<long>("tick");
        }

        static Vector3 Flat(Vector3 value) => Vector3.ProjectOnPlane(value, Vector3.up);
        static float PlanarDistance(Vector3 a, Vector3 b) => Flat(a - b).magnitude;
        Vector3 AtCurrentGround(Vector3 value) => new(value.x, current["surface"].Value<float>("height") + .875f, value.z);
        bool NearGround(Vector3 target, float range) => Grounded && Vector3.Distance(position, target) <= range;
        JObject Practice => (JObject)current["cultivation"];
        int Realm => Practice.Value<int>("realm");
        bool Grounded => current["player"].Value<string>("stance") == "ground";
        bool Settled => Grounded && S3Wire.ToUnity(current["player"]["vel"]).sqrMagnitude <= .14f * .14f;
        bool AtXutianEntrance => Grounded && PlanarDistance(position, XutianEntrance) <= .75f;
        bool Held(string identity) => current["entities"].Any(row => row.Value<string>("id") == identity &&
            row.Value<string>("attached_to") == "player");
        Vector3 Portal(string id) => S3Wire.ToUnity(relics["portals"][id]["position"]);
        Vector3 GatePosition() => S3Wire.ToUnity(relics["ruins"][Ruin]["gates"][gate]);
        Vector3 CorePosition => S3Wire.ToUnity(relics["formations"][Core]["position"]);
        string SavePath => Path.Combine(output, "修仙通关存档.json");

        static JObject Memory(JObject value) => new()
        {
            ["tick"] = value["tick"], ["position"] = value["player"]["pos"], ["practice"] = value["cultivation"],
            ["packed"] = new JArray(value["entities"].Where(row => row.Value<string>("container_id") == "player")
                .Select(row => row.Value<string>("id")).OrderBy(id => id, StringComparer.Ordinal)),
            ["held"] = new JArray(value["entities"].Where(row => row.Value<string>("attached_to") == "player")
                .Select(row => row.Value<string>("id")).OrderBy(id => id, StringComparer.Ordinal)),
        };

        void Fail(string detail) => error ??= detail;

        void Change(Part next, string message)
        {
            part = next;
            lastActionTick = -1;
            phaseTick = seenTick;
            closest = float.PositiveInfinity;
            Mark(message);
        }

        void Mark(string message)
        {
            crossed.Add(message);
            WriteEvent("里程碑", message);
            if (!capture) return;
            var now = Time.realtimeSinceStartupAsDouble;
            if (part == Part.VerifyNascentSoul)
            {
                foreach (int ms in new[] { 500, 2400, 3400, 4400, 5200, 6100, 7100 })
                    captures.Add((now + ms / 1000d, $"{seenTick}-结婴-{ms}ms"));
            }
            else if (part == Part.PortApproach && formedArray)
                captures.Add((now + 1.2, $"{seenTick}-收阵御剑"));
            else if (part is Part.Cultivate or Part.PracticeMagic or Part.SwordRelease
                     or Part.PortReturn or Part.Claim or Part.Save)
                captures.Add((now + .12, $"{seenTick}-{part}"));
        }

        void WriteEvent(string kind, string message)
        {
            events.WriteLine(new JObject { ["kind"] = kind, ["tick"] = seenTick, ["phase"] = part.ToString(),
                ["message"] = message, ["position"] = S3Wire.ToWorld(position), ["practice"] = Practice }.ToString(Formatting.None));
            events.Flush();
        }

        void OnLog(string text, string stack, LogType type)
        {
            if (type is not (LogType.Error or LogType.Exception or LogType.Assert)) return;
            errors++;
            Fail(text);
        }

        static bool Measure(Part value) => value is Part.Road or Part.CaveApproach or Part.FrontApproach or Part.FrontBattle
            or Part.Rise or Part.Distance or Part.RefuelApproach or Part.SwordApproach or Part.PortApproach
            or Part.XutianApproach or Part.GateApproach or Part.CoreApproach;

        public void Frame(S3WorldLoop value)
        {
            if (finished) return;
            var elapsed = Time.realtimeSinceStartupAsDouble - begun;
            if (value.Error != null) Fail(value.Error);
            // 只在显式开启的剧情验收中截帧，普通试玩不生成文件。
            if (capture && captures.Count > 0)
            {
                int index = captures.FindIndex(row => row.time <= Time.realtimeSinceStartupAsDouble);
                if (index >= 0)
                {
                    ScreenCapture.CaptureScreenshot(Path.Combine(output, captures[index].name + ".png"));
                    captures.RemoveAt(index);
                }
            }
            if (elapsed > 7200 || seenTick - phaseTick > 50_000) Fail("实机路线超过时间上限");
            if (value.Ready && Measure(part))
            {
                double milliseconds = Time.unscaledDeltaTime * 1000;
                var focused = Application.isFocused;
                if (!focused) focusLossFrames++;
                if (Screen.width != 1920 || Screen.height != 1080) invalidResolutions++;
                if (!frameTimes.TryGetValue(part, out var samples)) frameTimes.Add(part, samples = new List<double>());
                samples.Add(milliseconds);
                frames.WriteLine(FormattableString.Invariant(
                    $"{elapsed:F6},{part},{seenTick},{milliseconds:F4},{(focused ? 1 : 0)},{Screen.width},{Screen.height}"));
            }
            if (part == Part.Finished || error != null) Finish(elapsed);
        }

        void Finish(double elapsed)
        {
            finished = true;
            frames.Flush();
            events.Flush();
            var timings = new JObject();
            foreach (var pair in frameTimes)
            {
                var samples = pair.Value;
                samples.Sort();
                timings[pair.Key.ToString()] = new JObject
                {
                    ["frames"] = samples.Count, ["fps"] = 1000 / samples.Average(),
                    ["p99_ms"] = samples[Mathf.Max(0, Mathf.CeilToInt(.99f * samples.Count) - 1)],
                };
            }
            bool functions = part == Part.Finished && error == null && errors == 0 && invalidCollisions == 0
                && furthest >= 5000 && gate == 3 && spells == PracticeSpells.Length && trackedBeast && defendedFront && formedArray;
            bool performance = Screen.width == 1920 && Screen.height == 1080 && focusLossFrames == 0 && invalidResolutions == 0 &&
                timings.Count == 12 && timings.Properties().All(row => row.Value.Value<double>("fps") >= 60);
            var pass = functions && performance;
            var summary = new JObject
            {
                ["passed"] = pass, ["functional_passed"] = functions, ["performance_passed"] = performance,
                ["reference_only"] = referenceOnly, ["environment"] = Application.isEditor ? "editor" : "player",
                ["width"] = Screen.width, ["height"] = Screen.height, ["seconds"] = elapsed, ["tick"] = seenTick,
                ["world_modules"] = current?["modules"], ["phase"] = part.ToString(), ["error"] = error,
                ["errors"] = errors, ["invalid_model_collisions"] = invalidCollisions, ["focus_loss_frames"] = focusLossFrames,
                ["frames_at_wrong_resolution"] = invalidResolutions, ["elemental_spells"] = spells,
                ["farthest_flight_m"] = furthest, ["batched_idle_world_ticks"] = batchedTicks, ["phases"] = timings,
                ["milestones"] = new JArray(crossed),
            };
            File.WriteAllText(Path.Combine(output, "summary.json"), summary.ToString(Formatting.Indented));
            Debug.Log(pass ? "S5_CAMPAIGN_QA_PASS" : "S5_CAMPAIGN_QA_FAIL");
#if UNITY_EDITOR
            UnityEditor.EditorApplication.isPlaying = false;
#else
            Application.Quit(pass ? 0 : 1);
#endif
        }

        public void Dispose()
        {
            Application.logMessageReceived -= OnLog;
            frames.Dispose();
            events.Dispose();
        }
    }
}

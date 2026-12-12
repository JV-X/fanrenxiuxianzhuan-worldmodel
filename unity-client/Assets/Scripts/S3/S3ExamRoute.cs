using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    // 冻结场景中的玩家输入。每项判据读取服务返回的状态，移动仍由世界模型推演。
    public sealed class S3ExamRoute
    {
        readonly List<Leg> legs = new();
        readonly JObject checks = new();
        JObject state;
        int index, ticks;
        bool started;
        Vector3 origin;
        float originGround, flightAltitude;
        readonly HashSet<string> events = new();
        float maximumSpeed, minimumClearance, carriedSpeed;
        bool sawAir, sawCrouch, sawIce, sawShallow, sawSwim, sawCarried;
        bool sawRain, ordinaryLightning, sawStorm, sawLightning, sawWet, sawFlame, sawSteam;
        bool sawWindChange, sawDry, sawHeat, sawChar, sawRipple;
        int hotSmokeTicks;
        float firstWind, previousIceSpeed, iceDrift;
        Vector3 initialFireWind;
        const string Crate = "0:0:crate:trial:16:14";
        const string Rock = "0:0:trial_rock:trial:14:15";
        public const string Pine = "0:0:pine:trial:18:13";
        public const string BreakPine = "0:0:pine:trial:15:13";
        const string NeighborPine = "0:0:pine:trial:14:13";
        const string RockFuel = "0:0:rock_fuel:trial:14:15";
        readonly int destruction;
        readonly Func<string, JObject> viewProbe;
        readonly Action saveAndLoad;
        readonly Dictionary<string, Vector3> memory = new();
        readonly Dictionary<string, Vector3> initialFragments = new();
        bool remember;

        public S3ExamRoute(int destruction = 0, Func<string, JObject> viewProbe = null, Action saveAndLoad = null)
        {
            this.destruction = destruction;
            this.viewProbe = viewProbe;
            this.saveAndLoad = saveAndLoad;
        }

        sealed class Leg
        {
            public string Name;
            public int Group, Limit;
            public Func<JArray> Input;
            public Func<bool> Done;
            public Action Finished;
        }

        public JObject Checks => checks;
        public bool Complete => started && index >= legs.Count;
        public string Label => Complete ? "完成" : started ? legs[index].Name : "载入";
        public int Group => Complete ? 6 : started ? legs[index].Group : 0;
        public event Action<int, string> Milestone;

        static JArray Actions(params JObject[] items) => new(items);
        static JObject Move(string kind, Vector3 direction, float speed = 0) => new()
        {
            ["kind"] = kind, ["target"] = "player", ["vector"] = S3Wire.ToWorld(direction),
            ["amount"] = speed,
        };
        static JObject At(string kind, Vector3 point, float amount = 0) => new()
        {
            ["kind"] = kind, ["position"] = S3Wire.ToWorld(point), ["amount"] = amount,
        };
        static JObject Target(string kind, string id, Vector3 direction = default, float amount = 0) => new()
        {
            ["kind"] = kind, ["target"] = id, ["source"] = "player",
            ["vector"] = S3Wire.ToWorld(direction), ["amount"] = amount,
        };
        static JObject Weather(float rain, float storm) => new()
        {
            ["kind"] = "weather", ["vector"] = new JArray(rain, storm, 0),
        };

        static JObject Wind(Vector3 dir, int duration = 72) => new()
        {
            ["kind"] = "wind", ["source"] = "exam", ["vector"] = S3Wire.ToWorld(dir),
            ["duration"] = duration,
        };

        JToken Entity(string id) => state["entities"].FirstOrDefault(e => e.Value<string>("id") == id);
        JToken Player => state["player"];
        JToken Surface => state["surface"];
        Vector3 Pos => S3Wire.ToUnity(Player["pos"]);
        Vector3 Vel => S3Wire.ToUnity(Player["vel"]);
        Vector3 EntityPos(string id) => S3Wire.ToUnity(Entity(id)["pos"]);
        string Stance => Player.Value<string>("stance");
        float Ground => Surface.Value<float>("height");
        float Speed => Vector3.ProjectOnPlane(Vel, Vector3.up).magnitude;
        bool Attached(string id) => Entity(id)?.Value<string>("attached_to") == "player";
        bool Burning(string id) => Entity(id)?.Value<bool>("burning") == true;
        float EntityValue(string id, string key) => Entity(id)?.Value<float>(key) ?? 0;
        static Vector3 Flat(Vector3 v) => new(v.x, 0, v.z);
        float Distance(Vector3 destination) => Flat(destination - Pos).magnitude;

        void Add(int group, string name, int limit, Func<JArray> input, Func<bool> done = null, Action finished = null)
            => legs.Add(new Leg { Group = group, Name = name, Limit = limit, Input = input, Done = done, Finished = finished });

        void Timed(int group, string name, int duration, Func<JArray> input, Action finished = null) =>
            Add(group, name, duration, input, finished: finished);

        void WalkTo(int group, string name, Func<Vector3> destination, string mode = "move", int limit = 480,
            bool jumpBank = false)
            => Add(group, name, limit, () =>
            {
                var control = jumpBank && ticks % 30 == 20 && Stance == "ground" ? "jump" : mode;
                return Actions(Move(control, Flat(destination() - Pos).normalized));
            }, () => Distance(destination()) < .8f);

        void FlyTo(int group, string name, Func<Vector3> destination, float speed, int limit)
            => Add(group, name, limit, () =>
            {
                // 与高速回放使用相同的世界运动指令。
                var action = Move("waypoint", Vector3.zero, speed);
                action["position"] = S3Wire.ToWorld(destination());
                return Actions(action);
            }, () => Vector3.Distance(Pos, destination()) < .30f);

        JArray Fire(string id, float amount = 4200)
        {
            var target = EntityPos(id);
            var start = Pos + Vector3.up * .35f;
            if (Vector3.Distance(start, target) > 45) return new JArray();
            return Actions(new JObject
            {
                ["kind"] = "fire", ["source"] = "player", ["position"] = S3Wire.ToWorld(start),
                ["vector"] = S3Wire.ToWorld((target - start) * 1.05f), ["amount"] = amount,
            });
        }

        JArray WarmPine() => Fire(Pine, Mathf.Clamp(55 + (260 - EntityValue(Pine, "temp")) * .8f, 0, 110));

        JArray IgnitePine() => Burning(Pine) ? Actions() : Fire(Pine, 420);

        JArray ExtinguishPines(float amount)
        {
            var actions = Actions(At("water", EntityPos(Pine), amount));
            foreach (var entity in state["entities"])
                if (entity.Value<string>("kind") == "pine" && entity.Value<string>("id") != Pine && entity.Value<bool>("burning"))
                {
                    var position = S3Wire.ToUnity(entity["pos"]);
                    if (Vector3.Distance(position, Pos) < 45) actions.Add(At("water", position, amount));
                }
            return actions;
        }

        void Check(string key, bool pass) => checks[key] = pass;

        bool Visual(string id, int visualState, bool solid, bool visible)
        {
            var proof = viewProbe?.Invoke(id);
            return proof != null && proof.Value<int>("state") == visualState &&
                proof.Value<bool>("collider") == solid && proof.Value<bool>("visible") == visible;
        }

        bool Fragments(string id, bool hot)
        {
            var children = state["entities"].Where(e => e.Value<string>("id").StartsWith(id + ":debris:") &&
                e.Value<string>("kind").EndsWith("_fragment")).ToArray();
            return children.Length == 3 && children.All(e =>
            {
                var child = e.Value<string>("id");
                var burning = id == Rock ? Burning(child + ":fuel") : Burning(child);
                return burning == hot && e.Value<bool>("solid") && Visual(child, hot ? 1 : 0, true, true);
            });
        }

        void BuildDestruction()
        {
            bool hot = destruction == 1;
            origin = Pos;
            var pineNear = EntityPos(BreakPine) + Vector3.up * 5 + Vector3.back * 4;
            var rockNear = EntityPos(RockFuel) + Vector3.up * 5 + Vector3.back * 4;
            Check("initial_pine_and_rock", Visual(BreakPine, 0, true, true) && Visual(Rock, 0, true, true));
            FlyTo(1, "接近松树", () => pineNear, 12, 180);
            if (hot)
            {
                Timed(1, "点燃整株松树", 18, () => ticks == 0 ? Fire(BreakPine) : Actions(),
                    () => Check("pine_burning_view", Burning(BreakPine) && Visual(BreakPine, 1, true, true)));
            }
            Timed(2, "重击松树并分离碎木", 1, () => Actions(Target("impact", BreakPine, amount: 80000)), () =>
            {
                Check("pine_collision_removed", Visual(BreakPine, hot ? 3 : 2, false, false));
                Check("pine_fragment_view", Fragments(BreakPine, hot));
                if (hot) Check("neighbor_not_yet_ignited", !Burning(NeighborPine));
                foreach (var e in state["entities"].Where(e => e.Value<string>("kind") == "pine_fragment"))
                    initialFragments[e.Value<string>("id")] = S3Wire.ToUnity(e["pos"]);
            });
            Timed(2, "观察碎木下落与邻树", 60, () => Actions(), () =>
            {
                Check("pine_fragments_moved", initialFragments.Count == 3 && initialFragments.All(e =>
                    Entity(e.Key) != null && Vector3.Distance(e.Value, EntityPos(e.Key)) > .05f));
                if (hot) Check("neighbor_ignited", Burning(NeighborPine));
            });
            FlyTo(3, "接近巨石", () => rockNear, 12, 180);
            if (hot)
                Timed(3, "点燃巨石表面引火物", 18, () => ticks == 0 ? Fire(RockFuel) : Actions(),
                    () => Check("rock_burning_view", Burning(RockFuel) && Visual(Rock, 1, true, true)));
            Timed(4, "重击巨石并分离碎石", 1, () => Actions(Target("impact", Rock, amount: 80000)), () =>
            {
                Check("rock_collision_removed", Visual(Rock, hot ? 3 : 2, false, false));
                Check("rock_fragment_view", Fragments(Rock, hot));
            });
            Timed(4, "观察碎石滚落", 60, () => Actions());
            if (hot)
                Timed(4, "泼水熄灭剩余火焰", 120, () => ticks % 24 == 0 ? new JArray(state["entities"]
                    .Where(e => e.Value<bool>("burning") && Vector3.Distance(S3Wire.ToUnity(e["pos"]), Pos) < 45)
                    .Select(e => At("water", S3Wire.ToUnity(e["pos"]), 24))) : Actions());
            Timed(4, "碎块静置", 240, () => Actions(), () => remember = true);
            FlyTo(5, "升空远离试验区", () => origin + Vector3.up * 95, 35, 240);
            FlyTo(5, "飞行超过两公里", () => origin + new Vector3(2150, 95, 0), 55, 1500);
            Timed(5, "远处保存并重新载入", 24, () => Actions(), () =>
            {
                Check("origin_unloaded", Entity(BreakPine) == null && viewProbe(BreakPine) == null);
                saveAndLoad?.Invoke();
            });
            FlyTo(6, "飞回试验区上空", () => origin + Vector3.up * 95, 55, 1500);
            FlyTo(6, "下降观察碎块和焦痕", () => pineNear, 25, 240);
            Timed(6, "复查回访账本", 24, () => Actions(), () =>
            {
                Check("persisted_fragment_positions", memory.Count >= 8 && memory.All(e =>
                    Entity(e.Key) != null && Vector3.Distance(e.Value, EntityPos(e.Key)) < .05f));
                Check("persisted_collisions", EntityValue(BreakPine, "integrity") == 0 && EntityValue(Rock, "integrity") == 0 &&
                    Visual(BreakPine, hot ? 3 : 2, false, false) && Visual(Rock, hot ? 3 : 2, false, false));
            });
        }

        void Build()
        {
            origin = Pos;
            originGround = Ground;
            flightAltitude = origin.y + 85;
            Vector3 Pond = new(88, origin.y, -64);
            Check("frozen_seed", state.Value<long>("seed") == 4611686020453509204L);
            sawDry = EntityValue(Pine, "wetness") < .1f;
            Timed(1, "平地步行", 24, () => Actions(Move("move", Vector3.back)), () => Check("walk_speed", Speed > 2 && Speed < 5));
            Timed(1, "平地奔跑", 24, () => Actions(Move("run", Vector3.back)), () => Check("run_speed", Speed > 5));
            Timed(1, "跳跃落地", 54, () => ticks == 0 ? Actions(Move("jump", Vector3.zero)) : Actions(),
                () => Check("jump_and_land", sawAir && Stance == "ground"));
            Timed(1, "蹲行", 24, () => Actions(Move("crouch", Vector3.forward)),
                () => Check("crouch_stance", sawCrouch));
            WalkTo(1, "走到冰面入口", () => new Vector3(67, origin.y, -64));
            Add(1, "薄冰和涉水", 220, () => Actions(Move("move", Vector3.right)),
                () => sawIce && (Surface.Value<float>("water_depth") > .12f),
                () => previousIceSpeed = Speed);
            Timed(1, "松开方向测试滑行", 12, () => Actions(), () =>
                Check("ice_brake_drift", sawIce && iceDrift > .1f && previousIceSpeed > .1f));
            Add(1, "进入深水", 260, () => Actions(Move("move", Flat(Pond - Pos).normalized)),
                () => sawSwim, () =>
                {
                    Check("shallow_water", sawShallow);
                    Check("deep_water_swimming", sawSwim);
                });

            WalkTo(2, "跳出岸坡接近木箱", () => EntityPos(Crate) + Vector3.back * 2, limit: 320, jumpBank: true);
            Add(2, "落稳后拾箱", 36, () => Actions(), () => Stance == "ground");
            Timed(2, "拾取木箱", 12, () => ticks == 0 ? Actions(Target("pickup", Crate)) : Actions(),
                () => Check("crate_pickup_25kg", sawCarried && Attached(Crate) && EntityValue(Crate, "mass") == 25));
            Timed(2, "负重走到投掷点", 45, () => Actions(Move("move", Vector3.right)), () =>
            {
                carriedSpeed = Speed;
                Check("carried_speed", Attached(Crate) && carriedSpeed > .1f && carriedSpeed < 4);
            });
            // 两版受风不同。瞄准同一块薄冰，按各自的落点调整实际玩家投掷输入。
            bool m2Physics = state["modules"]?.Value<string>("B") == "m2-b";
            var throwDirection = m2Physics ? new Vector3(.86f, 1.72f, .61f) : new Vector3(1, 1.7f, .55f);
            var throwSpeed = m2Physics ? 10.3f : 10f;
            Timed(2, "向薄冰抛投", 56, () => ticks == 0
                ? Actions(Target("throw", Crate, throwDirection.normalized, throwSpeed)) : Actions(),
                () => Check("crate_throw", !Attached(Crate) && events.Contains("crate_airborne")));
            Check("ice_break", false);
            WalkTo(2, "接近八百公斤巨石", () => EntityPos(Rock) + Vector3.forward * 1.7f);
            Timed(2, "巨石拒绝拾取", 12, () => ticks == 0 ? Actions(Target("pickup", Rock)) : Actions(),
                () => Check("rock_pickup_refused", EntityValue(Rock, "mass") == 800 && !Attached(Rock) && Distance(EntityPos(Rock)) < 3));

            // 十区块连续飞行，折返后下降并落地。
            FlyTo(3, "御剑升空", () => new Vector3(Pos.x, flightAltitude, Pos.z), 35, 180);
            Timed(3, "御剑悬停", 24, () => Actions(Move("fly", Vector3.zero, 1)),
                () => Check("hover", Stance == "flying" && Speed < 4));
            FlyTo(3, "高速十区块穿行", () => origin + new Vector3(1320, 85, 0), 55, 1100);
            Timed(3, "强风起", 12, () => ticks == 0 ? Actions(Wind(Vector3.right * 36, 120), Move("fly", Vector3.zero)) : Actions(Move("fly", Vector3.zero)));
            FlyTo(3, "迎风掉头返航", () => origin + Vector3.up * 85, 55, 1600);
            FlyTo(3, "急降至近地", () => new Vector3(origin.x, originGround + 4, origin.z), 26, 200);
            Timed(3, "落地", 60, () => ticks == 0 ? Actions(Move("land", Vector3.zero)) : Actions(),
                () =>
                {
                    Check("flight_55mps", maximumSpeed >= 54.95f);
                    Check("flight_collision_clearance", minimumClearance >= -.025f);
                    Check("flight_landing", Stance == "ground");
                });

            Timed(4, "普通雨", 120, () => ticks == 0 ? Actions(Weather(1, 0)) : Actions(), () =>
                Check("ordinary_rain_no_lightning", sawRain && !ordinaryLightning));
            Timed(4, "雷暴与主动引雷", 120, () => ticks == 0 ? Actions(Weather(1, 1))
                : ticks == 90 ? Actions(At("lightning", Pos + Vector3.right * 9)) : Actions(),
                () => Check("storm_and_lightning", sawStorm && sawLightning));
            Timed(4, "停雨并转风", 48, () => ticks == 0 ? Actions(Weather(0, 0), Wind(Vector3.left * 36, 36)) : Actions());
            Timed(4, "强风退去", 48, () => ticks == 0 ? Actions(Wind(Vector3.zero)) : Actions());
            WalkTo(4, "靠近松木", () => EntityPos(Pine) + Vector3.forward * 4, jumpBank: true);
            Add(4, "松木积热冒白烟", 180, WarmPine,
                () => hotSmokeTicks >= 24);
            Timed(4, "定向火流", 48, IgnitePine,
                () => Check("fire_flow_ignites", sawFlame));
            Timed(4, "给火焰泼水", 48, () => ticks == 0 ? ExtinguishPines(18) : Actions(),
                () => Check("water_steam_and_extinguish", sawSteam && !Burning(Pine)));

            WalkTo(5, "沿松林外侧绕行", () => new Vector3(60, Pos.y, -48), limit: 240, jumpBank: true);
            WalkTo(5, "墙后避风", () => new Vector3(48, Pos.y, -68), limit: 420, jumpBank: true);
            Timed(5, "墙后风场", 48, () => ticks == 0 ? Actions(Wind(Vector3.right * 36, 60)) : Actions(),
                () =>
                {
                    firstWind = S3Wire.ToUnity(state["render"]["player"]["wind"]).magnitude;
                    Check("actually_in_shelter", state["ambient"].Value<float>("roof") > .5f);
                });
            Timed(5, "墙后停风", 48, () => ticks == 0 ? Actions(Wind(Vector3.zero)) : Actions());
            WalkTo(5, "绕过掩体墙角", () => new Vector3(48, Pos.y, -76), limit: 240, jumpBank: true);
            WalkTo(5, "走到迎风面", () => new Vector3(66, Pos.y, -76), limit: 320, jumpBank: true);
            Timed(5, "迎风衣摆", 48, () => ticks == 0 ? Actions(Wind(Vector3.right * 36)) : Actions(), () =>
                Check("sheltered_vs_exposed_wind", S3Wire.ToUnity(state["render"]["player"]["wind"]).magnitude > firstWind));
            Timed(5, "回到可控风场", 48, () => ticks == 0 ? Actions(Wind(Vector3.zero)) : Actions());
            FlyTo(5, "掠水前安全升空", () => new Vector3(Pos.x, originGround + 12, Pos.z), 12, 180);
            FlyTo(5, "低空掠水入口", () => new Vector3(73, originGround + 2, -57), 18, 240);
            FlyTo(5, "低空掠水", () => new Vector3(97, originGround + 2, -57), 18, 110);
            FlyTo(5, "离开水潭", () => origin + Vector3.up * 3, 18, 240);
            Timed(5, "落地近观松木", 45, () => ticks == 0 ? Actions(Move("land", Vector3.zero)) : Actions());
            WalkTo(5, "回到松木近景", () => EntityPos(Pine) + Vector3.forward * 4, jumpBank: true);
            Timed(5, "再次受热观察烟与明火", 72, () =>
            {
                var actions = IgnitePine();
                if (ticks == 0 || ticks == 48) actions.Add(Wind(Vector3.right * 36, 96));
                return actions;
            }, () => initialFireWind = S3Wire.ToUnity(state["render"][Pine]["wind"]));
            Timed(5, "反向强风观察烟柱", 48, () =>
            {
                var actions = IgnitePine();
                if (ticks == 0) actions.Add(Wind(Vector3.left * 36, 60));
                return actions;
            }, () => Check("smoke_wind_reversed", sawWindChange));
            Timed(5, "熄火近观残留焦痕", 72, () => ticks == 0 ? ExtinguishPines(24) : Actions(),
                () =>
                {
                    Check("wood_dry_wet_hot_burnt_extinguished", sawDry && sawWet && sawHeat && sawFlame && sawChar && !Burning(Pine));
                    Check("water_ripple_condition", sawRipple);
                });
            Timed(6, "无操作静置十秒", 240, () => Actions(), () =>
                Check("world_transients_expired", !state["transients"].HasValues));
        }

        public JArray Inputs() => !started || Complete ? new JArray() : legs[index].Input();

        public void Observe(JObject snapshot)
        {
            if (destruction != 0 && started && state.Value<long>("tick") == snapshot.Value<long>("tick")) return;
            state = snapshot;
            if (!started)
            {
                if (destruction != 0) BuildDestruction(); else Build();
                started = true;
                minimumClearance = float.PositiveInfinity;
                Milestone?.Invoke(Group, Label);
                return;
            }
            if (Complete) return;
            if (destruction != 0)
            {
                if (remember)
                    foreach (var e in state["entities"].Where(e => e.Value<string>("id") == BreakPine ||
                        e.Value<string>("id") == Rock || e.Value<string>("kind") is "pine_fragment" or "trial_rock_fragment"))
                        memory[e.Value<string>("id")] = S3Wire.ToUnity(e["pos"]);
                if (Label == "飞行超过两公里" && Entity(BreakPine) == null) remember = false;
                Advance();
                return;
            }
            var leg = legs[index];
            foreach (var ev in state["events"])
            {
                var kind = ev.Value<string>("kind");
                events.Add(kind);
                sawLightning |= kind == "lightning";
                sawSteam |= kind == "steam";
                if (leg.Name == "普通雨" && kind == "lightning") ordinaryLightning = true;
                if (kind == "ice_break" && leg.Group == 2 && ev.Value<string>("source") == Crate)
                    Check("ice_break", true);
            }
            var crate = Entity(Crate);
            if (crate != null && !Attached(Crate) && crate.Value<string>("stance") == "airborne") events.Add("crate_airborne");
            if (crate != null && !Attached(Crate) && crate["vel"][1].Value<float>() > .2f) events.Add("crate_airborne");
            if (leg.Group == 1)
            {
                sawAir |= Stance == "airborne";
                sawCrouch |= Stance == "crouching";
                sawIce |= Surface.Value<float>("ice") > .012f;
                sawShallow |= Surface.Value<float>("water_depth") is > .1f and < 1 && Stance != "swimming";
                sawSwim |= Stance == "swimming";
                if (leg.Name == "松开方向测试滑行") iceDrift += Speed / 24;
            }
            if (leg.Group == 2) sawCarried |= Attached(Crate);
            if (leg.Group == 3)
            {
                maximumSpeed = Mathf.Max(maximumSpeed, Vel.magnitude);
                minimumClearance = Mathf.Min(minimumClearance, Pos.y - Player["half"][1].Value<float>() - Ground);
            }
            sawRain |= state["ambient"].Value<float>("rain") > .6f;
            sawStorm |= state["ambient"].Value<float>("storm") > .5f;
            var pineRender = state["render"][Pine];
            sawWet |= sawDry && EntityValue(Pine, "wetness") > .1f;
            if (sawWet && !sawFlame && (pineRender?.Value<float>("white_smoke") ?? 0) > .02f)
            {
                sawHeat = true;
                hotSmokeTicks++;
            }
            sawFlame |= Burning(Pine);
            sawChar |= sawFlame && EntityValue(Pine, "char_level") > .003f;
            if (leg.Name == "反向强风观察烟柱" && (pineRender?.Value<float>("black_smoke") ?? 0) > .02f)
                sawWindChange |= Vector3.Dot(initialFireWind, S3Wire.ToUnity(pineRender["wind"])) < 0;
            sawRipple |= Stance == "flying" && state["render"]["player"].Value<float>("wake") > .01f;

            Advance();
        }

        void Advance()
        {
            var leg = legs[index];
            ticks++;
            if (leg.Done != null && !leg.Done() && ticks < leg.Limit) return;
            if (leg.Done == null && ticks < leg.Limit) return;
            checks[$"route_{index + 1:00}"] = leg.Done == null || leg.Done();
            leg.Finished?.Invoke();
            Milestone?.Invoke(leg.Group, leg.Name);
            index++;
            ticks = 0;
        }
    }
}

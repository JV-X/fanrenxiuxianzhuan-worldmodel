using System;
using System.Linq;

using System.IO;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public static class S3BridgeCheck
    {
        public static void Run()
        {
            const long seed = 4611686020453509204L;
            var root = Path.GetFullPath(Path.Combine(Application.dataPath, "../.."));
            using var bridge = S3WorldProcess.Open(root);
            var start = Read(bridge, new JObject { ["op"] = "start", ["seed"] = seed, ["active_radius"] = 0 });
            Require(start["snapshot"].Value<long>("seed") == seed, "冻结种子在 Unity 中丢失精度");
            Require(start["snapshot"]["modules"].Value<string>("A") == "weather", "环境模块未加载正式权重");
            Require(start["snapshot"]["modules"].Value<string>("G") == "terrain", "区块模块未加载正式权重");
            var chunk = Read(bridge, new JObject { ["op"] = "chunk_data", ["coord"] = new JArray(0, 0) });
            Require(chunk["chunk"]["height"].Count() == 33, "地形高程网格尺寸错误");

            var clock = new S3SnapshotClock();
            clock.Accept(start["snapshot"], 0, reset: true);
            var action = new JObject
            {
                ["kind"] = "waypoint", ["target"] = "player", ["vector"] = S3Wire.ToWorld(Vector3.forward),
                ["amount"] = 55,
            };
            var next = Read(bridge, new JObject { ["op"] = "step", ["actions"] = new JArray(action) });
            clock.Accept(next["snapshot"], 1, reset: false);
            Require(clock.Tick == 1, "世界推进步号错误");
            var expected = S3Wire.ToUnity(next["snapshot"]["player"]["pos"]);
            var rendered = clock.SamplePosition(1 + .5 / 24);
            Require(rendered.z > clock.SamplePosition(1).z && rendered.z < expected.z, "快照插值或坐标转换错误");
            Require((clock.SamplePosition(2) - expected).sqrMagnitude < .000001f, "插值未到达最新位置");

            var switched = Read(bridge, new JObject
            {
                ["op"] = "switch_module", ["stage"] = "A", ["backend"] = "reference",
            });
            Require(switched["snapshot"]["modules"].Value<string>("A") == "reference", "在线切换失败");

            var save = Path.Combine(Path.GetTempPath(), "S3 存档 " + Guid.NewGuid() + ".json");
            try
            {
                Read(bridge, new JObject { ["op"] = "save", ["path"] = save });
                Read(bridge, new JObject { ["op"] = "step" });
                var loaded = Read(bridge, new JObject { ["op"] = "load", ["path"] = save });
                Require(loaded["snapshot"].Value<long>("tick") == 1, "读档未恢复世界步号");
                Require(JToken.DeepEquals(loaded["snapshot"]["player"], switched["snapshot"]["player"]), "读档未恢复玩家");
            }
            finally { File.Delete(save); }

            var refused = bridge.Send(new JObject { ["op"] = "chunk_data", ["coord"] = new JArray(90, 90) })
                .GetAwaiter().GetResult();
            Require(!refused.Value<bool>("ok"), "错误查询应返回结构化错误");
            Read(bridge, new JObject { ["op"] = "snapshot" });
            Debug.Log("S3_BRIDGE_PASS");
        }

        static JObject Read(S3WorldProcess bridge, JObject request)
        {
            var result = bridge.Send(request).GetAwaiter().GetResult();
            Require(result.Value<bool>("ok"), result.Value<string>("error"));
            return result;
        }

        internal static void Require(bool condition, string message)
        {
            if (!condition) throw new InvalidOperationException(message);
        }
    }
}

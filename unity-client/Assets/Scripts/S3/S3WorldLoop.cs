using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    // 所有 Unity 对象都在主线程操作。进程请求只有一条在途。
    public sealed class S3WorldLoop : IDisposable
    {
        const double TickSeconds = 1.0 / 24;
        readonly S3WorldProcess process;
        readonly S3ChunkStream chunks;
        readonly Queue<JObject> controls = new();
        readonly Queue<JObject> cultivationActions = new();
        readonly bool cultivation;
        readonly bool observeNature;
        Task<JObject> pending;
        bool? meditating, sentMeditation;
        int batchSize = 1;
        double nextTick;
        long nextSurfaceTick;
        long nextNatureTick;
        long nextCampaignTick;
        int stepsSinceChunk;

        public readonly S3SnapshotClock Clock = new();
        public event Action<JObject> SnapshotReceived;
        public event Action<JObject> StepSent;
        public event Action<string, bool> ControlReceived;
        public event Action<JArray> CultivationResults;
        public event Action<JObject> QueryReceived;
        public event Action<JObject> CampaignReceived;
        public event Action WorldReplaced;
        public string Error { get; private set; }
        public string Notice { get; private set; }
        public bool Ready => Clock.Latest != null && chunks.HasCenter && Error == null;
        public int LoadedChunks => chunks.Count;

        public static string RuntimeRoot =>
            Application.isEditor ? Path.GetFullPath(Path.Combine(Application.dataPath, "../.."))
                : Path.Combine(Application.streamingAssetsPath, "S3Runtime");

        public S3WorldLoop(S3ChunkStream chunks, long seed, bool reference) : this(chunks, seed, reference, default) { }

        internal S3WorldLoop(S3ChunkStream chunks, long seed, bool reference, S5WorldLaunch m2)
        {
            this.chunks = chunks;
            cultivation = m2.Enabled && !m2.M1Layout;
            observeNature = cultivation && m2.ArtEnabled;
            process = m2.Enabled ? S3WorldProcess.OpenM2(S5WorldLaunch.RuntimeRoot, m2.ReferenceOnly, m2.Weights, m2.M1Layout)
                : S3WorldProcess.Open(RuntimeRoot, reference);
            Enqueue(cultivation ? S5WorldLaunch.Start(seed, campaign: true) : new JObject { ["op"] = "start", ["seed"] = seed });
        }

        public void Enqueue(JObject request) => controls.Enqueue(request);

        public static bool CanCultivateIn(JObject snapshot, string domain)
            => HasDomain(snapshot, "m2_action_domains", domain);

        internal static bool HasDomain(JObject snapshot, string field, string domain)
        {
            if (snapshot?[field] is not JArray domains) return false;
            foreach (var item in domains)
                if (item.Value<string>() == domain) return true;
            return false;
        }

        public bool CanCultivate(string domain) => cultivation && CanCultivateIn(Clock.Latest, domain);

        public bool SupportsCampaign => cultivation && HasDomain(Clock.Latest, "m2_observation_domains", "campaign");

        public void Cultivate(string domain, JObject action)
        {
            if (CanCultivate(domain) && cultivationActions.Count < 24) cultivationActions.Enqueue(action);
        }

        public void ToggleMeditation()
        {
            if (cultivation && Clock.Latest?["cultivation"] is JObject state)
                meditating = !(meditating ?? sentMeditation ?? state.Value<bool>("meditating"));
        }

        internal void QueueMeditationBatch(int steps, bool? meditate = null)
        {
            batchSize = Mathf.Clamp(steps, 1, 240);
            if (meditate.HasValue) meditating = meditate;
        }

        public void Pump(double now, Func<JArray> actions)
        {
            if (Error != null) return;
            try { chunks.Pump(); }
            catch (Exception error) { Error = error.Message; return; }
            if (pending != null)
            {
                if (!pending.IsCompleted) return;
                try
                {
                    Accept(pending.GetAwaiter().GetResult(), now);
                }
                catch (Exception error)
                {
                    Error = error.Message;
                    return;
                }
                finally { pending = null; }
            }
            if (controls.Count > 0)
            {
                pending = process.Send(controls.Dequeue());
                return;
            }
            var next = chunks.Next();
            if (next.HasValue && !chunks.IsBuilding && (!Ready || chunks.Count < 9 || stepsSinceChunk >= 3))
            {
                pending = Query("chunk_data", next.Value);
                stepsSinceChunk = 0;
                return;
            }
            if (Ready && Clock.Tick >= nextCampaignTick && SupportsCampaign)
            {
                // 机关提示参与玩法，持续迟到的步进也要给它留出查询机会。
                nextCampaignTick = Clock.Tick + 6;
                pending = process.Send(new JObject { ["op"] = "m2_state", ["domain"] = "campaign" });
                return;
            }
            // 不能只在步进空闲时查询，否则低帧率下厉飞雨等角色会一直不出现。
            if (observeNature && Ready && Clock.Tick >= nextNatureTick &&
                HasDomain(Clock.Latest, "m2_observation_domains", "ecology"))
            {
                nextNatureTick = Clock.Tick + 6;
                pending = process.Send(new JObject { ["op"] = "m2_state", ["domain"] = "ecology", ["visible_only"] = true });
                return;
            }
            if (Ready && now + .001 >= nextTick)
            {
                // 迟到时最多补一拍，防止进程暂停后堆积旧输入。
                nextTick = Math.Max(nextTick + TickSeconds, now - TickSeconds);
                var request = new JObject { ["op"] = "step", ["actions"] = actions() };
                if (batchSize > 1) request["ticks"] = batchSize;
                batchSize = 1;
                if (cultivationActions.Count > 0)
                {
                    var batch = new JArray();
                    while (cultivationActions.Count > 0) batch.Add(cultivationActions.Dequeue());
                    request["m2_actions"] = batch;
                }
                if (meditating.HasValue)
                {
                    request["meditate"] = meditating.Value;
                    sentMeditation = meditating;
                    meditating = null;
                }
                StepSent?.Invoke(request);
                pending = process.Send(request);
                stepsSinceChunk++;
                return;
            }
            if (next.HasValue && !chunks.IsBuilding)
            {
                pending = Query("chunk_data", next.Value);
                stepsSinceChunk = 0;
            }
            else if (Ready && Clock.Tick >= nextSurfaceTick)
            {
                nextSurfaceTick = Clock.Tick + 12;
                pending = Query("chunk_surface", chunks.Center);
            }
        }

        Task<JObject> Query(string op, Vector2Int coord) =>
            process.Send(new JObject { ["op"] = op, ["coord"] = new JArray(coord.x, coord.y) });

        void Accept(JObject reply, double now)
        {
            var op = reply.Value<string>("op");
            if (op == "step") sentMeditation = null;
            if (op is "save" or "load") ControlReceived?.Invoke(op, reply.Value<bool>("ok"));
            if (!reply.Value<bool>("ok"))
            {
                if (op is "start" or "step" or "chunk_data") throw new IOException(reply.Value<string>("error"));
                Notice = reply.Value<string>("error");
                if (op == "m2_geography") QueryReceived?.Invoke(reply);
                return;
            }
            if (op == "chunk_data")
            {
                chunks.BeginAdd(reply["chunk"]);
                QueryReceived?.Invoke(reply);
                return;
            }
            if (op == "chunk_surface")
            {
                chunks.RefreshSurface(reply["chunk"]);
                QueryReceived?.Invoke(reply);
                return;
            }
            if (op is "local_ambient" or "m2_state" or "m2_geography" or "m2_identity" or "m2_environment" or "m2_water_optics")
            {
                if (op == "m2_state" && reply["scene"]?["interactions"] is JArray) CampaignReceived?.Invoke(reply);
                QueryReceived?.Invoke(reply);
                return;
            }
            var snapshot = (JObject)reply["snapshot"];
            var results = snapshot["m2_results"] as JArray;
            bool relocated = op == "step" && results != null && AppliedTeleport(results);
            Notice = op switch
            {
                "save" => "已保存",
                "load" => "已读取",
                "switch_module" => "已切换推演模块",
                _ => Notice,
            };
            var reset = op is "start" or "load" or "teleport";
            if (reset)
            {
                nextTick = now;
                nextSurfaceTick = 0;
                nextNatureTick = 0;
                nextCampaignTick = 0;
                cultivationActions.Clear();
                meditating = sentMeditation = null;
                batchSize = 1;
            }
            if (reset && cultivation && snapshot.Value<string>("ruleset") != "m2")
                throw new IOException("当前游戏模式与世界存档不符");
            if (op is "start" or "load") WorldReplaced?.Invoke();
            if (op == "step" || reset) Clock.Accept(snapshot, now, reset || relocated);
            else Clock.RefreshMetadata(snapshot);
            chunks.Sync(snapshot, op is "start" or "load");
            SnapshotReceived?.Invoke(snapshot);
            if (cultivation && op == "step" && results is { Count: > 0 })
            {
                nextCampaignTick = 0;
                CultivationResults?.Invoke(results);
            }
        }

        static bool AppliedTeleport(JArray results)
        {
            foreach (var result in results)
                if (result.Value<string>("kind") == "teleport" && result.Value<bool>("applied"))
                    return true;
            return false;
        }

        public void Dispose() => process.Dispose();
    }
}

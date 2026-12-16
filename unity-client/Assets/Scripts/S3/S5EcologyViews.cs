using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

namespace S3
{
    public sealed class S5EcologyViews : IDisposable
    {
        const float ChunkMetres = 128f;
        readonly Transform root;
        readonly Dictionary<string, GameObject> models;
        readonly HashSet<string> variants;
        readonly S5WorldArt.Library library = new();
        readonly Dictionary<string, View> views = new(StringComparer.Ordinal);
        readonly HashSet<Vector2Int> active = new();
        readonly HashSet<string> reported = new(StringComparer.Ordinal);
        readonly List<string> retiring = new();
        Vector3 anchor;
        long lastReply = -1;

        public S5EcologyViews(Transform parent, S5WorldArt art)
        {
            root = new GameObject("M2 生态角色").transform;
            root.SetParent(parent, false);
            models = art.Actors().ToDictionary(item => item.id, item => item.model, StringComparer.Ordinal);
            variants = new HashSet<string>(art.crowdVariants ?? Array.Empty<string>(), StringComparer.Ordinal);
        }

        public void Sync(JObject snapshot)
        {
            anchor = S3Wire.ToUnity(snapshot["player"]["pos"]);
            active.Clear();
            foreach (var chunk in snapshot["active_chunks"])
                active.Add(new Vector2Int(chunk[0].Value<int>(), chunk[1].Value<int>()));
            retiring.Clear();
            foreach (var pair in views)
                if (!active.Contains(Region(pair.Value.Position))) retiring.Add(pair.Key);
            Retire();
        }

        public void Receive(JObject reply)
        {
            if (reply.Value<string>("op") != "m2_state" || reply["scene"]?["creatures"] is not JArray creatures) return;
            var tick = reply.Value<long>("tick");
            if (tick < lastReply) return;
            lastReply = tick;
            reported.Clear();
            foreach (var creature in creatures)
            {
                var id = creature.Value<string>("id");
                var species = creature.Value<string>("species");
                var crowd = species != null && variants.Contains(species);
                var modelName = crowd || species != null && models.ContainsKey(species) ? species : S5WorldArt.StoryAsset(id);
                var position = S3Wire.ToUnity(creature["position"]);
                if (modelName == null || !active.Contains(Region(position)))
                    continue;
                if (!reported.Add(id)) continue;
                views.TryGetValue(id, out var view);
                var level = crowd ? S5WorldArt.Library.Level((position - anchor).sqrMagnitude, view?.Level ?? -1) : -1;
                if (view == null || view.Level != level)
                {
                    var model = crowd ? library.Load(S5WorldArt.LibraryLevel("crowd", modelName, "", level) + "-actor")
                        : models.GetValueOrDefault(modelName);
                    if (model)
                    {
                        var body = Object.Instantiate(model, root);
                        body.name = id;
                        view?.Release();
                        view = new View(body, modelName, position, tick, level);
                        views[id] = view;
                    }
                }
                view?.Receive(creature, position, tick);
            }
            retiring.Clear();
            foreach (var id in views.Keys)
                if (!reported.Contains(id)) retiring.Add(id);
            Retire();
        }

        public void Render(float elapsedSeconds)
        {
            foreach (var view in views.Values) view.Render(elapsedSeconds);
        }

        public JObject Evidence(string identity)
        {
            if (!views.TryGetValue(identity, out var view)) return null;
            return new JObject
            {
                ["asset"] = view.Asset,
                ["pose"] = view.Pose,
                ["condition"] = view.Condition,
                ["frozen"] = view.Frozen,
                ["position"] = S3Wire.ToWorld(view.Position),
                ["lod"] = view.Level,
            };
        }

        static Vector2Int Region(Vector3 position) => new(Mathf.FloorToInt(position.x / ChunkMetres),
            Mathf.FloorToInt(-position.z / ChunkMetres));

        public void Reset()
        {
            lastReply = -1;
            active.Clear();
            retiring.Clear();
            retiring.AddRange(views.Keys);
            Retire();
        }

        void Retire()
        {
            foreach (var id in retiring)
            {
                views[id].Release();
                views.Remove(id);
            }
        }

        public void Dispose() => S3ChunkStream.Release(root.gameObject);

        sealed class View
        {
            readonly S5ActorMotion motion;
            Quaternion heading;
            long tick;
            float speed;
            public Vector3 Position { get; private set; }
            public string Condition { get; private set; } = "normal";
            public bool Frozen { get; private set; }
            public string Asset { get; }
            public string Pose => motion.Pose;
            public int Level { get; }
            readonly GameObject body;
            // s5_campaign.place_actor 为剧情人物和群众都传入离地 0.875 米的中心。
            // S5ArtImport.MakeActor 已把两种预制体的原点移到底部，LOD 只决定外观。
            const float ActorCenterHeight = .875f;
            Vector3 DisplayPosition => Position - Vector3.up * ActorCenterHeight;

            public View(GameObject body, string asset, Vector3 position, long worldTick, int level)
            {
                this.body = body;
                Asset = asset;
                Position = position;
                tick = worldTick;
                Level = level;
                heading = body.transform.rotation;
                body.transform.position = DisplayPosition;
                motion = new S5ActorMotion(body.GetComponentInChildren<Animator>());
            }

            public void Receive(JToken state, Vector3 position, long worldTick)
            {
                var direction = Vector3.ProjectOnPlane(S3Wire.ToUnity(state["heading"]), Vector3.up);
                if (direction.sqrMagnitude > .0001f) heading = Quaternion.LookRotation(direction);
                var intent = state["intent"]?.Value<string>("kind");
                if (worldTick > tick)
                    speed = Vector3.ProjectOnPlane(position - Position, Vector3.up).magnitude * 24f / (worldTick - tick);
                else if (speed == 0f && intent is ("patrol" or "track" or "follow" or "flee" or "pursue"))
                    speed = state.Value<float>("speed");
                var health = state.Value<float>("health");
                Frozen = state.Value<float>("frozen") >= .8f;
                // 与 m2_signals 的外显优先级一致。冰封时仍保留动作暂停。
                var condition = health <= 0 ? "death" : health <= 20 ? "dying" : Frozen ? "frozen"
                    : state.Value<float>("poison") > 0 ? "poisoned" : "normal";
                if (condition != Condition) SetCondition(condition);
                Position = position;
                tick = worldTick;
                motion.Apply(speed, null, health, tick, intent, Frozen);
            }

            void SetCondition(string condition)
            {
                Condition = condition;
                var tint = condition switch
                {
                    "poisoned" => new Color(.52f, 1f, .39f),
                    "frozen" => new Color(.46f, .81f, 1.32f),
                    "dying" => new Color(.94f, .38f, .29f),
                    "death" => new Color(.33f, .35f, .37f),
                    _ => Color.white,
                };
                // 只改这个实例，保留各材质的原色和透明度。恢复时撤掉覆盖。
                var block = new MaterialPropertyBlock();
                foreach (var renderer in body.GetComponentsInChildren<Renderer>(true))
                {
                    var materials = renderer.sharedMaterials;
                    for (int i = 0; i < materials.Length; i++)
                    {
                        var material = materials[i];
                        if (!material) continue;
                        var property = material.HasProperty("_BaseColor") ? "_BaseColor" : "baseColorFactor";
                        if (!material.HasProperty(property)) continue;
                        block.Clear();
                        block.SetColor(property, material.GetColor(property) * tint);
                        renderer.SetPropertyBlock(condition == "normal" ? null : block, i);
                    }
                }
            }

            public void Render(float elapsedSeconds)
            {
                var amount = 1f - Mathf.Exp(-16f * elapsedSeconds);
                body.transform.SetPositionAndRotation(Vector3.Lerp(body.transform.position, DisplayPosition, amount),
                    Quaternion.Slerp(body.transform.rotation, heading, amount));
            }

            public void Release()
            {
                body.SetActive(false);
                S3ChunkStream.Release(body);
            }
        }
    }
}

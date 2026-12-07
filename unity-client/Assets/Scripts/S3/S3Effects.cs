using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.Rendering;

namespace S3
{
    public sealed class S3Effects : IDisposable
    {
        readonly Transform root;
        readonly Material mist, bolt;
        readonly ParticleSystem rain;
        readonly Dictionary<string, ParticleSystem> plumes = new();
        readonly Dictionary<(long, string, string, string), GameObject> transients = new();
        readonly HashSet<string> emitting = new();
        readonly HashSet<(long, string, string, string)> live = new();

        public int TransientCount => transients.Count;

        public S3Effects(Transform parent, Shader mistShader, Shader boltShader)
        {
            root = new GameObject("World effects").transform;
            root.SetParent(parent, false);
            mist = new Material(mistShader);
            bolt = new Material(boltShader);
            rain = Particles("Rain", new Color(.65f, .78f, .86f, .55f), 1.4f, .07f, 1900);
            var shape = rain.shape;
            shape.shapeType = ParticleSystemShapeType.Box;
            shape.scale = new Vector3(17, 1, 17);
            var renderer = rain.GetComponent<ParticleSystemRenderer>();
            renderer.renderMode = ParticleSystemRenderMode.Stretch;
            renderer.lengthScale = 5.5f;
            renderer.velocityScale = .025f;
        }

        public void Sync(JObject snapshot)
        {
            var player = S3Wire.ToUnity(snapshot["player"]["pos"]);
            var env = snapshot["ambient"];
            rain.transform.position = player + Vector3.up * 10;
            var rainRate = env.Value<float>("rain");
            var sheltered = env.Value<float>("roof") >= .58f;
            SetRate(rain, sheltered ? 0 : rainRate * 1250, S3Wire.ToUnity(env["wind"]) * .38f + Vector3.down * 17);
            if (sheltered) rain.Clear();

            emitting.Clear();
            foreach (var entity in snapshot["entities"])
            {
                var id = entity.Value<string>("id");
                if (id == "player") continue;
                var position = S3Wire.ToUnity(entity["pos"]);
                if ((position - player).sqrMagnitude > 5500) continue;
                var render = snapshot["render"][id];
                if (render == null) continue;
                var wind = S3Wire.ToUnity(render["wind"]);
                var origin = position + Vector3.up * .55f * entity["half"][1].Value<float>();
                var flame = render.Value<float>("flame");
                var smoke = Mathf.Max(render.Value<float>("black_smoke"), render.Value<float>("white_smoke"));
                if (flame > .02f) Emit(id + ":fire", origin, wind * .095f + Vector3.up * 1.55f, flame * 34,
                    new Color(1f, .43f, .105f, .82f), .75f, .55f);
                if (smoke > .02f) Emit(id + ":smoke", origin + Vector3.up * .5f, wind * .32f + Vector3.up * 2.2f,
                    smoke * 28, flame > .02f ? new Color(.10f, .105f, .10f, .65f) : new Color(.77f, .79f, .75f, .39f),
                    1.6f, .9f);
                var drips = render.Value<float>("drips");
                if (drips > .035f) Emit(id + ":drips", position, wind * .04f + Vector3.down * 2, drips * 8,
                    new Color(.66f, .83f, .87f, .55f), .45f, .07f);
            }

            foreach (var key in new List<string>(plumes.Keys))
            {
                if (emitting.Contains(key)) continue;
                var particles = plumes[key];
                particles.Stop(false, ParticleSystemStopBehavior.StopEmitting);
                if (particles.IsAlive()) continue;
                S3ChunkStream.Release(particles.gameObject);
                plumes.Remove(key);
            }

            live.Clear();
            foreach (var ev in snapshot["transients"])
            {
                var kind = ev.Value<string>("kind");
                if (kind is not ("lightning" or "steam" or "water_entry" or "ice_break" or "dust")) continue;
                var key = (ev.Value<long>("tick"), kind, ev.Value<string>("source"), ev.Value<string>("target"));
                live.Add(key);
                if (transients.ContainsKey(key)) continue;
                var pos = S3Wire.ToUnity(ev["position"]);
                if ((pos - player).sqrMagnitude > 22500) continue;
                transients.Add(key, kind == "lightning" ? Lightning(pos, key.Item1) : Burst(kind, pos, ev.Value<float>("strength")));
            }
            foreach (var key in new List<(long, string, string, string)>(transients.Keys))
            {
                if (live.Contains(key)) continue;
                S3ChunkStream.Release(transients[key]);
                transients.Remove(key);
            }
        }

        ParticleSystem Particles(string name, Color color, float lifetime, float size, int limit)
        {
            var node = new GameObject(name);
            node.transform.SetParent(root, false);
            var value = node.AddComponent<ParticleSystem>();
            value.Stop(false, ParticleSystemStopBehavior.StopEmittingAndClear);
            var main = value.main;
            main.simulationSpace = ParticleSystemSimulationSpace.World;
            main.loop = true;
            main.maxParticles = limit;
            main.startColor = color;
            main.startSize = new ParticleSystem.MinMaxCurve(size * .55f, size);
            main.startLifetime = new ParticleSystem.MinMaxCurve(lifetime * .60f, lifetime);
            main.startSpeed = .45f;
            var shape = value.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = .4f;
            var renderer = value.GetComponent<ParticleSystemRenderer>();
            renderer.sharedMaterial = mist;
            renderer.shadowCastingMode = ShadowCastingMode.Off;
            return value;
        }

        static void SetRate(ParticleSystem particles, float rate, Vector3 velocity)
        {
            var emission = particles.emission;
            emission.rateOverTime = rate;
            var travel = particles.velocityOverLifetime;
            travel.enabled = true;
            travel.space = ParticleSystemSimulationSpace.World;
            travel.x = velocity.x;
            travel.y = velocity.y;
            travel.z = velocity.z;
            if (rate > 0 && !particles.isPlaying) particles.Play();
        }

        void Emit(string id, Vector3 origin, Vector3 velocity, float rate, Color color, float lifetime, float size)
        {
            if (!plumes.TryGetValue(id, out var particles))
            {
                particles = Particles(id, color, lifetime, size, 80);
                plumes.Add(id, particles);
            }
            emitting.Add(id);
            particles.transform.position = origin;
            var main = particles.main;
            main.startColor = color;
            SetRate(particles, rate, velocity);
        }

        GameObject Burst(string kind, Vector3 pos, float strength)
        {
            var tint = kind == "dust" ? new Color(.49f, .42f, .33f, .55f) : new Color(.75f, .86f, .89f, .55f);
            var particles = Particles(kind, tint, kind == "steam" ? 2.4f : .6f, kind == "steam" ? 1.05f : .32f, 75);
            particles.transform.position = pos;
            var main = particles.main;
            main.loop = false;
            main.startSpeed = new ParticleSystem.MinMaxCurve(1.4f, 2.8f);
            var emission = particles.emission;
            emission.rateOverTime = 0;
            var travel = particles.velocityOverLifetime;
            travel.enabled = true;
            travel.y = 1.4f;
            particles.Emit(Mathf.Clamp(Mathf.CeilToInt(14 * strength), 8, 64));
            return particles.gameObject;
        }

        GameObject Lightning(Vector3 pos, long tick)
        {
            var line = new GameObject("Lightning").AddComponent<LineRenderer>();
            line.transform.SetParent(root, false);
            line.sharedMaterial = bolt;
            line.startColor = new Color(.52f, .70f, 1);
            line.endColor = Color.white;
            line.startWidth = .25f;
            line.endWidth = .075f;
            line.positionCount = 11;
            var random = new System.Random((int)tick);
            for (var i = 0; i < line.positionCount; i++)
            {
                var t = i / 10f;
                var offset = new Vector3((float)random.NextDouble() - .5f, 0, (float)random.NextDouble() - .5f);
                line.SetPosition(i, pos + Vector3.up * (35 * (1 - t)) + offset * (2.5f * (1 - t)));
            }
            return line.gameObject;
        }

        public void Dispose()
        {
            S3ChunkStream.Release(root.gameObject);
            S3ChunkStream.Release(mist);
            S3ChunkStream.Release(bolt);
        }
    }
}

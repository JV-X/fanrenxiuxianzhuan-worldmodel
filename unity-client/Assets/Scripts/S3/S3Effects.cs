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
        readonly Material mist, smokeMaterial, fireMaterial, bolt;
        readonly Texture2D particleTexture;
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
            particleTexture = ParticleTexture();
            smokeMaterial = new Material(mistShader);
            smokeMaterial.SetTexture("_NoiseTex", particleTexture);
            smokeMaterial.SetFloat("_Profile", 1);
            fireMaterial = new Material(mistShader);
            fireMaterial.SetTexture("_NoiseTex", particleTexture);
            fireMaterial.SetFloat("_Profile", 2);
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
                if (flame > .02f) Emit(id + ":fire", origin, wind * .095f + Vector3.up * 1.55f, flame * 42,
                    new Color(1f, .43f, .105f, .9f), .75f, .63f);
                if (smoke > .02f) Emit(id + ":smoke", origin + Vector3.up * .5f, wind * .32f + Vector3.up * 2.2f,
                    smoke * 35, flame > .02f ? new Color(.16f, .17f, .17f, .56f) : new Color(.73f, .76f, .75f, .45f),
                    1.6f, 1.02f);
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
                if (kind is not ("lightning" or "steam" or "water_entry" or "ice_break" or "dust" or "nascent_soul_omen" or "nascent_soul_escape" or "formation_break" or "portal_travel")) continue;
                var key = (ev.Value<long>("tick"), kind, ev.Value<string>("source"), ev.Value<string>("target"));
                live.Add(key);
                if (transients.ContainsKey(key)) continue;
                var pos = S3Wire.ToUnity(ev["position"]);
                if ((pos - player).sqrMagnitude > 22500) continue;
                var effect = kind switch
                {
                    "formation_break" => Lightning(pos, key.Item1),
                    "portal_travel" => CultivationOmen(pos),
                    "lightning" => Lightning(pos, key.Item1),
                    "nascent_soul_escape" => SoulEscape(pos),
                    "nascent_soul_omen" => CultivationOmen(pos),
                    _ => Burst(kind, pos, ev.Value<float>("strength")),
                };
                transients.Add(key, effect);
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

        static Texture2D ParticleTexture()
        {
            const int size = 128;
            var texture = new Texture2D(size, size, TextureFormat.RGBA32, true, true)
            {
                name = "S3 smoke and flame density", wrapMode = TextureWrapMode.Repeat,
                filterMode = FilterMode.Bilinear,
            };
            var pixels = new Color32[size * size];
            for (int y = 0; y < size; y++)
            for (int x = 0; x < size; x++)
            {
                float u = x / (float)size, v = y / (float)size;
                float density = 0, weight = .53f;
                for (int octave = 0; octave < 4; octave++)
                {
                    float frequency = 3 * (1 << octave);
                    float a = Mathf.PerlinNoise(u * frequency + 11, v * frequency + 7);
                    float b = Mathf.PerlinNoise((u - 1) * frequency + 11, v * frequency + 7);
                    float c = Mathf.PerlinNoise(u * frequency + 11, (v - 1) * frequency + 7);
                    float d = Mathf.PerlinNoise((u - 1) * frequency + 11, (v - 1) * frequency + 7);
                    density += Mathf.Lerp(Mathf.Lerp(a, b, u), Mathf.Lerp(c, d, u), v) * weight;
                    weight *= .5f;
                }
                var value = (byte)Mathf.RoundToInt(Mathf.Clamp01((density - .25f) * 1.9f) * 255);
                pixels[y * size + x] = new Color32(value, value, value, 255);
            }
            texture.SetPixels32(pixels);
            texture.Apply(true, true);
            return texture;
        }

        void StylePlume(ParticleSystem particles, bool flame)
        {
            var renderer = particles.GetComponent<ParticleSystemRenderer>();
            renderer.sharedMaterial = flame ? fireMaterial : smokeMaterial;
            var main = particles.main;
            if (flame)
            {
                main.startSize3D = true;
                main.startSizeX = new ParticleSystem.MinMaxCurve(.35f, .65f);
                main.startSizeY = new ParticleSystem.MinMaxCurve(.85f, 1.35f);
                main.startSizeZ = .6f;
                main.startRotation = new ParticleSystem.MinMaxCurve(-.15f, .15f);
            }
            else
                main.startRotation = new ParticleSystem.MinMaxCurve(0, Mathf.PI * 2);
            var shape = particles.shape;
            shape.radius = flame ? .25f : .38f;
            var size = particles.sizeOverLifetime;
            size.enabled = true;
            size.size = new ParticleSystem.MinMaxCurve(1, new AnimationCurve(
                new Keyframe(0, flame ? .65f : .45f), new Keyframe(.25f, 1),
                new Keyframe(.75f, flame ? .78f : 1.55f), new Keyframe(1, flame ? .15f : 1.8f)));
            var color = particles.colorOverLifetime;
            color.enabled = true;
            var fade = new Gradient();
            fade.SetKeys(new[] { new GradientColorKey(Color.white, 0), new GradientColorKey(Color.white, 1) },
                new[] { new GradientAlphaKey(.12f, 0), new GradientAlphaKey(1, .16f),
                    new GradientAlphaKey(.75f, .6f), new GradientAlphaKey(0, 1) });
            color.color = new ParticleSystem.MinMaxGradient(fade);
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
                if (id.EndsWith(":fire", StringComparison.Ordinal)) StylePlume(particles, true);
                if (id.EndsWith(":smoke", StringComparison.Ordinal)) StylePlume(particles, false);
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
            if (kind == "steam" || kind == "dust") StylePlume(particles, false);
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

        static Color Element(string element) => element switch
        {
            "metal" => new Color(1f,.84f,.32f), "wood" => new Color(.32f,1f,.42f),
            "water" => new Color(.25f,.73f,1f), "earth" => new Color(.92f,.55f,.18f),
            _ => new Color(1f,.23f,.06f)
        };

        public void Sparks(Vector3 pos, string element, float size = .14f)
        {
            var p = Particles("灵光", Element(element), .42f, size, 48);
            p.transform.position = pos;
            var shape = p.shape;
            shape.radius = size;
            var main = p.main;
            main.loop = false;
            main.startSpeed = size * 5;
            p.Emit(38);
            UnityEngine.Object.Destroy(p.gameObject, .6f);
        }

        public System.Collections.IEnumerator Cast(Vector3 from, Vector3 to, string element, bool hit)
        {
            var node = new GameObject("术法轨迹");
            node.transform.SetParent(root, false);
            UnityEngine.Object.Destroy(node, 1f);
            var line = node.AddComponent<LineRenderer>();
            line.sharedMaterial = bolt;
            line.startColor = Element(element);
            line.endColor = Color.white;
            line.startWidth = .025f;
            line.endWidth = .15f;
            line.positionCount = 2;
            float duration = Mathf.Clamp(Vector3.Distance(from,to)/55f, .12f, .48f);
            for (float t = 0; t < 1; t += Time.deltaTime / duration)
            {
                line.SetPosition(0, Vector3.Lerp(from, to, t-.38f));
                line.SetPosition(1, Vector3.Lerp(from, to, t));
                yield return null;
            }
            UnityEngine.Object.Destroy(node);
            if (hit) Sparks(to, element, .35f);
        }

        GameObject SoulEscape(Vector3 pos)
        {
            var particles = Particles("元婴遁出", new Color(1f, .78f, .33f, .86f), 1.3f, .16f, 48);
            particles.transform.position = pos;
            var shape = particles.shape;
            shape.radius = .1f;
            var main = particles.main;
            main.loop = false;
            main.startSpeed = .12f;
            SetRate(particles, 0, Vector3.up * 2.1f);
            particles.Emit(36);
            return particles.gameObject;
        }

        GameObject CultivationOmen(Vector3 pos)
        {
            var particles = Particles("结婴天兆", new Color(.62f, .90f, .85f, .68f), 2.8f, .75f, 96);
            particles.transform.position = pos + Vector3.up;
            var shape = particles.shape;
            shape.shapeType = ParticleSystemShapeType.Donut;
            shape.radius = 2.8f;
            shape.donutRadius = .32f;
            shape.rotation = new Vector3(90, 0, 0);
            var main = particles.main;
            main.loop = false;
            main.startSpeed = .75f;
            var emission = particles.emission;
            emission.rateOverTime = 0;
            var travel = particles.velocityOverLifetime;
            travel.enabled = true;
            travel.y = 3.2f;
            particles.Emit(72);
            return particles.gameObject;
        }

        public void Dispose()
        {
            S3ChunkStream.Release(root.gameObject);
            S3ChunkStream.Release(mist);
            S3ChunkStream.Release(smokeMaterial);
            S3ChunkStream.Release(fireMaterial);
            S3ChunkStream.Release(particleTexture);
            S3ChunkStream.Release(bolt);
        }
    }
}

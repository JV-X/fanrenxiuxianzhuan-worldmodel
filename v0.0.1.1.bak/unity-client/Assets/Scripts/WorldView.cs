using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace WorldModel
{
    internal sealed partial class WorldView
    {
        private static readonly Vector3 FollowOffset = new(0.94f, 1.0f, -4.8f);

        private sealed class Actor
        {
            public GameObject Root;
            public GameObject Veil;
            public GameObject Fire;
            public GameObject FlyingSword;
            public Renderer Color;
            public Renderer[] TexturedTrees;
            public bool IsDragon;
            public Transform Art;
            public Vector3 ArtRest;
            public (Transform Bone, Quaternion BindRotation)[] DragonChain;
            public Renderer MarkerAnchor;
            public Color DryColor;
        }

        private readonly Camera camera;
        private readonly Light sun;
        private readonly AudioSource rainAudio;
        private readonly AudioClip rainSound;
        private readonly AudioSource effectsAudio;
        private readonly ParticleSystem rain;
        private readonly Material terrainMaterial;
        private readonly Material water;
        private readonly Material bark;
        private readonly Material needles;
        private readonly Material ember;
        private readonly Material smoke;
        private readonly Material rock;
        private readonly Material sword;
        private readonly Material lightning;
        private readonly Material rainMaterial;
        private readonly List<Material> materials = new();
        private readonly int sharedMaterialCount;
        private readonly MaterialPropertyBlock property = new();
        private readonly Dictionary<string, Actor> actors = new();
        private readonly Dictionary<string, LineRenderer> fireStreams = new();
        private readonly Dictionary<string, GameObject> smokePuffs = new();
        private readonly AudioClip swordSound;
        private readonly AudioClip thunderSound;
        private readonly AudioClip hitSound;
        private GameObject root;
        private Mesh terrainMesh;
        private MeshCollider terrainCollider;
        private float followDistance;
        private LineRenderer castLine;
        private LineRenderer swordCore;
        private ParticleSystem swordSparks;
        private Light castLight;
        private float castUntil;
        private float rainStrength;
        private JObject terrain;
        private JObject regions;
        private string[] regionNames = Array.Empty<string>();

        private static Color Hex(string code) => ColorUtility.TryParseHtmlString("#" + code, out Color value)
            ? value : Color.white;

        public WorldView(Camera camera, Light sun)
        {
            this.camera = camera;
            this.sun = sun;
            sun.shadows = LightShadows.Soft;
            terrainMaterial = NewMaterial("WorldModel/Terrain", Color.white, 0.2f);
            SetGroundArt(terrainMaterial);
            water = NewMaterial("WorldModel/Water", Hex("24595b"), 0.88f);
            bark = Lit("544436", 0.23f);
            needles = Lit("28463a", 0.23f);
            ember = Unlit("ff6b31");
            smoke = Unlit("534d49");
            rock = Lit("6a6b60", 0.2f);
            sword = Unlit("78e2f0");
            lightning = Unlit("d6d5ff");
            rainMaterial = Unlit("8eacbf");
            sharedMaterialCount = materials.Count;
            rain = CreateRain(camera.transform);
            rainAudio = camera.gameObject.AddComponent<AudioSource>();
            rainAudio.loop = true;
            rainSound = Sound("雨声", 2, (time, noise) => noise * 0.25f);
            rainAudio.clip = rainSound;
            rainAudio.volume = 0;
            effectsAudio = camera.gameObject.AddComponent<AudioSource>();
            effectsAudio.spatialBlend = 1;
            effectsAudio.minDistance = 2;
            swordSound = Sound("剑气", 0.24f, (time, noise) =>
                (Mathf.Sin(3100 * time * (1 - time)) * 0.25f + noise * 0.1f) * Mathf.Exp(-time * 16));
            thunderSound = Sound("雷声", 1.1f, (time, noise) =>
                (noise * 0.23f + Mathf.Sin(180 * time) * 0.1f) * Mathf.Exp(-time * 3.5f));
            hitSound = Sound("命中", 0.18f, (time, noise) =>
                (Mathf.Sin(600 * time) + noise) * 0.21f * Mathf.Exp(-time * 29));
        }

        public void Reset(JObject initial)
        {
            if (root != null)
            {
                root.SetActive(false);
                Object.Destroy(root);
            }
            if (terrainMesh != null)
                Object.Destroy(terrainMesh);
            foreach (Material material in materials.Skip(sharedMaterialCount).ToArray())
            {
                Object.Destroy(material);
                materials.Remove(material);
            }
            root = new GameObject("山域");
            yinyuePreview = null;
            followDistance = float.PositiveInfinity;
            actors.Clear();
            fireStreams.Clear();
            smokePuffs.Clear();
            terrain = initial["terrain"] as JObject ?? throw new ArgumentException("初态缺少地形");
            regions = initial["regions"] as JObject;
            regionNames = regions?.Properties().Select(p => p.Name).ToArray() ?? Array.Empty<string>();
            BuildTerrain();
            Decorate(initial);
            castLine = Line("术法", sword, 0.045f);
            castLine.enabled = false;
            swordCore = Line("剑气锋芒", lightning, 0.055f);
            swordCore.widthCurve = SwordTaper;
            swordCore.enabled = false;
            swordSparks = CreateSwordSparks();
            castLight = new GameObject("术法照明").AddComponent<Light>();
            castLight.transform.SetParent(root.transform, false);
            castLight.type = LightType.Point;
            castLight.range = 5;
            castLight.intensity = 0;
            castUntil = 0;
            SetWeather(0, 0);
        }

        public void Render(JObject frame, JObject next, float blend, Quaternion rotation, bool flight,
            Quaternion? orbitRotation = null, float zoom = 1)
        {
            var entities = frame["entities"] as JObject;
            var upcoming = next?["entities"] as JObject;
            if (entities == null)
                return;
            foreach (var entry in entities)
            {
                JToken state = entry.Value;
                Vector3 position = state["position"].Point();
                Vector3 nextPosition = upcoming?[entry.Key]?["position"].Point(position) ?? position;
                if (!actors.TryGetValue(entry.Key, out Actor actor))
                {
                    actor = CreateActor(entry.Key, state);
                    actors.Add(entry.Key, actor);
                }
                actor.Root.SetActive(state["present"].Flag(true));
                actor.Root.transform.position = Vector3.Lerp(position, nextPosition, blend);
                Vector3 direction = state["direction"].Point(nextPosition - position);
                bool alive = state["alive"].Flag(true);
                if (entry.Key == "han-li")
                {
                    direction = Vector3.ProjectOnPlane(rotation * Vector3.forward, Vector3.up);
                    actor.FlyingSword.SetActive(flight && alive);
                    FollowPlayer(actor.Root.transform.position, orbitRotation ?? rotation, orbitRotation.HasValue, zoom);
                }
                if (actor.IsDragon)
                {
                    direction = Vector3.ProjectOnPlane(direction, Vector3.up);
                    PoseDragon(actor, alive, (nextPosition - position).sqrMagnitude > .00001f,
                        frame["stepped_seconds"].Number());
                }
                if (actor.Art != null)
                    actor.Art.localScale = Vector3.Scale(actor.ArtRest,
                        new Vector3(1, 1 + 0.0035f * Mathf.Sin(Time.unscaledTime * 1.8f), 1));
                if (direction.sqrMagnitude > 0.0001f)
                    actor.Root.transform.rotation = Quaternion.LookRotation(direction.normalized);
                if (!alive)
                    actor.Root.transform.rotation = Quaternion.Euler(0, actor.Root.transform.eulerAngles.y, actor.IsDragon ? 12 : 83);
                if (actor.Veil != null)
                    actor.Veil.SetActive(state["veiled"].Flag());
                if (actor.Fire != null)
                    actor.Fire.SetActive(state["burning"].Flag() || state["phase"].Text() == "charging");
                if (actor.Color != null)
                {
                    property.Clear();
                    float wet = state["moisture"].Number();
                    Color tint = state["scorched"].Flag() ? Hex("28251f")
                        : Color.Lerp(actor.DryColor, actor.DryColor * 0.57f, wet);
                    property.SetColor("_BaseColor", tint);
                    property.SetFloat("_Smoothness", Mathf.Lerp(0.22f, 0.72f, wet));
                    actor.Color.SetPropertyBlock(property);
                }
                if (actor.TexturedTrees != null)
                {
                    float wet = state["moisture"].Number();
                    Color tint = state["scorched"].Flag() ? Hex("45403c")
                        : Color.Lerp(Color.white, Hex("9ca995"), wet);
                    property.Clear();
                    property.SetColor(GltfTint, tint);
                    foreach (Renderer tree in actor.TexturedTrees)
                        tree.SetPropertyBlock(property);
                }
            }
            UpdateYinyuePreview();
            foreach (var entry in actors)
                if (entities[entry.Key] == null) entry.Value.Root.SetActive(false);

            var weather = frame["weather"]?[entities["han-li"]?["region"].Text("pine_valley") ?? "pine_valley"];
            SetWeather(weather?["rain"].Number() ?? 0, weather?["cloud"].Number() ?? 0);
            RenderFire(frame, entities);
            RenderSmoke(frame["smoke"] as JObject);
            if (castLine != null && Time.unscaledTime > castUntil)
            {
                castLine.enabled = false;
                swordCore.enabled = false;
                castLight.intensity = 0;
            }
        }

        private void FollowPlayer(Vector3 position, Quaternion rotation, bool orbiting, float zoom)
        {
            Vector3 pivot = position + Vector3.up * 0.98f;
            Vector3 cameraOffset = FollowOffset * (orbiting ? zoom * 0.75f : zoom);
            Vector3 offset = rotation * cameraOffset;
            float clearance = CameraClearance(pivot, offset);
            Vector3 forward = rotation * Vector3.forward;
            if (clearance < 2.4f && forward.y > 0.15f)
            {
                Quaternion level = Quaternion.LookRotation(Vector3.ProjectOnPlane(forward, Vector3.up));
                rotation = Quaternion.Slerp(rotation, level, Mathf.InverseLerp(2.4f, 0.6f, clearance));
                offset = rotation * cameraOffset;
                clearance = CameraClearance(pivot, offset);
            }

            // Shorten immediately at a wall and ease back once there is room.
            followDistance = clearance <= followDistance ? clearance
                : Mathf.Lerp(followDistance, clearance, 1 - Mathf.Exp(-9 * Time.unscaledDeltaTime));
            camera.transform.SetPositionAndRotation(pivot + offset.normalized * followDistance,
                orbiting ? Quaternion.LookRotation(-offset) : rotation);
        }

        private static float CameraClearance(Vector3 pivot, Vector3 offset)
        {
            return Physics.SphereCast(pivot, 0.23f, offset.normalized, out RaycastHit hit,
                offset.magnitude, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore)
                ? Mathf.Max(0, hit.distance - 0.07f) : offset.magnitude;
        }

        public float TerrainDistance(Ray ray, float limit)
        {
            return terrainCollider != null && terrainCollider.Raycast(ray, out RaycastHit hit, limit)
                ? hit.distance : limit;
        }

        public Vector3 AimFromPlayer(JObject snapshot, out string target)
        {
            Ray ray = camera.ViewportPointToRay(new Vector3(0.5f, 0.5f));
            float limit = TerrainDistance(ray, 40);
            float nearest = limit;
            Vector3 point = ray.GetPoint(limit);
            target = null;
            var entities = (JObject)snapshot["entities"];
            foreach (var entry in entities)
            {
                JToken actor = entry.Value;
                if (entry.Key == "han-li" || !actor["alive"].Flag(true) || !actor["present"].Flag(true))
                    continue;
                var (height, radius) = SpellBody(actor);
                Vector3 actual = actor["position"].Point();
                Vector3 shown = actors.TryGetValue(entry.Key, out Actor visual) && visual.Root.activeInHierarchy
                    ? visual.Root.transform.position : actual;
                Vector3 offset = shown + Vector3.up * height - ray.origin;
                float depth = Vector3.Dot(ray.direction, offset);
                if (depth <= 0)
                    continue;
                float chord = radius * radius - (offset - depth * ray.direction).sqrMagnitude;
                if (chord < 0)
                    continue;
                float entryDistance = Mathf.Max(0, depth - Mathf.Sqrt(chord));
                if (entryDistance >= nearest)
                    continue;
                nearest = entryDistance;
                target = entry.Key;
                // Preserve the crosshair's offset on an actor while the next world step uses its latest position.
                point = ray.GetPoint(Mathf.Min(depth, limit)) + actual - shown;
            }

            Vector3 origin = entities["han-li"]["position"].Point() + Vector3.up * WorldData.SpellOriginHeight;
            Vector3 direction = (point - origin).normalized;
            return direction == Vector3.zero ? ray.direction : direction;
        }

        public static Vector3 SpellTargetCenter(JToken actor) =>
            actor["position"].Point() + Vector3.up * SpellBody(actor).Height;

        private static (float Height, float Radius) SpellBody(JToken actor) => actor["kind"].Text() switch
        {
            "pine" => (1.2f, 1.1f),
            "fox" or "fire_fox" => (0.15f, 0.58f),
            "crow" or "fire_crow" => (0, 0.75f),
            _ => (0.2f, 0.72f)
        };

        public bool TryGetActorViewport(string id, out Vector3 point)
        {
            point = default;
            if (!actors.TryGetValue(id, out Actor actor) || !actor.Root.activeInHierarchy || actor.MarkerAnchor == null)
                return false;
            point = camera.WorldToViewportPoint(actor.MarkerAnchor.bounds.center);
            return point.z > 0 && point.x is > 0 and < 1 && point.y is > 0 and < 1;
        }

        public void PlaySpell(Vector3 from, Vector3 to, string spell, bool sound = true)
        {
            if (castLine == null)
                return;
            bool electric = spell == "lightning";
            castLine.sharedMaterial = electric ? lightning : sword;
            castLine.widthCurve = electric ? SteadySpellWidth : SwordTaper;
            castLine.widthMultiplier = 0.17f;
            castLine.SetPosition(0, from);
            castLine.SetPosition(1, to);
            castLine.enabled = true;
            swordCore.enabled = !electric;
            if (!electric)
            {
                swordCore.SetPosition(0, Vector3.Lerp(from, to, .12f));
                swordCore.SetPosition(1, to);
            }
            castUntil = Time.unscaledTime + (electric ? 0.28f : 0.2f);
            castLight.transform.position = Vector3.Lerp(from, to, 0.15f);
            castLight.color = electric ? Hex("c2b8ff") : Hex("54dbe9");
            castLight.intensity = 9;
            if (sound)
                effectsAudio.PlayOneShot(electric ? thunderSound : swordSound, 0.8f);
        }

        public void PlayHit(JToken details)
        {
            effectsAudio.PlayOneShot(hitSound, 0.65f);
            if (details["spell"].Text() == "sword_qi" && details["position"] is JArray position)
            {
                swordSparks.transform.position = position.Point();
                swordSparks.Emit(20);
            }
        }

        public void SetAudioPaused(bool paused)
        {
            if (paused)
            {
                rainAudio.Pause();
                effectsAudio.Pause();
            }
            else
            {
                rainAudio.UnPause();
                effectsAudio.UnPause();
            }
        }

        public void Release()
        {
            if (root != null) Object.Destroy(root);
            if (terrainMesh != null) Object.Destroy(terrainMesh);
            if (rain != null) Object.Destroy(rain.gameObject);
            foreach (Material material in materials) Object.Destroy(material);
            foreach (AudioClip clip in new[] { swordSound, thunderSound, hitSound, rainSound }) Object.Destroy(clip);
            Object.Destroy(rainAudio);
            Object.Destroy(effectsAudio);
        }

        private string RegionAt(Vector3 position)
        {
            if (terrain?["region_ids"] is JArray grid && grid.Count > 0)
            {
                var origin = (JArray)terrain["origin_xz"];
                float spacing = terrain["spacing"].Number(1);
                int x = Mathf.Clamp(Mathf.RoundToInt((position.x - origin[0].Number()) / spacing), 0, grid[0].Count() - 1);
                int z = Mathf.Clamp(Mathf.RoundToInt((-position.z - origin[1].Number()) / spacing), 0, grid.Count - 1);
                return grid[z][x].Text("pine_valley");
            }
            foreach (string name in regionNames)
                if (regions?[name]?["x_range"] is JArray range && position.x >= range[0].Number() && position.x <= range[1].Number())
                    return name;
            return "pine_valley";
        }

        private void BuildTerrain()
        {
            var heights = (JArray)terrain["heights"];
            var origin = (JArray)terrain["origin_xz"];
            int rows = heights.Count;
            int columns = heights[0].Count();
            float spacing = terrain["spacing"].Number(1);
            var vertices = new Vector3[rows * columns];
            var colors = new Color[vertices.Length];
            var layers = new Vector2[vertices.Length];
            var indices = new int[(rows - 1) * (columns - 1) * 6];
            for (int z = 0; z < rows; z++)
            for (int x = 0; x < columns; x++)
            {
                int i = z * columns + x;
                Vector3 point = new(origin[0].Number() + x * spacing, heights[z][x].Number(), -origin[1].Number() - z * spacing);
                vertices[i] = point;
                string region = RegionAt(point);
                Color baseColor = region switch
                {
                    "wetland" => Hex("67785a"), "ridge" => Hex("7b796e"), _ => Hex("4e5940")
                };
                float detail = Mathf.PerlinNoise(point.x * 0.29f, point.z * 0.31f);
                colors[i] = baseColor * (0.81f + 0.35f * detail);
                colors[i].a = 1;
                layers[i] = new Vector2(region == "pine_valley" ? 0.56f : region == "wetland" ? 0.32f : 0.09f,
                    region == "ridge" ? 0.66f : 0.05f);
                if (x == columns - 1 || z == rows - 1)
                    continue;
                int k = (z * (columns - 1) + x) * 6;
                indices[k] = i; indices[k + 1] = i + 1; indices[k + 2] = i + columns;
                indices[k + 3] = i + 1; indices[k + 4] = i + columns + 1; indices[k + 5] = i + columns;
            }
            terrainMesh = new Mesh { name = "生成地形", indexFormat = IndexFormat.UInt32 };
            terrainMesh.vertices = vertices;
            terrainMesh.colors = colors;
            terrainMesh.uv = layers;
            terrainMesh.triangles = indices;
            terrainMesh.RecalculateNormals();
            terrainMesh.RecalculateBounds();
            var ground = new GameObject("地形");
            ground.transform.SetParent(root.transform, false);
            ground.AddComponent<MeshFilter>().sharedMesh = terrainMesh;
            ground.AddComponent<MeshRenderer>().sharedMaterial = terrainMaterial;
            terrainCollider = ground.AddComponent<MeshCollider>();
            terrainCollider.sharedMesh = terrainMesh;
        }

        private void Decorate(JObject initial)
        {
            if (terrain["lake"] is JObject lake && lake["size_xz"] is JArray size)
                Shape(root.transform, "溪潭", PrimitiveType.Cylinder, lake["position"].Point(),
                    new Vector3(size[0].Number(), 0.035f, size[1].Number()), water);
            var random = new System.Random((int)(initial["seed"].Number() % 32749));
            foreach (Vector3 point in terrainMesh.vertices)
            {
                if (random.NextDouble() > 0.12)
                    continue;
                var region = RegionAt(point);
                if (region == "pine_valley")
                {
                    var pine = Tree("松树", 2.4f + (float)random.NextDouble() * 3.6f);
                    pine.Root.transform.position = point;
                    pine.Root.transform.Rotate(0, random.Next(0, 360), 0);
                }
                else if (region == "ridge")
                {
                    int variant = (Mathf.RoundToInt(point.x) ^ Mathf.RoundToInt(point.z)) & 1;
                    if (!AddRock(point, variant, point.x * 29 + point.z * 47))
                        Shape(root.transform, "山石", PrimitiveType.Sphere, point, new Vector3(1.5f, 0.7f, 0.9f), rock);
                }
            }
        }

        private Actor CreateActor(string id, JToken state)
        {
            string kind = state["kind"].Text();
            if (kind == "pine" || id.StartsWith("pine-", StringComparison.Ordinal))
            {
                var tree = Tree(WorldData.Entity(id), state["height"].Number(4));
                tree.Fire = Glow(tree.Root.transform, new Vector3(0, 1, 0), Hex("ff652a"), 2.8f);
                return tree;
            }
            var actor = new Actor { Root = new GameObject(WorldData.Entity(id)) };
            actor.Root.transform.SetParent(root.transform, false);
            Transform parent = actor.Root.transform;
            if (id == "han-li")
                CreatePlayer(actor);
            else if (CreateEncounterArt(actor, id))
                return actor;
            else if (id == "fox-1" || kind is "fox" or "fire_fox")
            {
                var fur = Lit("a74027", 0.31f);
                var cream = Lit("dba372", 0.23f);
                Shape(parent, "身躯", PrimitiveType.Sphere, new Vector3(0, 0.43f, 0), new Vector3(0.56f, 0.53f, 1.06f), fur);
                Shape(parent, "头", PrimitiveType.Sphere, new Vector3(0, 0.66f, 0.43f), new Vector3(0.44f, 0.44f, 0.52f), fur);
                Shape(parent, "鼻吻", PrimitiveType.Sphere, new Vector3(0, 0.58f, 0.68f), new Vector3(0.25f, 0.2f, 0.38f), cream);
                var tail = Shape(parent, "尾", PrimitiveType.Sphere, new Vector3(0, 0.61f, -0.57f), new Vector3(0.35f, 0.34f, 0.78f), cream);
                tail.transform.rotation = Quaternion.Euler(24, 0, 0);
                foreach (float side in new[] { -1f, 1f })
                {
                    Shape(parent, "耳", PrimitiveType.Sphere, new Vector3(side * 0.15f, 0.88f, 0.42f), new Vector3(0.13f, 0.25f, 0.14f), fur);
                    foreach (float depth in new[] { -0.32f, 0.31f })
                        Shape(parent, "足", PrimitiveType.Capsule, new Vector3(side * 0.19f, 0.22f, depth), new Vector3(0.13f, 0.23f, 0.14f), fur);
                }
                actor.Fire = Glow(parent, new Vector3(0, 0.6f, 0.81f), Hex("ff8846"), 1.8f);
            }
            else if (id == "crow-1" || kind is "crow" or "fire_crow")
            {
                var coat = Lit("433347", 0.33f);
                Shape(parent, "羽身", PrimitiveType.Sphere, Vector3.zero, new Vector3(0.4f, 0.3f, 0.85f), coat);
                foreach (float side in new[] { -1f, 1f })
                    Shape(parent, "翼", PrimitiveType.Sphere, new Vector3(side * 0.65f, 0, -0.05f), new Vector3(1.15f, 0.075f, 0.53f), coat);
                actor.Fire = Glow(parent, new Vector3(0, 0, 0.52f), Hex("f58444"), 1.8f);
            }
            else
            {
                var coat = Lit(id == "zi-ling" ? "624370" : id == "mo-jiao" ? "344d5a" : "4e706b", 0.35f);
                actor.MarkerAnchor = Shape(parent, "衣身", PrimitiveType.Capsule, new Vector3(0, 0.79f, 0),
                    new Vector3(0.65f, 0.76f, 0.43f), coat).GetComponent<Renderer>();
                Shape(parent, "面容", PrimitiveType.Sphere, new Vector3(0, 1.48f, 0.05f), Vector3.one * 0.37f, Lit("ca9f83", 0.28f));
                if (id == "zi-ling")
                    actor.Veil = Shape(parent, "面纱", PrimitiveType.Cube, new Vector3(0, 1.43f, 0.23f),
                        new Vector3(0.32f, 0.25f, 0.025f), Lit("ad8ebd", 0.48f));
            }
            return actor;
        }

        private void CreatePlayer(Actor actor)
        {
            Transform parent = actor.Root.transform;
            var playerModel = Resources.Load<GameObject>("LocalModels/HanLi");
            if (playerModel != null)
            {
                var player = Object.Instantiate(playerModel, parent, false);
                player.name = playerModel.name;
                // 对齐 Tripo 模型的朝向、身高和两脚中心。
                player.transform.SetLocalPositionAndRotation(new Vector3(0.118f, 0, -0.09f),
                    Quaternion.Euler(0, 90, 0));
                player.transform.localScale = Vector3.one * 1.84f;
                actor.MarkerAnchor = player.GetComponentInChildren<Renderer>();
                if (actor.MarkerAnchor is SkinnedMeshRenderer skin)
                {
                    foreach (Transform bone in skin.bones)
                    {
                        if (bone.name == "Left_UpperLeg")
                            bone.position += parent.right * 0.095f;
                        else if (bone.name == "Right_UpperLeg")
                            bone.position -= parent.right * 0.058f;
                    }
                }
            }
            if (actor.MarkerAnchor == null)
                CreatePlaceholderPlayer(actor);

            var swordModel = Resources.Load<GameObject>("LocalModels/FlyingSword");
            actor.FlyingSword = swordModel != null ? CreateLocalSword(swordModel, parent)
                : CreatePlaceholderSword(parent);
            actor.FlyingSword.name = "飞剑";
        }

        private static GameObject CreateLocalSword(GameObject model, Transform parent)
        {
            var swordRoot = new GameObject();
            swordRoot.transform.SetParent(parent, false);
            swordRoot.transform.localPosition = new Vector3(0, -0.041f, -0.08f);
            swordRoot.transform.localScale = new Vector3(1.32f, 1, 1);
            var blade = Object.Instantiate(model, swordRoot.transform, false);
            // 长轴朝前，放平剑面并留出两脚的站位。
            blade.transform.localRotation = Quaternion.Euler(0, 180, 44);
            blade.transform.localScale = Vector3.one * 2.7f;
            return swordRoot;
        }

        private void CreatePlaceholderPlayer(Actor actor)
        {
            Transform parent = actor.Root.transform;
            var robe = Lit("37695a", 0.25f);
            var trim = Lit("b7c4a3", 0.37f);
            var dark = Lit("222b2a", 0.22f);
            var skin = Lit("c39c7e", 0.29f);
            actor.MarkerAnchor = Shape(parent, "青袍", PrimitiveType.Capsule, new Vector3(0, 1.05f, 0),
                new Vector3(0.58f, 0.36f, 0.37f), robe).GetComponent<Renderer>();
            Shape(parent, "袍摆", PrimitiveType.Capsule, new Vector3(0, 0.57f, -0.04f),
                new Vector3(0.54f, 0.44f, 0.41f), robe);
            Shape(parent, "腰带", PrimitiveType.Cylinder, new Vector3(0, 0.84f, 0),
                new Vector3(0.52f, 0.04f, 0.39f), dark);
            Shape(parent, "衣领", PrimitiveType.Cylinder, new Vector3(0, 1.34f, 0.02f),
                new Vector3(0.3f, 0.04f, 0.27f), trim);
            Shape(parent, "面容", PrimitiveType.Sphere, new Vector3(0, 1.54f, 0.035f),
                new Vector3(0.32f, 0.37f, 0.31f), skin);
            Shape(parent, "墨发", PrimitiveType.Sphere, new Vector3(0, 1.59f, -0.05f),
                new Vector3(0.34f, 0.36f, 0.27f), dark);
            Shape(parent, "发髻", PrimitiveType.Sphere, new Vector3(0, 1.76f, -0.075f),
                new Vector3(0.16f, 0.17f, 0.16f), dark);
            Shape(parent, "束发", PrimitiveType.Capsule, new Vector3(0, 1.39f, -0.18f),
                new Vector3(0.135f, 0.25f, 0.12f), dark);

            foreach (float side in new[] { -1f, 1f })
            {
                var sleeve = Shape(parent, "袍袖", PrimitiveType.Capsule, new Vector3(side * 0.36f, 0.99f, 0.04f),
                    new Vector3(0.23f, 0.26f, 0.24f), robe);
                sleeve.transform.localRotation = Quaternion.Euler(-12, 0, side * 22);
                Shape(parent, "手", PrimitiveType.Sphere, new Vector3(side * 0.45f, 0.76f, 0.09f),
                    new Vector3(0.13f, 0.15f, 0.12f), skin);
                Shape(parent, "靴", PrimitiveType.Capsule, new Vector3(side * 0.15f, 0.15f, side * 0.13f),
                    new Vector3(0.17f, 0.17f, 0.29f), dark);
            }
        }

        private GameObject CreatePlaceholderSword(Transform parent)
        {
            var swordRoot = new GameObject();
            Transform blade = swordRoot.transform;
            blade.SetParent(parent, false);
            Shape(blade, "剑身", PrimitiveType.Cube, new Vector3(0, -0.07f, 0.18f),
                new Vector3(0.23f, 0.055f, 1.83f), sword);
            Shape(blade, "剑尖", PrimitiveType.Cube, new Vector3(0, -0.07f, 1.09f),
                new Vector3(0.16f, 0.05f, 0.16f), sword).transform.localRotation = Quaternion.Euler(0, 45, 0);
            Shape(blade, "剑格", PrimitiveType.Cube, new Vector3(0, -0.07f, -0.71f),
                new Vector3(0.48f, 0.075f, 0.13f), Lit("b7c4a3", 0.37f));
            Shape(blade, "剑柄", PrimitiveType.Cube, new Vector3(0, -0.07f, -0.92f),
                new Vector3(0.13f, 0.055f, 0.35f), Lit("222b2a", 0.22f));
            return swordRoot;
        }

        private Actor Tree(string name, float height)
        {
            var tree = new GameObject(name);
            tree.transform.SetParent(root.transform, false);
            if (PlaceModel(pineModel, tree.transform, height, false, 0, out Renderer[] renderers))
                return new Actor { Root = tree, TexturedTrees = renderers, MarkerAnchor = renderers[0] };
            var trunk = Shape(tree.transform, "树干", PrimitiveType.Cylinder, Vector3.up * height * 0.33f,
                new Vector3(height * 0.085f, height * 0.35f, height * 0.085f), bark);
            for (int tier = 0; tier < 4; tier++)
            {
                float width = height * (0.58f - tier * 0.096f);
                var foliage = Shape(tree.transform, "枝叶", PrimitiveType.Sphere, Vector3.up * height * (0.44f + tier * 0.139f),
                    new Vector3(width, height * 0.29f, width * 0.83f), needles);
                foliage.transform.rotation = Quaternion.Euler(0, 39f * tier, 6 * tier);
            }
            return new Actor { Root = tree, Color = trunk.GetComponent<Renderer>(), DryColor = Hex("544436") };
        }

        private void RenderFire(JObject frame, JObject entities)
        {
            JObject streams = frame["fire_streams"] as JObject;
            if (streams == null && entities["fox-1"]?["fire_target_id"].Text() is string target && target.Length > 0
                && entities[target]?["position"] is JArray position)
            {
                streams = new JObject { ["fox-1"] = new JObject
                {
                    ["start"] = WorldData.ProtocolPoint(entities["fox-1"]["position"].Point() + Vector3.up * 0.6f),
                    ["end"] = WorldData.ProtocolPoint(position.Point() + Vector3.up)
                }};
            }
            if (streams != null)
                foreach (var stream in streams)
                {
                    if (!fireStreams.TryGetValue(stream.Key, out LineRenderer line))
                    {
                        line = Line("火流", ember, 0.21f);
                        fireStreams.Add(stream.Key, line);
                    }
                    line.SetPosition(0, stream.Value["start"].Point());
                    line.SetPosition(1, stream.Value["end"].Point());
                    line.widthMultiplier = Mathf.Clamp(stream.Value["radius"].Number(0.2f), 0.09f, 1.3f) * (0.85f + Mathf.Sin(Time.time * 21) * 0.15f);
                    line.enabled = true;
                }
            foreach (var line in fireStreams)
                if (streams?[line.Key] == null) line.Value.enabled = false;
        }

        private void RenderSmoke(JObject clouds)
        {
            if (clouds != null)
                foreach (var item in clouds)
                {
                    var position = (item.Value["position"] ?? item.Value["center"]).Point();
                    float diameter = Mathf.Clamp(item.Value["radius"].Number(0.3f), 0.15f, 2.2f) * 2;
                    if (!smokePuffs.TryGetValue(item.Key, out GameObject puff))
                    {
                        puff = Shape(root.transform, "烟气", PrimitiveType.Sphere, position, Vector3.one * diameter, smoke);
                        smokePuffs.Add(item.Key, puff);
                    }
                    puff.transform.position = position;
                    puff.transform.localScale = Vector3.one * diameter;
                }
            foreach (string id in smokePuffs.Keys.Where(id => clouds?[id] == null).ToArray())
            {
                Object.Destroy(smokePuffs[id]);
                smokePuffs.Remove(id);
            }
        }

        private void SetWeather(float amount, float cloud)
        {
            rainStrength = Mathf.Lerp(rainStrength, Mathf.Clamp01(amount), 0.18f);
            var emission = rain.emission;
            emission.rateOverTime = rainStrength * 1300;
            rainAudio.volume = rainStrength * 0.46f;
            if (!rainAudio.isPlaying && rainStrength > 0.03f)
                rainAudio.Play();
            if (rainAudio.isPlaying && rainStrength < 0.003f)
                rainAudio.Stop();
            sun.intensity = Mathf.Lerp(1.48f, 0.42f, Mathf.Max(rainStrength, cloud));
            RenderSettings.fog = true;
            RenderSettings.fogMode = FogMode.ExponentialSquared;
            RenderSettings.fogColor = Color.Lerp(Hex("9aaebb"), Hex("6d7e82"), rainStrength);
            RenderSettings.fogDensity = Mathf.Lerp(0.013f, 0.05f, rainStrength);
        }

        private ParticleSystem CreateRain(Transform parent)
        {
            var rainObject = new GameObject("近处雨幕");
            rainObject.transform.SetParent(parent, false);
            var particles = rainObject.AddComponent<ParticleSystem>();
            particles.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
            var main = particles.main;
            main.simulationSpace = ParticleSystemSimulationSpace.World;
            main.startSpeed = 0;
            main.startLifetime = 0.38f;
            main.startSize = 0.022f;
            main.maxParticles = 1500;
            var shape = particles.shape;
            shape.shapeType = ParticleSystemShapeType.Box;
            shape.scale = new Vector3(19, 8, 19);
            var velocity = particles.velocityOverLifetime;
            velocity.enabled = true;
            velocity.space = ParticleSystemSimulationSpace.World;
            velocity.x = new ParticleSystem.MinMaxCurve(1.2f);
            velocity.y = new ParticleSystem.MinMaxCurve(-21);
            velocity.z = new ParticleSystem.MinMaxCurve(1.2f);
            var renderer = particles.GetComponent<ParticleSystemRenderer>();
            renderer.sharedMaterial = rainMaterial;
            renderer.renderMode = ParticleSystemRenderMode.Stretch;
            renderer.lengthScale = 4;
            renderer.velocityScale = 0.10f;
            var emission = particles.emission;
            emission.rateOverTime = 0;
            particles.Play();
            return particles;
        }

        private static GameObject Shape(Transform parent, string name, PrimitiveType primitive, Vector3 position,
            Vector3 scale, Material material)
        {
            GameObject part = GameObject.CreatePrimitive(primitive);
            part.name = name;
            part.transform.SetParent(parent, false);
            part.transform.localPosition = position;
            part.transform.localScale = scale;
            part.GetComponent<Renderer>().sharedMaterial = material;
            var collider = part.GetComponent<Collider>();
            if (collider != null)
            {
                collider.enabled = false;
                Object.Destroy(collider);
            }
            return part;
        }

        private GameObject Glow(Transform parent, Vector3 position, Color tint, float range)
        {
            var glow = Shape(parent, "火光", PrimitiveType.Sphere, position, Vector3.one * 0.28f, ember);
            var light = glow.AddComponent<Light>();
            light.color = tint;
            light.intensity = 4;
            light.range = range;
            glow.SetActive(false);
            return glow;
        }

        private LineRenderer Line(string title, Material material, float width)
        {
            var line = new GameObject(title).AddComponent<LineRenderer>();
            line.transform.SetParent(root.transform, false);
            line.sharedMaterial = material;
            line.positionCount = 2;
            line.widthMultiplier = width;
            line.numCapVertices = 3;
            line.shadowCastingMode = ShadowCastingMode.Off;
            return line;
        }

        private Material Lit(string color, float smoothness) => NewMaterial("Universal Render Pipeline/Lit", Hex(color), smoothness);
        private Material Unlit(string color) => NewMaterial("Universal Render Pipeline/Unlit", Hex(color), 0);

        private Material NewMaterial(string shaderName, Color tint, float smoothness)
        {
            var shader = shaderName switch
            {
                "WorldModel/Terrain" => Resources.Load<Shader>("Terrain"),
                "WorldModel/Water" => Resources.Load<Shader>("Water"),
                _ => Shader.Find(shaderName)
            };
            var material = new Material(shader != null ? shader : throw new InvalidOperationException("发行包缺少着色器：" + shaderName));
            material.SetColor("_BaseColor", tint);
            if (material.HasProperty("_Smoothness")) material.SetFloat("_Smoothness", smoothness);
            materials.Add(material);
            return material;
        }

        private static AudioClip Sound(string title, float seconds, Func<float, float, float> wave)
        {
            const int rate = 22050;
            var random = new System.Random(841);
            var data = new float[(int)(rate * seconds)];
            for (int i = 0; i < data.Length; i++)
                data[i] = wave((float)i / rate, (float)random.NextDouble() * 2 - 1);
            var clip = AudioClip.Create(title, data.Length, 1, rate, false);
            clip.SetData(data, 0);
            return clip;
        }
    }
}

using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

namespace S3
{
    public sealed class S3WorldViews : IDisposable
    {
        const string BambooSwords = "bamboo-cloud-swords-ep087";
        readonly Transform root;
        readonly GameObject player;
        readonly GameObject sword;
        readonly Collider[] swordSurfaces;
        readonly GameObject beginner, bamboo, pouch;
        readonly Collider[] bambooSurfaces;
        public readonly List<string> Pack = new();
        readonly List<(GameObject model, Vector3 origin, float start)> collecting = new();
        GameObject handItem;
        string handId;
        bool ownsSword;
        GameObject plant, flower, tripod;
        const string Wings = "wind-thunder-wings-ep132", Blades = "golden-mother-child-blades-ep011";
        GameObject wings, blades;
        Transform leftWing, rightWing;
        float burstAt = -10f;
        public void BurstWings() => burstAt = Time.time;
        public bool OwnsTripod { get; private set; }
        public string GardenHint { get; private set; }
        public string InventoryHint { get; private set; }
        public Vector3 PlantPoint { get; private set; }
        public Vector3 PouchPoint => pouch ? pouch.transform.position : player.transform.position + Vector3.up;
        readonly Animator animator;
        readonly S0HanLiWind cloth;
        readonly S3Feet feet;
        readonly S3Assets assets;
        readonly Material stone, wood, leaf, fallback;
        readonly Material timberDark, iron;
        readonly Material rockSurface;
        Mesh shelterRoofMesh;
        readonly Dictionary<string, View> objects = new();
        readonly Dictionary<string, JToken> entityIndex = new();
        readonly Dictionary<string, (GameObject model, bool actor)> cultivationArt = new(StringComparer.Ordinal);
        readonly HashSet<string> libraryProps = new(StringComparer.Ordinal);
        readonly HashSet<string> libraryActors = new(StringComparer.Ordinal);
        readonly S5WorldArt.Library library;
        readonly GameObject swordArray;
        readonly Vector3 swordArrayFocus;
        readonly Dictionary<string, GameObject> arrayBlades = new(StringComparer.Ordinal);
        readonly Dictionary<Collider, string> targets = new();
        readonly HashSet<string> present = new();
        readonly List<string> removed = new();
        Vector3 anchorPosition;
        string pose;
        float previousHealth = 100;
        S0Ragdoll ragdoll;
        bool warned;

        public string Carried { get; private set; }
        public string NearbyItem { get; private set; }
        public float ItemDistance { get; private set; }
        public Vector3 ItemPosition { get; private set; }

        // 剧情道具即使是 static 也可拾取。用与模拟端一致的实体中心距离，不用镜头或脚底距离。
        void ConsiderItem(string id, string kind, JToken entity, Vector3 position, Vector3 difference)
        {
            if (kind is not ("object" or "container") || !id.StartsWith("m2:story:", StringComparison.Ordinal)
                || entity.Value<string>("attached_to") != null || entity.Value<string>("container_id") != null
                || entity.Value<float>("integrity") <= 0 || entity.Value<float>("mass") > 50) return;
            var distance = difference.magnitude;
            if (distance > ItemDistance || (distance == ItemDistance && NearbyItem != null &&
                string.CompareOrdinal(id, NearbyItem) >= 0)) return;
            NearbyItem = id;
            ItemDistance = distance;
            ItemPosition = position;
        }

        public S3WorldViews(Transform parent, Shader shader, Material rockSurface, S5WorldArt art = null)
        {
            root = new GameObject("World views").transform;
            root.SetParent(parent, false);
            assets = Resources.Load<S3Assets>("S3Assets");
            if (art)
            {
                foreach (var (id, model) in art.Actors()) cultivationArt.Add(id, (model, true));
                foreach (var entry in art.props ?? Array.Empty<S5WorldArt.Entry>())
                    if (art.HasCompleteLibrary) libraryProps.Add(entry.id);
                    else cultivationArt.Add(entry.id, (entry.model, false));
                if (art.HasCompleteLibrary)
                {
                    libraryActors.UnionWith(art.crowdVariants);
                    library = new S5WorldArt.Library();
                    swordArray = new GameObject("大庚剑阵");
                    swordArray.transform.SetParent(root, false);
                    swordArray.SetActive(false);
                    swordArrayFocus = art.arrayFocus;
                }
            }
            this.rockSurface = new Material(rockSurface);
            this.rockSurface.SetFloat("_RockSurface", 1);
            stone = MakeMaterial(shader, new Color(.38f, .41f, .39f));
            wood = MakeMaterial(shader, new Color(.44f, .26f, .15f));
            timberDark = MakeMaterial(shader, new Color(.20f,.13f,.08f));
            iron = MakeMaterial(shader, new Color(.18f,.20f,.19f));
            iron.SetFloat("_Metallic", .72f);
            leaf = MakeMaterial(shader, new Color(.16f, .32f, .23f));
            fallback = MakeMaterial(shader, new Color(.19f, .35f, .36f));

            player = assets && assets.hanLi ? Object.Instantiate(assets.hanLi, root) : Shape(PrimitiveType.Capsule, root, fallback);
            player.name = "Han Li";
            foreach (var child in player.GetComponentsInChildren<Transform>(true)) child.gameObject.layer = 2;
            player.SetActive(false);
            animator = player.GetComponentInChildren<Animator>(true);
            if (animator && animator.avatar && animator.avatar.isValid)
            {
                cloth = S0HanLiWind.Prepare(player.transform, out _);
                feet = new S3Feet(animator);
            }

            sword = new GameObject("Flying sword");
            sword.transform.SetParent(root, false);
            var blade = assets && assets.sword ? Object.Instantiate(assets.sword, sword.transform)
                : Shape(PrimitiveType.Cube, sword.transform, stone);
            beginner = blade;
            Fit(blade, new Vector3(.38f, .15f, 1.85f));
            if (library != null)
            {
                var model = Resources.Load<GameObject>(S5WorldArt.LibraryLevel("props", BambooSwords, "", 0));
                if (model)
                {
                    bamboo = new GameObject("青竹蜂云剑");
                    bamboo.transform.SetParent(sword.transform, false);
                    var holder = new GameObject("剑面");
                    holder.transform.SetParent(bamboo.transform, false);
                    var body = Object.Instantiate(model, holder.transform);
                    body.transform.localRotation = Quaternion.Euler(90,0,0);
                    Fit(holder, new Vector3(.38f, .15f, 1.85f));
                    bambooSurfaces = holder.GetComponentsInChildren<MeshFilter>().Where(m => m.sharedMesh).Select(m =>
                    {
                        m.gameObject.layer = 2;
                        var surface = m.gameObject.AddComponent<MeshCollider>();
                        surface.sharedMesh = m.sharedMesh;
                        return (Collider)surface;
                    }).ToArray();
                    bamboo.SetActive(false);
                }
                var bag = Resources.Load<GameObject>(S5WorldArt.LibraryLevel("props", "spirit-pouch", "", 1));
                if (bag)
                {
                    pouch = Object.Instantiate(bag, root);
                    Fit(pouch, new Vector3(.2f,.24f,.14f), true);
                    pouch.transform.SetParent(player.transform, true);
                    pouch.transform.localPosition = new Vector3(.24f,.88f,-.06f);
                    foreach (var t in pouch.GetComponentsInChildren<Transform>()) t.gameObject.layer = 2;
                }
            }
            var surfaces = new List<Collider>();
            foreach (var mesh in blade.GetComponentsInChildren<MeshFilter>())
            {
                if (!mesh.sharedMesh) continue;
                mesh.gameObject.layer = 2;
                var collider = mesh.gameObject.AddComponent<MeshCollider>();
                collider.sharedMesh = mesh.sharedMesh;
                surfaces.Add(collider);
            }
            swordSurfaces = surfaces.ToArray();
            sword.SetActive(false);
        }

        static Material MakeMaterial(Shader shader, Color color)
        {
            var material = new Material(shader);
            material.color = color;
            return material;
        }

        static GameObject Shape(PrimitiveType primitive, Transform parent, Material material)
        {
            var value = GameObject.CreatePrimitive(primitive);
            value.transform.SetParent(parent, false);
            var collider = value.GetComponent<Collider>();
            if (collider) collider.enabled = false;
            value.GetComponent<Renderer>().sharedMaterial = material;
            return value;
        }

        public void Sync(JObject snapshot)
        {
            present.Clear();
            entityIndex.Clear();
            foreach (var entity in snapshot["entities"])
                entityIndex[entity.Value<string>("id")] = entity;
            Carried = null;
            Pack.Clear();
            ownsSword = false;
            bool wearingWings = false, wieldingBlades = false;
            NearbyItem = null;
            ItemDistance = 6f;
            var tick = snapshot.Value<long>("tick");
            var anchor = anchorPosition = S3Wire.ToUnity(snapshot["player"]["pos"]);
            Garden(snapshot["garden"], anchor, tick);
            SyncTripod(snapshot["tripod"], anchor, tick);
            SyncSwordArray(snapshot["s5_sword_array"]);
            foreach (var entity in snapshot["entities"])
            {
                var id = entity.Value<string>("id");
                if (id == "player") continue;
                var kind = entity.Value<string>("kind");
                // 引火层仍由世界模型与特效驱动，外观由其宿主石件承担。
                if (kind is "rock_fuel" or "ember") continue;
                bool packed = entity.Value<string>("container_id") == "player";
                bool held = entity.Value<string>("attached_to") == "player";
                if (packed) Pack.Add(id);
                if ((packed || held) && id == "m2:story:" + BambooSwords && entity.Value<float>("integrity") > 0)
                    ownsSword = true;
                if (entity.Value<string>("container_id") != null) continue;
                if (held && id.StartsWith("m2:story:", StringComparison.Ordinal))
                {
                    if (kind is "object" or "container") Carried = id;
                    else if (entity.Value<float>("integrity") > 0)
                    {
                        wearingWings |= id == "m2:story:" + Wings;
                        wieldingBlades |= id == "m2:story:" + Blades;
                    }
                    continue;
                }
                var position = S3Wire.ToUnity(entity["pos"]);
                var difference = position - anchor;
                if (difference.x * difference.x + difference.z * difference.z > 300 * 300) continue;
                var part = entity.Value<string>("attached_to");
                if (part == "player") Carried = id;
                ConsiderItem(id, kind, entity, position, difference);
                if (swordArray && swordArray.activeSelf && id == "m2:story:" + BambooSwords) continue;
                present.Add(id);
                if (!objects.TryGetValue(id, out var view))
                {
                    view = Create(id, kind, entity);
                    objects.Add(id, view);
                    targets.Add(view.Collider, id);
                }
                JToken coating = null;
                if (kind == "trial_rock") entityIndex.TryGetValue(id.Replace(":trial_rock:", ":rock_fuel:"), out coating);
                if (kind == "trial_rock_fragment") entityIndex.TryGetValue(id + ":fuel", out coating);
                view.Apply(entity, anchor, coating, tick);
            }
            SyncEquipment(ref wings, Wings, wearingWings);
            SyncEquipment(ref blades, Blades, wieldingBlades);
            removed.Clear();
            foreach (var id in objects.Keys)
                if (!present.Contains(id)) removed.Add(id);
            foreach (var id in removed)
            {
                var view = objects[id];
                objects.Remove(id);
                targets.Remove(view.Collider);
                if (Pack.Contains(id) && view.Root.activeSelf && (view.Root.transform.position - anchor).sqrMagnitude < 6f)
                {
                    view.Collider.enabled = false;
                    collecting.Add((view.Root, view.Root.transform.position, Time.time));
                    continue;
                }
                view.Root.SetActive(false);
                S3ChunkStream.Release(view.Root);
            }
        }

        void SyncEquipment(ref GameObject model, string id, bool equipped)
        {
            if (model)
            {
                if (!equipped)
                {
                    model.SetActive(false);
                    if (Pack.Contains("m2:story:" + id))
                    {
                        model.SetActive(true);
                        collecting.Add((model, model.transform.position, Time.time));
                        if (model.TryGetComponent<S4MotherChildBlades>(out var weapon)) weapon.SetDeployed(false);
                    }
                    else S3ChunkStream.Release(model);
                    model = null;
                }
                return;
            }
            if (!equipped || library == null) return;
            var prefab = library.Load(S5WorldArt.LibraryLevel("props", id, "", 0));
            if (!prefab) return;
            model = new GameObject(id);
            model.transform.SetParent(root, false);
            var body = Object.Instantiate(prefab, model.transform);
            var nodes = body.GetComponentsInChildren<Transform>(true);
            foreach (var node in nodes) node.gameObject.layer = 2;
            if (id == Wings)
            {
                var mount = nodes.FirstOrDefault(node => node.name == "BackMount");
                if (mount) body.transform.localPosition -= mount.position - model.transform.position;
                leftWing = nodes.FirstOrDefault(node => node.name == "LeftWingPivot");
                rightWing = nodes.FirstOrDefault(node => node.name == "RightWingPivot");
            }
            else
            {
                Fit(body, Vector3.one * .95f, true);
                model.AddComponent<S4MotherChildBlades>().SetDeployed(true);
            }
        }

        static void BindIceFlame(GameObject model)
        {
            var nodes = model.GetComponentsInChildren<Transform>(true);
            var core = nodes.FirstOrDefault(t => t.name == "FlameCore");
            var crown = nodes.FirstOrDefault(t => t.name == "FlameCrown");
            if (core && crown) model.AddComponent<S4IceFlameMotion>().Bind(core, crown);
        }

        public void ResetPickups()
        {
            foreach (var item in collecting) S3ChunkStream.Release(item.model);
            collecting.Clear();
            burstAt = -10f;
            if (wings) S3ChunkStream.Release(wings);
            if (blades) S3ChunkStream.Release(blades);
            wings = blades = null;
            if (tripod) S3ChunkStream.Release(tripod);
            tripod = null;
            OwnsTripod = false;
        }

        void SyncTripod(JToken state, Vector3 anchor, long tick)
        {
            OwnsTripod = state?.Value<bool>("owned") == true;
            if (state == null || state.Value<bool>("claimed"))
            {
                if (tripod && OwnsTripod && tripod.activeSelf)
                    collecting.Add((tripod, tripod.transform.position, Time.time));
                else if (tripod) S3ChunkStream.Release(tripod);
                tripod = null;
                return;
            }
            var core = S3Wire.ToUnity(state["position"]);
            if (library == null || (core - anchor).sqrMagnitude > 80f * 80f)
            {
                if (tripod) tripod.SetActive(false);
                return;
            }
            if (!tripod)
            {
                var model = library.Load(S5WorldArt.LibraryLevel("props", "xutian-tripod-ep116", "", 0));
                if (!model) return;
                tripod = new GameObject("虚天鼎");
                tripod.transform.SetParent(root, false);
                var body = Object.Instantiate(model, tripod.transform);
                Fit(body, Vector3.one * 1.1f, true);
                foreach (var child in tripod.GetComponentsInChildren<Transform>()) child.gameObject.layer = 2;
            }
            tripod.SetActive(true);
            var unsealed = state.Value<bool>("unsealed");
            tripod.transform.position = core + Vector3.up * (unsealed ? 1.5f : 1.1f + .08f * Mathf.Sin(tick * .1f));
            tripod.transform.rotation = Quaternion.Euler(0, tick * (unsealed ? 1.5f : .4f), 0);
        }

        void Garden(JToken state, Vector3 anchor, long tick)
        {
            GardenHint = InventoryHint = null;
            if (state is not JObject row)
            {
                if (plant) plant.SetActive(false);
                return;
            }
            var charge = row.Value<float?>("charge");
            string bottle = charge.HasValue ? (row.Value<int>("drops") > 0 ? "绿液一滴" : $"月华 {charge:P0}") : "未持小绿瓶";
            InventoryHint = $"{bottle}    灵草 {row.Value<int>("harvested")} 株";
            var pos = S3Wire.ToUnity(row["position"]);
            var distance = Vector3.Distance(pos, anchor);
            var until = row.Value<long?>("regrow_at");
            float growth = row.Value<float>("progress");
            PlantPoint = pos - Vector3.up * .38f;
            if (distance <= 10)
                GardenHint = until.HasValue ? $"灵草再生还需 {Mathf.CeilToInt((until.Value-tick)/24f)} 秒" :
                    $"灵草  {distance:F1} 米    长势 {growth:P0}    {bottle}";
            if (distance > 75 || until.HasValue)
            {
                if (plant) plant.SetActive(false);
                return;
            }
            if (!plant)
            {
                plant = new GameObject("百草园灵草");
                plant.transform.SetParent(root,false);
                var stem = Shape(PrimitiveType.Cylinder, plant.transform, leaf);
                stem.transform.localScale = new Vector3(.027f,.4f,.027f);
                stem.transform.localPosition = Vector3.up*.4f;
                for (int i = 0; i < 10; i++)
                {
                    var sprig = Shape(PrimitiveType.Sphere, plant.transform, leaf);
                    var spin = Quaternion.Euler(0,i*137.5f,0);
                    sprig.transform.localRotation = spin * Quaternion.Euler(-35,0,0);
                    sprig.transform.localPosition = Vector3.up*(.14f+i*.053f) + spin*Vector3.forward*.13f;
                    sprig.transform.localScale = new Vector3(.105f,.028f,.38f);
                }
                flower = new GameObject("灵花");
                flower.transform.SetParent(plant.transform,false);
                for (int i = 0; i < 6; i++)
                {
                    var petal = Shape(PrimitiveType.Sphere,flower.transform,stone);
                    var spin = Quaternion.Euler(0,60*i,0);
                    petal.transform.localPosition = Vector3.up*.82f + spin*Vector3.forward*.077f;
                    petal.transform.localRotation = spin * Quaternion.Euler(-20,0,0);
                    petal.transform.localScale = new Vector3(.11f,.045f,.2f);
                    var tint = new MaterialPropertyBlock();
                    tint.SetColor("_BaseColor", new Color(1,.83f,.32f));
                    petal.GetComponent<Renderer>().SetPropertyBlock(tint);
                }
            }
            plant.SetActive(true);
            plant.transform.position = pos - Vector3.up*.875f;
            plant.transform.localScale = Vector3.one * (.36f + growth*.8f);
            flower.SetActive(growth >= 1);
        }

        void SyncSwordArray(JToken state)
        {
            if (!swordArray) return;
            if (state?["swords"] is not JArray { Count: > 0 } blades)
            {
                if (swordArray.activeSelf)
                {
                    swordArray.SetActive(false);
                    foreach (var old in arrayBlades.Values) S3ChunkStream.Release(old);
                    arrayBlades.Clear();
                }
                return;
            }
            var prefab = library.Load(S5WorldArt.LibraryLevel("props", BambooSwords, "", 2));
            if (!prefab) return;
            swordArray.transform.position = S3Wire.ToUnity(state["position"]) + swordArrayFocus;
            swordArray.SetActive(true);
            var identities = blades.Values<string>().ToHashSet(StringComparer.Ordinal);
            foreach (var retired in arrayBlades.Keys.Where(key => !identities.Contains(key)).ToArray())
            {
                arrayBlades[retired].SetActive(false);
                S3ChunkStream.Release(arrayBlades[retired]);
                arrayBlades.Remove(retired);
            }
            for (int index = 0; index < blades.Count; index++)
            {
                var id = blades[index].Value<string>();
                if (arrayBlades.ContainsKey(id)) continue;
                if (!int.TryParse(id[(id.LastIndexOf(':') + 1)..], out var number)) number = index + 1;
                int slot = number - 1;
                float angle = (slot % 24 + (slot / 24) * .4f) * 15f * Mathf.Deg2Rad;
                float radius = 3.5f + slot / 24 * 1.05f;
                var blade = Object.Instantiate(prefab, swordArray.transform);
                blade.name = id;
                var outwards = new Vector3(Mathf.Sin(angle), 0, Mathf.Cos(angle));
                blade.transform.localPosition = radius * outwards + Vector3.up * (slot / 24 * .48f);
                blade.transform.localRotation = Quaternion.LookRotation(outwards) * Quaternion.Euler(20f, 0, 0);
                arrayBlades.Add(id, blade);
            }
        }

        View Create(string id, string kind, JToken entity)
        {
            var value = new GameObject(id);
            value.transform.SetParent(root, false);
            var half = Extents(entity["half"]);
            var collider = value.AddComponent<BoxCollider>();
            collider.size = 2 * half;
            var storyAsset = S5WorldArt.StoryAsset(id);
            var asset = cultivationArt.ContainsKey(kind) ? kind : storyAsset;
            if (library != null)
            {
                if (storyAsset != null && libraryActors.Contains(storyAsset))
                    return new View(value, collider, new GameObject[4], storyAsset, library: library, group: "crowd");
                var prop = libraryProps.Contains(kind) ? kind : storyAsset;
                if (prop != null && libraryProps.Contains(prop))
                    return new View(value, collider, new GameObject[4], prop, library: library, group: "props");
                var family = kind switch
                {
                    "pine" or "pine_fragment" => "pine",
                    "rock" or "trial_rock" or "trial_rock_fragment" => "rock",
                    "shed" or "pillar" => kind,
                    "debris" when id.StartsWith("m2:story:hundred-herb-shed:", StringComparison.Ordinal) => "shed",
                    "debris" when id.StartsWith("m2:story:huanglong-pillar:", StringComparison.Ordinal) => "pillar",
                    _ => null,
                };
                if (family != null)
                {
                    int piece = -1;
                    if (id.Contains(":debris:", StringComparison.Ordinal)) int.TryParse(id[(id.LastIndexOf(':') + 1)..], out piece);
                    return new View(value, collider, new GameObject[4], family, library: library, group: "breakage", piece: piece);
                }
            }
            if (asset != null && cultivationArt.TryGetValue(asset, out var art))
            {
                var model = Object.Instantiate(art.model, value.transform);
                var special = new GameObject[4];
                special[0] = model;
                Animator actor = null;
                if (art.actor)
                {
                    actor = model.GetComponentInChildren<Animator>();
                    model.transform.localPosition = Vector3.down * half.y;
                }
                else Fit(model, 2 * half, preserveProportions: true);
                return new View(value, collider, special, asset, actor);
            }
            var pine = kind == "pine";
            var rock = kind is "rock" or "trial_rock";
            var stoneShape = rock || kind.StartsWith("shelter_", StringComparison.Ordinal);
            var fragment = kind is "pine_fragment" or "trial_rock_fragment";
            var variants = !assets ? null : pine ? assets.pines : rock ? assets.rocks : null;
            var details = variants != null && variants.Length > 0
                ? variants[(int)(StableHash(id) % variants.Length)].levels : null;
            var states = !assets ? null : pine ? assets.pineStates : rock ? assets.rockStates : null;
            var visualSize = pine ? new Vector3(3.7f, 4.7f, 3.7f) : 2 * half;
            var render = new GameObject[4];
            GameObject intact;
            if (details != null && details.Length > 0)
                intact = Detail(value.transform, details, visualSize);
            else if (fragment && assets)
            {
                var parts = kind == "pine_fragment" ? assets.pineStates : assets.rockStates;
                intact = Fragment(value.transform, parts[2], id, visualSize);
                render[1] = Fragment(value.transform, parts[3], id, visualSize);
                render[1].SetActive(false);
            }
            else
            {
                intact = kind == "crate" ? MakeCrate(value.transform, visualSize)
                    : kind.StartsWith("shelter_", StringComparison.Ordinal) && assets && assets.rocks.Length > 0
                        ? StoneShelter(value.transform, visualSize, kind == "shelter_roof")
                        : Shape(rock ? PrimitiveType.Sphere : PrimitiveType.Cube, value.transform, stoneShape ? stone : pine ? leaf : wood);
                if (kind != "crate" && !kind.StartsWith("shelter_", StringComparison.Ordinal))
                    intact.transform.localScale = visualSize;
            }
            if (pine) intact.transform.localPosition = Vector3.zero;
            render[0] = intact;
            if (states != null)
            {
                for (var i = 1; i < Mathf.Min(states.Length, 2); i++)
                {
                    if (!states[i]) continue;
                    render[i] = Object.Instantiate(states[i], value.transform);
                    Fit(render[i], visualSize);
                    render[i].SetActive(false);
                }
            }
            return new View(value, collider, render);
        }

        public JObject Evidence(string id)
        {
            if (!objects.TryGetValue(id, out var view)) return null;
            return view.Evidence();
        }

        GameObject StoneShelter(Transform parent, Vector3 size, bool roof)
        {
            var assembly = new GameObject("Natural rock shelter");
            assembly.transform.SetParent(parent, false);
            if (roof)
            {
                var slab = new GameObject("Continuous rock ceiling");
                slab.transform.SetParent(assembly.transform, false);
                shelterRoofMesh ??= RoofMesh(size);
                slab.AddComponent<MeshFilter>().sharedMesh = shelterRoofMesh;
                slab.AddComponent<MeshRenderer>().sharedMaterial = rockSurface;
            }
            int columns = roof ? 4 : 1, rows = 4;
            var cell = new Vector3(size.x / columns, size.y, size.z / rows);
            for (var z = 0; z < rows; z++)
            for (var x = 0; x < columns; x++)
            {
                int index = (x + z * columns) % assets.rocks.Length;
                var rockModel = assets.rocks[index].levels[0];
                var block = Object.Instantiate(rockModel, assembly.transform);
                block.transform.localRotation = Quaternion.Euler(0, 90 * ((x + z * 3) % 4), 0);
                block.transform.localPosition = new Vector3((x + .5f - columns * .5f) * cell.x, roof ? size.y * .13f : 0,
                    (z + .5f - rows * .5f) * cell.z);
                var target = new Vector3(cell.x * 1.16f, cell.y * (roof ? .58f : .78f + .07f * ((x + z) % 3)), cell.z * 1.16f);
                Fit(block, target);
            }
            return assembly;
        }

        static Mesh RoofMesh(Vector3 size)
        {
            const int cells = 16, stride = cells + 1, layer = stride * stride;
            var vertices = new Vector3[layer * 2];
            var colors = new Color[vertices.Length];
            var triangles = new List<int>(cells * cells * 12 + cells * 24);
            for (int z = 0; z <= cells; z++)
            for (int x = 0; x <= cells; x++)
            {
                int index = z * stride + x;
                float u = x / (float)cells, v = z / (float)cells;
                float noise = Mathf.PerlinNoise(u * 5.7f + 7, v * 5.7f + 13) * .7f +
                    Mathf.PerlinNoise(u * 16f + 2, v * 16f + 8) * .3f;
                float sx = 2 * u - 1, sz = 2 * v - 1;
                float radius = Mathf.Max(Mathf.Abs(sx), Mathf.Abs(sz));
                float angle = Mathf.Atan2(sz, sx);
                float erosion = .026f * Mathf.Sin(5 * angle + .8f) + .021f * Mathf.Sin(9 * angle + 1.2f);
                // 圆钝外圈覆盖方形遮雨范围，起伏集中在岩檐。
                float roundedRadius = Mathf.Pow(Mathf.Pow(sx * sx, 3) + Mathf.Pow(sz * sz, 3), 1f / 6);
                float scale = radius / Mathf.Max(.0001f, roundedRadius) * (1.14f + (.045f + erosion) * radius);
                float px = sx * size.x * .5f * scale, pz = sz * size.z * .5f * scale;
                float rim = Mathf.SmoothStep(0, 1, Mathf.InverseLerp(.65f, 1, radius));
                float lower = -.49f + .30f * noise + rim * (.08f + erosion);
                float upper = .22f + .27f * noise - rim * (.11f - erosion);
                vertices[index] = new Vector3(px, size.y * lower, pz);
                vertices[index + layer] = new Vector3(px, size.y * upper, pz);
                colors[index] = colors[index + layer] = Color.Lerp(new Color(.31f,.34f,.35f), new Color(.49f,.48f,.42f), noise);
            }
            for (int z = 0; z < cells; z++)
            for (int x = 0; x < cells; x++)
            {
                int a = z * stride + x, b = a + stride;
                triangles.AddRange(new[] { a, a + 1, b, b, a + 1, b + 1,
                    a + layer, b + layer, a + 1 + layer, b + layer, b + 1 + layer, a + 1 + layer });
            }
            void Side(int a, int b)
            {
                triangles.AddRange(new[] { a, b + layer, b, a, a + layer, b + layer });
            }
            for (int i = 0; i < cells; i++)
            {
                Side(i, i + 1);
                Side(cells * stride + i + 1, cells * stride + i);
                Side((i + 1) * stride, i * stride);
                Side(i * stride + cells, (i + 1) * stride + cells);
            }
            var mesh = new Mesh { name = "Layered rock ceiling", vertices = vertices, colors = colors, triangles = triangles.ToArray() };
            mesh.RecalculateNormals();
            mesh.RecalculateBounds();
            return mesh;
        }

        GameObject MakeCrate(Transform parent, Vector3 size)
        {
            var root = new GameObject("Planked crate");
            root.transform.SetParent(parent, false);
            var box = Shape(PrimitiveType.Cube, root.transform, timberDark);
            box.transform.localScale = size * .95f;
            for (var side = 0; side < 4; side++)
            {
                var face = new GameObject("Plank face").transform;
                face.SetParent(root.transform, false);
                face.localRotation = Quaternion.Euler(0, side * 90, 0);
                float width = side % 2 == 0 ? size.x : size.z;
                float depth = side % 2 == 0 ? size.z : size.x;
                for (var plank = 0; plank < 5; plank++)
                {
                    var board = Shape(PrimitiveType.Cube, face, wood);
                    board.transform.localPosition = new Vector3((plank - 2) * width / 5, 0, depth * .486f);
                    board.transform.localScale = new Vector3(width * .19f, size.y * .90f, .028f);
                }
                foreach (var height in new[] { -.34f, .34f })
                {
                    var rail = Shape(PrimitiveType.Cube, face, timberDark);
                    rail.transform.localPosition = new Vector3(0, height * size.y, depth * .499f);
                    rail.transform.localScale = new Vector3(width * .98f, size.y * .13f, .035f);
                }
                var brace = Shape(PrimitiveType.Cube, face, iron);
                brace.transform.localPosition = new Vector3(0, 0, depth * .514f);
                brace.transform.localRotation = Quaternion.Euler(0, 0, side % 2 == 0 ? 45 : -45);
                brace.transform.localScale = new Vector3(width * .075f, size.y * 1.12f, .025f);
            }
            for (var plank = 0; plank < 5; plank++)
            {
                var lid = Shape(PrimitiveType.Cube, root.transform, wood);
                lid.transform.localPosition = new Vector3((plank - 2) * size.x / 5, size.y * .488f, 0);
                lid.transform.localScale = new Vector3(size.x * .19f, .03f, size.z * .95f);
            }
            return root;
        }

        static GameObject Fragment(Transform parent, GameObject meshSet, string id, Vector3 size)
        {
            var meshes = meshSet.GetComponentsInChildren<MeshFilter>();
            Array.Sort(meshes, (a, b) => string.CompareOrdinal(a.name, b.name));
            var index = int.Parse(id[(id.LastIndexOf(':') + 1)..]);
            var mesh = meshes[index % meshes.Length];
            var chunk = new GameObject(mesh.name);
            chunk.transform.SetParent(parent, false);
            chunk.AddComponent<MeshFilter>().sharedMesh = mesh.sharedMesh;
            chunk.AddComponent<MeshRenderer>().sharedMaterials = mesh.GetComponent<MeshRenderer>().sharedMaterials;
            Fit(chunk, size, preserveProportions: true);
            return chunk;
        }

        static GameObject Detail(Transform parent, GameObject[] levels, Vector3 size)
        {
            var group = new GameObject("Detail");
            group.transform.SetParent(parent, false);
            var lod = group.AddComponent<LODGroup>();
            var levelsOfDetail = new LOD[levels.Length];
            var thresholds = new[] { .095f, .034f, .003f };
            for (var i = 0; i < levels.Length; i++)
            {
                var visual = Object.Instantiate(levels[i], group.transform);
                Fit(visual, size);
                levelsOfDetail[i] = new LOD(thresholds[i], visual.GetComponentsInChildren<Renderer>());
            }
            lod.SetLODs(levelsOfDetail);
            lod.RecalculateBounds();
            return group;
        }

        static void Fit(GameObject value, Vector3 size, bool preserveProportions = false)
        {
            var renderers = value.GetComponentsInChildren<Renderer>();
            if (renderers.Length == 0) return;
            var bounds = renderers[0].bounds;
            foreach (var renderer in renderers) bounds.Encapsulate(renderer.bounds);
            var scale = new Vector3(size.x / Mathf.Max(.001f, bounds.size.x),
                size.y / Mathf.Max(.001f, bounds.size.y), size.z / Mathf.Max(.001f, bounds.size.z));
            if (preserveProportions)
            {
                float longest = Mathf.Max(bounds.size.x, bounds.size.y, bounds.size.z);
                scale = Vector3.one * (Mathf.Max(size.x, size.y, size.z) / Mathf.Max(.001f, longest));
            }
            value.transform.localScale = Vector3.Scale(value.transform.localScale, scale);
            var center = value.transform.parent.InverseTransformPoint(bounds.center);
            value.transform.localPosition -= Vector3.Scale(center - value.transform.localPosition, scale);
            // 按最长边等比缩放后，扁平法宝的底面与碰撞盒底面之间仍有空隙。
            // 只移动外观子节点，保留世界中心、拾取碰撞盒和存档位置。
            if (preserveProportions)
                value.transform.localPosition += Vector3.up * ((bounds.size.y * scale.y - size.y) * .5f);
        }

        static uint StableHash(string text)
        {
            var hash = 2166136261u;
            foreach (var ch in text) hash = unchecked((hash ^ ch) * 16777619u);
            return hash;
        }

        static Vector3 Extents(JToken vector) =>
            new(vector[0].Value<float>(), vector[1].Value<float>(), vector[2].Value<float>());

        public bool TargetUnderCrosshair(Camera sceneCamera, out string id)
        {
            var ray = sceneCamera.ViewportPointToRay(new Vector3(.5f, .5f));
            id = null;
            return Physics.Raycast(ray, out var hit, 12, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore)
                && targets.TryGetValue(hit.collider, out id);
        }

        public Vector3 Hand => animator && animator.isHuman && animator.GetBoneTransform(HumanBodyBones.RightHand) is Transform hand
            ? hand.position : player.transform.position + Vector3.up;

        public string SpellAim(Camera camera, out Vector3 point, out float distance, out string label)
        {
            var origin = anchorPosition;
            var ray = camera.ViewportPointToRay(new Vector3(.5f, .5f));
            var found = Physics.Raycast(ray, out var hit, 64f, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
            point = found ? hit.point : ray.GetPoint(48);
            label = null;
            distance = Vector3.Distance(origin, point);
            if (found && targets.TryGetValue(hit.collider, out var id) && entityIndex.TryGetValue(id, out var entity)
                && entity.Value<string>("attached_to") != "player")
            {
                point = S3Wire.ToUnity(entity["pos"]);
                distance = Vector3.Distance(origin, point);
                label = id.EndsWith("yellow-maple-practice-post", StringComparison.Ordinal) ? "练功桩" :
                    entity.Value<string>("kind") switch
                    {
                        "pine" => "松树", "rock" or "trial_rock" => "岩石", "crate" => "木箱",
                        "shed" => "药棚", "pillar" => "阵柱", "character" => "修士", _ => S3Game.ItemName(id)
                    };
                return id;
            }
            point = origin + Vector3.ClampMagnitude(point-origin, 31.8f);
            return "@point";
        }

        S3MeditationPose meditation;

        public void RenderPlayer(Vector3 position, JToken state, Vector3 velocity, Vector3 wind, double now,
            bool meditating = false)
        {
            player.SetActive(true);
            for (int i = collecting.Count-1; i >= 0; --i)
            {
                var item = collecting[i];
                float t = Mathf.Clamp01((Time.time-item.start)/.4f);
                item.model.transform.position = Vector3.Lerp(item.origin, PouchPoint, t) + Vector3.up * (.38f*Mathf.Sin(t*Mathf.PI));
                item.model.transform.localScale = Vector3.one * (1-t*t);
                if (t < 1) continue;
                collecting.RemoveAt(i);
                S3ChunkStream.Release(item.model);
            }
            string heldId = Carried != null && Carried.StartsWith("m2:story:") ? Carried : null;
            if (handId != heldId)
            {
                if (handItem) S3ChunkStream.Release(handItem);
                handItem = null;
                handId = heldId;
            }
            if (handId != null && !handItem && library != null)
            {
                var id = S5WorldArt.StoryAsset(handId);
                if (libraryProps.Contains(id) && library.Load(S5WorldArt.LibraryLevel("props", id, "", 0)) is GameObject prefab && prefab)
                {
                    handItem = Object.Instantiate(prefab, root);
                    Fit(handItem, Vector3.one * .34f, true);
                    if (id == "blue-flame-ice-lotus-ep116") BindIceFlame(handItem);
                    foreach (var t in handItem.GetComponentsInChildren<Transform>()) t.gameObject.layer = 2;
                }
            }
            if (handItem) handItem.transform.position = Hand;
            var stance = state.Value<string>("stance");
            var flying = stance == "flying";
            var ducking = stance is "crouch" or "crouching";
            var health = state.Value<float>("health");
            if (health > 0 && ragdoll != null)
            {
                ragdoll.Dispose();
                ragdoll = null;
            }
            if (ragdoll != null) return;
            var half = Extents(state["half"]);
            var horizontal = Vector3.ProjectOnPlane(velocity, Vector3.up);
            var facing = player.transform.rotation;
            if (horizontal.sqrMagnitude > .22f)
                facing = Quaternion.Slerp(facing, Quaternion.LookRotation(horizontal), 1 - Mathf.Exp(-14 * Time.deltaTime));
            var visualFeet = position - Vector3.up * half.y;
            player.transform.SetPositionAndRotation(animator ? visualFeet : position, facing);
            if (health <= 0 && animator)
            {
                meditation = null;
                sword.SetActive(false);
                ragdoll = S0Ragdoll.Create(player.transform, longChain: false);
                if (ragdoll != null)
                    foreach (var body in ragdoll.bodies) body.linearVelocity = velocity;
                return;
            }
            if (wings)
            {
                wings.transform.SetPositionAndRotation(position + Vector3.up * .4f - facing * Vector3.forward * .18f, facing);
                float sweep = Mathf.Sin(Mathf.Clamp01((Time.time - burstAt) / .5f) * Mathf.PI);
                float angle = (flying ? 16f : 52f) * (1f - sweep) + 4f * Mathf.Sin(Time.time * 3);
                if (leftWing) leftWing.localRotation = Quaternion.Euler(0, angle, 0);
                if (rightWing) rightWing.localRotation = Quaternion.Euler(0, -angle, 0);
            }
            if (blades) blades.transform.SetPositionAndRotation(position + facing * new Vector3(.78f, .62f, .2f), facing);
            bool ridingBamboo = ownsSword && bamboo && bambooSurfaces.Length > 0;
            beginner.SetActive(!ridingBamboo);
            if (bamboo) bamboo.SetActive(ridingBamboo);
            sword.SetActive(flying);
            if (arrayBlades.Count > 0 && arrayBlades.TryGetValue("m2:story:" + BambooSwords + ":blade:01", out var firstBlade))
                firstBlade.SetActive(!flying || !ridingBamboo);
            if (flying)
            {
                var soleCentre = feet != null ? feet.Center : position - Vector3.up * half.y;
                var footLine = feet != null ? feet.Line : facing * Vector3.forward;
                var bladeHeading = footLine.sqrMagnitude > .005f
                    ? Quaternion.LookRotation(footLine) : facing;
                // 以较高鞋底定剑面，另一条腿屈膝贴合，避免绷直的腿无法向下伸长。
                var deck = feet != null ? feet.HighestSole : position.y - half.y;
                sword.transform.SetPositionAndRotation(new Vector3(soleCentre.x, deck - .075f, soleCentre.z), bladeHeading);
                Physics.SyncTransforms();
            }

            if (animator)
            {
                var next = stance switch
                {
                    "flying" => "sword-stance",
                    "swimming" => "swim",
                    "airborne" => "jump",
                    "crouch" or "crouching" => horizontal.magnitude > .25f ? "walk" : "idle",
                    _ => horizontal.magnitude > 3.2f ? "run" : horizontal.magnitude > .25f ? "walk" : "idle",
                };
                if (health + 7 < previousHealth && !flying) next = "hit-reaction";
                previousHealth = health;
                if (pose != next && animator.HasState(0, Animator.StringToHash("Base Layer." + next)))
                {
                    animator.CrossFadeInFixedTime(next, .13f);
                    pose = next;
                }
                animator.speed = ducking ? .65f : 1;
                feet?.AlignStride(animator, facing, visualFeet);
                if (ducking) feet?.Crouch(.23f);
                if (stance == "ground" || ducking) feet?.Place();
                if (flying) feet?.PlaceOnSword(sword.transform, ridingBamboo ? bambooSurfaces : swordSurfaces, sword.transform.position.y + .075f);
                cloth?.Apply((float)now, wind - S3Wire.ToUnity(state["acc"]) * .20f);
                if (stance != "ground" || next != "idle") meditation?.Reset();
                else
                {
                    if (meditating && feet != null && animator.isHuman)
                        meditation ??= new S3MeditationPose(animator, player.transform);
                    meditation?.Apply(meditating, visualFeet, facing, (float)now);
                }
            }
            else if (assets && !warned)
            {
                warned = true;
                Debug.LogWarning("S3 韩立未找到已绑定的人形骨架");
            }
        }

        public void Dispose()
        {
            ragdoll?.Dispose();
            S3ChunkStream.Release(root.gameObject);
            if (shelterRoofMesh) S3ChunkStream.Release(shelterRoofMesh);
            S3ChunkStream.Release(rockSurface);
            foreach (var material in new[] { stone, wood, leaf, fallback, timberDark, iron }) S3ChunkStream.Release(material);
        }

        sealed class View
        {
            public readonly GameObject Root;
            public readonly Collider Collider;
            readonly GameObject[] states;
            readonly MeshRenderer[] basic;
            readonly string asset;
            S5ActorMotion motion;
            readonly S5WorldArt.Library library;
            readonly string group;
            readonly int piece;
            GameObject libraryBody;
            string modelPath;
            int level = -1;
            readonly MaterialPropertyBlock block = new();
            int current;
            float previousWetness = -1, previousChar = -1;

            public View(GameObject root, Collider collider, GameObject[] states, string asset = null, Animator actor = null,
                S5WorldArt.Library library = null, string group = null, int piece = -1)
            {
                Root = root;
                Collider = collider;
                this.states = states;
                this.asset = asset;
                this.library = library;
                this.group = group;
                this.piece = piece;
                motion = actor ? new S5ActorMotion(actor) : null;
                basic = root.GetComponentsInChildren<MeshRenderer>(true);
            }

            public void Apply(JToken entity, Vector3 anchor, JToken coating, long tick)
            {
                var pos = S3Wire.ToUnity(entity["pos"]);
                if ((Root.transform.position - pos).sqrMagnitude > .00000004f)
                    Root.transform.position = pos;
                var broken = entity.Value<float>("integrity") <= 0f;
                var burning = entity.Value<bool>("burning") || (coating?.Value<bool>("burning") ?? false);
                var charred = Mathf.Max(entity.Value<float>("char_level"), coating?.Value<float>("char_level") ?? 0);
                var state = (broken ? 2 : 0) + (burning || charred > .10f ? 1 : 0);
                var solid = entity.Value<bool>("solid") && !broken;
                if (Collider.enabled != solid) Collider.enabled = solid;
                if (library != null)
                {
                    current = state;
                    RenderLibrary(entity, (pos - anchor).sqrMagnitude, broken);
                    if (motion != null && !broken) AnimateActor(entity, tick);
                    return;
                }
                if (state != current)
                {
                    if (states[current]) states[current].SetActive(false);
                    if (states[state]) states[state].SetActive(true);
                    if (!states[state] && !broken) states[0].SetActive(true);
                    current = state;
                }
                if (motion != null && !broken) AnimateActor(entity, tick);
                if ((pos - anchor).sqrMagnitude > 7200) return;
                var wet = entity.Value<float>("wetness");
                if (Mathf.Abs(wet - previousWetness) < .02f && Mathf.Abs(charred - previousChar) < .02f)
                    return;
                previousWetness = wet;
                previousChar = charred;
                foreach (var renderer in basic)
                {
                    var mat = renderer.sharedMaterial;
                    if (!mat || !mat.HasProperty("_BaseColor")) continue;
                    var color = mat.GetColor("_BaseColor");
                    var shade = 1 - wet * .20f - charred * .47f;
                    block.SetColor("_BaseColor", new Color(color.r * shade, color.g * shade, color.b * shade, color.a));
                    renderer.SetPropertyBlock(block);
                }
            }

            void RenderLibrary(JToken entity, float distanceSquared, bool broken)
            {
                if (broken)
                {
                    if (libraryBody) libraryBody.SetActive(false);
                    return;
                }
                level = S5WorldArt.Library.Level(distanceSquared, level);
                var state = group != "breakage" ? "" : piece < 0 ? (current == 0 ? "intact-" : "burning-")
                    : (current == 0 ? "fractured-" : "burning_fractured-");
                var path = S5WorldArt.LibraryLevel(group, asset, state, level);
                if (group == "crowd") path += "-actor";
                if (path == modelPath)
                {
                    if (libraryBody && !libraryBody.activeSelf) libraryBody.SetActive(true);
                    return;
                }
                var prefab = library.Load(path);
                if (!prefab) return;
                if (libraryBody)
                {
                    libraryBody.SetActive(false);
                    S3ChunkStream.Release(libraryBody);
                }
                if (piece >= 0)
                    libraryBody = Fragment(Root.transform, prefab, entity.Value<string>("id"), 2 * Extents(entity["half"]));
                else
                {
                    libraryBody = Object.Instantiate(prefab, Root.transform);
                    if (asset == "blue-flame-ice-lotus-ep116") BindIceFlame(libraryBody);
                    var half = Extents(entity["half"]);
                    if (group == "crowd")
                    {
                        libraryBody.transform.localPosition = Vector3.down * half.y;
                        motion = new S5ActorMotion(libraryBody.GetComponentInChildren<Animator>());
                    }
                    else Fit(libraryBody, 2 * half, preserveProportions: group == "props");
                }
                modelPath = path;
            }

            void AnimateActor(JToken entity, long tick)
            {
                var velocity = S3Wire.ToUnity(entity["vel"]);
                var direction = Vector3.ProjectOnPlane(velocity, Vector3.up);
                var speed = direction.magnitude;
                if (speed > .22f) (libraryBody ? libraryBody : states[0]).transform.rotation = Quaternion.LookRotation(direction);
                motion.Apply(speed, entity.Value<string>("stance"), entity.Value<float>("health"), tick);
            }

            public JObject Evidence()
            {
                var result = new JObject
                {
                    ["state"] = current,
                    ["visible"] = libraryBody ? libraryBody.activeInHierarchy : states.Any(value => value && value.activeInHierarchy),
                    ["collider"] = Collider.enabled,
                    ["position"] = S3Wire.ToWorld(Root.transform.position),
                };
                if (asset != null) result["visual_asset"] = asset;
                if (modelPath != null) result["visual_model_path"] = modelPath;
                if (motion?.Pose != null) result["pose"] = motion.Pose;
                return result;
            }
        }
    }
}

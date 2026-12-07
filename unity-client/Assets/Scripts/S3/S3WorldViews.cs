using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

namespace S3
{
    public sealed class S3WorldViews : IDisposable
    {
        readonly Transform root;
        readonly GameObject player;
        readonly GameObject sword;
        readonly Animator animator;
        readonly S0HanLiWind cloth;
        readonly S3Feet feet;
        readonly S3Assets assets;
        readonly Material stone, wood, leaf, fallback;
        readonly Dictionary<string, View> objects = new();
        readonly Dictionary<Collider, string> targets = new();
        readonly HashSet<string> present = new();
        readonly List<string> removed = new();
        string pose;
        float previousHealth = 100;
        S0Ragdoll ragdoll;
        bool warned;

        public string Carried { get; private set; }

        public S3WorldViews(Transform parent, Shader shader)
        {
            root = new GameObject("World views").transform;
            root.SetParent(parent, false);
            assets = Resources.Load<S3Assets>("S3Assets");
            stone = MakeMaterial(shader, new Color(.38f, .41f, .39f));
            wood = MakeMaterial(shader, new Color(.44f, .26f, .15f));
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

            sword = assets && assets.sword ? Object.Instantiate(assets.sword, root) : Shape(PrimitiveType.Cube, root, stone);
            sword.name = "Flying sword";
            Fit(sword, new Vector3(.38f, .15f, 1.85f));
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
            Carried = null;
            var anchor = S3Wire.ToUnity(snapshot["player"]["pos"]);
            foreach (var entity in snapshot["entities"])
            {
                var id = entity.Value<string>("id");
                if (id == "player") continue;
                var kind = entity.Value<string>("kind");
                var position = S3Wire.ToUnity(entity["pos"]);
                var difference = position - anchor;
                if (difference.x * difference.x + difference.z * difference.z > 300 * 300) continue;
                present.Add(id);
                var part = entity.Value<string>("attached_to");
                if (part == "player") Carried = id;
                if (!objects.TryGetValue(id, out var view))
                {
                    view = Create(id, kind, entity);
                    objects.Add(id, view);
                    targets.Add(view.Collider, id);
                }
                var coating = kind == "trial_rock" ? FindEntity(snapshot,
                    id.Replace(":trial_rock:", ":rock_fuel:")) : null;
                view.Apply(entity, anchor, coating);
            }
            removed.Clear();
            foreach (var id in objects.Keys)
                if (!present.Contains(id)) removed.Add(id);
            foreach (var id in removed)
            {
                var view = objects[id];
                objects.Remove(id);
                targets.Remove(view.Collider);
                view.Root.SetActive(false);
                S3ChunkStream.Release(view.Root);
            }
        }

        static JToken FindEntity(JObject snapshot, string id)
        {
            foreach (var entity in snapshot["entities"])
                if (entity.Value<string>("id") == id) return entity;
            return null;
        }

        View Create(string id, string kind, JToken entity)
        {
            var value = new GameObject(id);
            value.transform.SetParent(root, false);
            var half = Extents(entity["half"]);
            var collider = value.AddComponent<BoxCollider>();
            collider.size = 2 * half;
            var pine = kind == "pine";
            var rock = kind is "rock" or "trial_rock";
            var stoneShape = rock || kind.StartsWith("shelter_", StringComparison.Ordinal);
            var fragment = kind is "pine_fragment" or "trial_rock_fragment";
            var variants = !assets ? null : pine ? assets.pines : rock ? assets.rocks : null;
            var details = variants != null && variants.Length > 0
                ? variants[(int)(StableHash(id) % variants.Length)].levels : null;
            var states = !assets ? null : pine ? assets.pineStates : rock ? assets.rockStates : null;
            var visualSize = pine ? new Vector3(3.7f, 4.7f, 3.7f) : 2 * half;
            GameObject intact;
            if (details != null && details.Length > 0)
                intact = Detail(value.transform, details, visualSize);
            else if (fragment && assets)
            {
                var parts = kind == "pine_fragment" ? assets.pineStates : assets.rockStates;
                var model = parts[entity.Value<bool>("burning") || entity.Value<float>("char_level") > .02f ? 3 : 2];
                intact = Fragment(value.transform, model, id, visualSize);
            }
            else
            {
                intact = Shape(rock ? PrimitiveType.Sphere : PrimitiveType.Cube, value.transform, stoneShape ? stone : pine ? leaf : wood);
                intact.transform.localScale = visualSize;
            }
            if (pine) intact.transform.localPosition = Vector3.zero;
            var render = new GameObject[4];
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
            Fit(chunk, size);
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

        static void Fit(GameObject value, Vector3 size)
        {
            var renderers = value.GetComponentsInChildren<Renderer>();
            if (renderers.Length == 0) return;
            var bounds = renderers[0].bounds;
            foreach (var renderer in renderers) bounds.Encapsulate(renderer.bounds);
            var scale = new Vector3(size.x / Mathf.Max(.001f, bounds.size.x),
                size.y / Mathf.Max(.001f, bounds.size.y), size.z / Mathf.Max(.001f, bounds.size.z));
            value.transform.localScale = Vector3.Scale(value.transform.localScale, scale);
            var center = value.transform.parent.InverseTransformPoint(bounds.center);
            value.transform.localPosition -= Vector3.Scale(center - value.transform.localPosition, scale);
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

        public void RenderPlayer(Vector3 position, JToken state, Vector3 velocity, Vector3 wind, double now)
        {
            player.SetActive(true);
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
            var visualFeet = position - Vector3.up * (half.y + (ducking ? .16f : 0));
            player.transform.SetPositionAndRotation(animator ? visualFeet : position, facing);
            if (health <= 0 && animator)
            {
                sword.SetActive(false);
                ragdoll = S0Ragdoll.Create(player.transform, longChain: false);
                if (ragdoll != null)
                    foreach (var body in ragdoll.bodies) body.linearVelocity = velocity;
                return;
            }
            sword.SetActive(flying);
            if (flying)
            {
                sword.transform.SetPositionAndRotation(position - Vector3.up * (half.y + .10f),
                    facing * Quaternion.Euler(0, horizontal.sqrMagnitude > .5f ? 0 : -25, 0));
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
                if (stance == "ground" || ducking) feet?.Place();
                if (flying) feet?.PlaceOnSword(sword.transform.position.y + .075f);
                cloth?.Apply((float)now, wind - S3Wire.ToUnity(state["acc"]) * .20f);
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
            foreach (var material in new[] { stone, wood, leaf, fallback }) S3ChunkStream.Release(material);
        }

        sealed class View
        {
            public readonly GameObject Root;
            public readonly Collider Collider;
            readonly GameObject[] states;
            readonly MeshRenderer[] basic;
            readonly MaterialPropertyBlock block = new();
            int current;
            float previousWetness = -1, previousChar = -1;

            public View(GameObject root, Collider collider, GameObject[] states)
            {
                Root = root;
                Collider = collider;
                this.states = states;
                basic = root.GetComponentsInChildren<MeshRenderer>(true);
            }

            public void Apply(JToken entity, Vector3 anchor, JToken coating)
            {
                var pos = S3Wire.ToUnity(entity["pos"]);
                if ((Root.transform.position - pos).sqrMagnitude > .00000004f)
                    Root.transform.position = pos;
                var broken = entity.Value<float>("integrity") <= 0f;
                var burning = entity.Value<bool>("burning") || (coating?.Value<bool>("burning") ?? false);
                var charred = Mathf.Max(entity.Value<float>("char_level"), coating?.Value<float>("char_level") ?? 0);
                var state = (broken ? 2 : 0) + (burning || charred > .10f ? 1 : 0);
                if (state != current)
                {
                    if (states[current]) states[current].SetActive(false);
                    if (states[state]) states[state].SetActive(true);
                    if (!states[state] && !broken) states[0].SetActive(true);
                    current = state;
                }
                var solid = entity.Value<bool>("solid") && !broken;
                if (Collider.enabled != solid) Collider.enabled = solid;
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
        }
    }
}

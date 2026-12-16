using System;
using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

namespace S3
{
    public sealed class S5LandmarkViews : IDisposable
    {
        readonly Transform root;
        readonly Dictionary<string, S5WorldArt.Entry> models;
        readonly Dictionary<string, (Vector2Int owner, GameObject view)> sites = new();
        readonly HashSet<Vector2Int> active = new();
        readonly HashSet<string> reported = new();
        readonly List<string> retiring = new();
        readonly S5HarborGround harbor = new();

        public S5LandmarkViews(Transform parent, S5WorldArt art)
        {
            root = new GameObject("M2 地标外观预览").transform;
            root.SetParent(parent, false);
            models = art.landmarks.ToDictionary(record => record.id, StringComparer.Ordinal);
        }

        public void Sync(JObject snapshot)
        {
            active.Clear();
            foreach (var coord in snapshot["active_chunks"])
                active.Add(Coordinate(coord));
            harbor.Sync(active, snapshot["terrain_edits"] as JArray);
            retiring.Clear();
            foreach (var pair in sites)
                if (!active.Contains(pair.Value.owner)) retiring.Add(pair.Key);
            Retire();
        }

        public void Receive(JObject reply)
        {
            if (reply.Value<string>("op") != "chunk_data" || reply["chunk"] is not JObject chunk) return;
            var owner = Coordinate(chunk["coord"]);
            if (!active.Contains(owner)) return;
            harbor.Receive(owner, chunk);
            reported.Clear();
            if (chunk["landmarks"] is JArray landmarks)
                foreach (var site in landmarks) Place(site, chunk, owner);
            retiring.Clear();
            foreach (var pair in sites)
                if (pair.Value.owner == owner && !reported.Contains(pair.Key)) retiring.Add(pair.Key);
            Retire();
        }

        void Place(JToken site, JObject chunk, Vector2Int owner)
        {
            var id = site.Value<string>("id");
            if (!site.Value<bool>("owns_entrance") || !models.TryGetValue(id, out var entry)) return;
            reported.Add(id);
            if (!sites.TryGetValue(id, out var instance))
            {
                var view = Object.Instantiate(entry.model, root);
                view.name = id;
                AttachClientSolids(view);
                instance = (owner, view);
                sites.Add(id, instance);
            }
            var entrance = Planar(site["entrance_xz"]);
            var center = Planar(site["center_xz"]);
            var rotation = AlignEntrance(entry.entrance, center - entrance);
            entrance.y = Ground(chunk, owner, entrance);
            instance.view.transform.SetPositionAndRotation(entrance - rotation * entry.entrance, rotation);
            if (id == S5HarborGround.Id) harbor.Attach(instance.view, owner);
        }

        static void AttachClientSolids(GameObject view)
        {
            foreach (var child in view.GetComponentsInChildren<Transform>(true))
                if (child.name == "Solid_Terrain") child.gameObject.SetActive(false);
            foreach (var filter in view.GetComponentsInChildren<MeshFilter>())
            {
                if (!filter.sharedMesh) continue;
                var group = filter.transform;
                while (group != view.transform && !group.name.StartsWith("Solid_", StringComparison.Ordinal))
                    group = group.parent;
                if (group == view.transform) continue;
                // 镜头与客户端瞄准复用 S4 的实机实体网格，玩家运动仍由世界服务结算。
                if (!filter.TryGetComponent<MeshCollider>(out var collision))
                    collision = filter.gameObject.AddComponent<MeshCollider>();
                collision.sharedMesh = filter.sharedMesh;
                if (group.name == "Solid_TreeTrunks" && filter.TryGetComponent<MeshRenderer>(out var render))
                    render.enabled = false;
            }
        }

        public void Reset()
        {
            active.Clear();
            harbor.Clear();
            retiring.Clear();
            retiring.AddRange(sites.Keys);
            Retire();
        }

        void Retire()
        {
            foreach (var id in retiring)
            {
                var view = sites[id].view;
                view.SetActive(false);
                if (id == S5HarborGround.Id) harbor.Detach();
                S3ChunkStream.Release(view);
                sites.Remove(id);
            }
        }

        static Quaternion AlignEntrance(Vector3 authored, Vector3 inward)
        {
            authored.y = 0;
            return authored.sqrMagnitude > .001f && inward.sqrMagnitude > .001f
                ? Quaternion.AngleAxis(Vector3.SignedAngle(-authored, inward, Vector3.up), Vector3.up)
                : Quaternion.identity;
        }

        static Vector3 Planar(JToken point) => new(point[0].Value<float>(), 0, -point[1].Value<float>());
        static Vector2Int Coordinate(JToken coord) => new(coord[0].Value<int>(), coord[1].Value<int>());

        static float Ground(JToken chunk, Vector2Int coord, Vector3 point)
        {
            var heights = chunk["height"];
            var cells = heights.Count() - 1;
            var metres = chunk.Value<float>("size_m");
            var x = Mathf.Clamp((point.x - coord.x * metres) / metres * cells, 0, cells);
            var z = Mathf.Clamp((-point.z - coord.y * metres) / metres * cells, 0, cells);
            var col = Mathf.Min((int)x, cells - 1);
            var row = Mathf.Min((int)z, cells - 1);
            var a = Mathf.Lerp(heights[row][col].Value<float>(), heights[row][col + 1].Value<float>(), x - col);
            var b = Mathf.Lerp(heights[row + 1][col].Value<float>(), heights[row + 1][col + 1].Value<float>(), x - col);
            return Mathf.Lerp(a, b, z - row);
        }

        public void Dispose()
        {
            harbor.Clear();
            S3ChunkStream.Release(root.gameObject);
        }
    }
}

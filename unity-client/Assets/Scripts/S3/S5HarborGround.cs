using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    // 魁星岛的入口在区块边界，码头横跨东西两个区块。以服务端碰撞高度为准，
    // 仅修改实例网格，不改地标入口、凭证位置、共享资源或存档。
    internal sealed class S5HarborGround
    {
        public const string Id = "coastal-mountain-port";
        readonly Dictionary<Vector2Int, float[,]> heights = new();
        readonly List<Vector2Int> expired = new();
        readonly List<(MeshFilter filter, Mesh copy, Vector3[] source, string part)> parts = new();
        Transform site;
        Vector2Int owner;
        float size;

        public void Receive(Vector2Int coord, JObject chunk)
        {
            if (chunk["landmarks"] is not JArray sites) return;
            foreach (var marker in sites)
            {
                if (marker.Value<string>("id") != Id) continue;
                size = chunk.Value<float>("size_m");
                var rows = (JArray)chunk["height"];
                var grid = new float[rows.Count, rows.Count];
                for (int r = 0; r < rows.Count; ++r)
                for (int c = 0; c < rows.Count; ++c)
                    grid[r, c] = rows[r][c].Value<float>();
                heights[coord] = grid;
                if (site && coord != owner) Fit();
                break;
            }
        }

        public void Sync(HashSet<Vector2Int> active, JArray edits)
        {
            if (heights.Count == 0) return;
            if (!site)
            {
                expired.Clear();
                foreach (var coord in heights.Keys)
                    if (!active.Contains(coord)) expired.Add(coord);
                foreach (var coord in expired) heights.Remove(coord);
            }
            if (edits == null) return;
            bool dirty = false;
            foreach (var edit in edits)
            {
                var coord = new Vector2Int(edit[0][0].Value<int>(), edit[0][1].Value<int>());
                if (!heights.TryGetValue(coord, out var grid)) continue;
                foreach (var vertex in edit[1])
                {
                    int r = vertex[0].Value<int>(), c = vertex[1].Value<int>();
                    var height = vertex[2].Value<float>();
                    if (Mathf.Approximately(grid[r, c], height)) continue;
                    grid[r, c] = height;
                    dirty = true;
                }
            }
            if (site && dirty) Fit();
        }

        public void Attach(GameObject view, Vector2Int entrance)
        {
            if (!site)
            {
                owner = entrance;
                site = view.transform;
                foreach (var filter in view.GetComponentsInChildren<MeshFilter>())
                {
                    var source = filter.sharedMesh;
                    if (!source || !source.isReadable) continue;
                    var name = filter.name;
                    // 港湾水面与横向石岸共用跨度数十米的长三角形，先细分再采样。
                    var mesh = name is "HarborWater" or "Solid_HarborStoneQuay"
                        ? Subdivide(source) : Object.Instantiate(source);
                    filter.sharedMesh = mesh;
                    parts.Add((filter, mesh, mesh.vertices, name));
                }
            }
            Fit();
        }

        float Height(Vector3 point)
        {
            var coord = new Vector2Int(Mathf.FloorToInt(point.x / size), Mathf.FloorToInt(-point.z / size));
            if (!heights.TryGetValue(coord, out var grid))
            {
                // 邻块回执到达前暂取共享边，收到后从原网格重新采样，避免重复叠加偏移。
                coord = owner;
                grid = heights[owner];
            }
            int cells = grid.GetLength(0) - 1;
            float x = Mathf.Clamp((point.x - coord.x * size) / size * cells, 0, cells);
            float z = Mathf.Clamp((-point.z - coord.y * size) / size * cells, 0, cells);
            int c = Mathf.Min((int)x, cells - 1), r = Mathf.Min((int)z, cells - 1);
            return Mathf.Lerp(Mathf.Lerp(grid[r, c], grid[r, c + 1], x - c),
                Mathf.Lerp(grid[r + 1, c], grid[r + 1, c + 1], x - c), z - r);
        }

        void Fit()
        {
            foreach (var (filter, mesh, source, name) in parts)
            {
                var t = filter.transform;
                var toWorld = t.localToWorldMatrix;
                var fromWorld = t.worldToLocalMatrix;
                var points = new Vector3[source.Length];
                var origin = site.position.y;
                // 原港湾美术使用低于街面的独立海床，正式世界服务用统一地面。
                // 水面顶层原高 -0.6105，抬至地面以上 1.5 厘米，船体随水面一起调整。
                bool afloat = name is "HarborWater" or "WoodenBoatHulls" or "BoatMasts" or "ClothSails";
                bool pine = name.StartsWith("Pine_", System.StringComparison.Ordinal);
                float treeOffset = pine ? Height(t.position) - t.position.y : 0;
                for (int i = 0; i < source.Length; ++i)
                {
                    Vector3 world = toWorld.MultiplyPoint3x4(source[i]);
                    if (name == "RoadPaving")
                    {
                        // S4 石板中心间距 1.32 × 2 米，边缘带随机留缝。相邻石板
                        // 共用同一条边再采高度，避免路面中间露草、每块砖各自断开。
                        var local = site.InverseTransformPoint(world);
                        local.x = (Mathf.Floor(local.x / 1.32f) + .5f) * 1.32f;
                        // 港口朝海一端距原点 25 米即到岛岸陡坡，末排收在岸线内侧。
                        local.z = Mathf.Floor(local.z / 2f) * 2f + 1f;
                        if (local.z >= 25f) local.z = 24f + (local.z - 25f) * .5f;
                        world = site.TransformPoint(local);
                    }
                    float y = world.y - origin;
                    float offset = pine ? treeOffset : Height(world) - origin;
                    if (afloat) offset += .626f;
                    else if (name == "RoadPaving") offset += .02f;
                    else if (name == "Solid_HallStone" && y < .24f) offset -= .35f;
                    else if (name == "Solid_PortMountain" && y < 1.8f) offset -= 1.8f;
                    // 基座随坡度变化，上部楼阁、屋脊维持原形。
                    if (!pine && !afloat) offset *= 1f - Mathf.SmoothStep(0, 1, Mathf.InverseLerp(1, 8, y));
                    world.y += offset;
                    points[i] = fromWorld.MultiplyPoint3x4(world);
                }
                mesh.vertices = points;
                mesh.RecalculateBounds();
                mesh.RecalculateNormals();
                if (filter.TryGetComponent<MeshCollider>(out var collider)) collider.sharedMesh = mesh;
            }
        }

        static Mesh Subdivide(Mesh source)
        {
            var vertices = new List<Vector3>(source.vertices);
            var uv = new List<Vector2>(source.uv);
            var indices = new List<int>(source.triangles);
            for (int step = 0; step < 4; ++step)
            {
                var midpoints = new Dictionary<(int, int), int>();
                int Mid(int a, int b)
                {
                    var edge = a < b ? (a, b) : (b, a);
                    if (midpoints.TryGetValue(edge, out var value)) return value;
                    int index = vertices.Count;
                    vertices.Add((vertices[a] + vertices[b]) * .5f);
                    if (uv.Count > 0) uv.Add((uv[a] + uv[b]) * .5f);
                    midpoints.Add(edge, index);
                    return index;
                }
                var next = new List<int>(4 * indices.Count);
                for (int i = 0; i < indices.Count; i += 3)
                {
                    int a = indices[i], b = indices[i + 1], c = indices[i + 2];
                    int ab = Mid(a, b), bc = Mid(b, c), ca = Mid(c, a);
                    next.Add(a); next.Add(ab); next.Add(ca);
                    next.Add(ab); next.Add(b); next.Add(bc);
                    next.Add(ca); next.Add(bc); next.Add(c);
                    next.Add(ab); next.Add(bc); next.Add(ca);
                }
                indices = next;
            }
            var mesh = new Mesh { name = source.name + " 贴地" };
            mesh.SetVertices(vertices);
            if (uv.Count > 0) mesh.SetUVs(0, uv);
            mesh.SetTriangles(indices, 0);
            return mesh;
        }

        public void Detach()
        {
            foreach (var part in parts) S3ChunkStream.Release(part.copy);
            parts.Clear();
            site = null;
        }

        public void Clear()
        {
            Detach();
            heights.Clear();
        }
    }
}

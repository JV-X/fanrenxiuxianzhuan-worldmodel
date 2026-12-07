using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace S3
{
    public sealed class S3ChunkStream : IDisposable
    {
        const int Cells = 32;
        const int Vertices = Cells + 1;
        const int GroundCells = Cells * 2;
        const float Size = 128;
        static readonly int[] GroundIndices = GridIndices(GroundCells);
        static readonly Vector2Int[] Neighbors =
        {
            Vector2Int.up, Vector2Int.down, Vector2Int.left, Vector2Int.right,
        };

        readonly Transform parent;
        readonly Material groundMaterial, waterMaterial;
        readonly Dictionary<Vector2Int, Tile> loaded = new();
        readonly Stack<Tile> pool = new();
        readonly HashSet<Vector2Int> active = new();
        readonly List<Vector2Int> retired = new();
        Vector2Int center;

        public int Count => loaded.Count;
        public bool HasCenter => loaded.ContainsKey(center);
        public Vector2Int Center => center;

        public S3ChunkStream(Transform parent, Material ground, Material water)
        {
            this.parent = parent;
            groundMaterial = ground;
            waterMaterial = water;
        }

        public void Sync(JToken snapshot, bool reset = false)
        {
            center = Coord(snapshot["current_chunk"]);
            active.Clear();
            foreach (var coord in snapshot["active_chunks"]) active.Add(Coord(coord));
            retired.Clear();
            foreach (var coord in loaded.Keys)
                if (reset || !active.Contains(coord)) retired.Add(coord);
            foreach (var coord in retired)
            {
                var tile = loaded[coord];
                tile.Root.SetActive(false);
                loaded.Remove(coord);
                pool.Push(tile);
            }
            if (snapshot["terrain_edits"] is not JArray edits) return;
            foreach (var entry in edits)
            {
                var coord = Coord(entry[0]);
                if (!loaded.TryGetValue(coord, out var tile)) continue;
                var changed = false;
                foreach (var vertex in entry[1])
                {
                    var index = vertex[0].Value<int>() * Vertices + vertex[1].Value<int>();
                    var height = vertex[2].Value<float>();
                    if (Mathf.Abs(tile.Height[index] - height) < .00001f) continue;
                    tile.Height[index] = height;
                    changed = true;
                }
                if (!changed) continue;
                tile.BuildGround();
                BuildWater(coord, tile);
            }
        }

        public Vector2Int? Next()
        {
            Vector2Int? next = null;
            var best = int.MaxValue;
            foreach (var coord in active)
            {
                if (loaded.ContainsKey(coord)) continue;
                var offset = coord - center;
                var distance = offset.sqrMagnitude;
                if (distance >= best) continue;
                next = coord;
                best = distance;
            }
            return next;
        }

        public GameObject Add(JToken chunk)
        {
            var coord = Coord(chunk["coord"]);
            if (!active.Contains(coord)) return null;
            if (loaded.TryGetValue(coord, out var existing)) return existing.Root;
            var tile = pool.Count > 0 ? pool.Pop() : new Tile(parent, groundMaterial, waterMaterial);
            tile.Root.name = $"Chunk {coord.x}, {coord.y}";
            tile.Root.transform.localPosition = new Vector3(coord.x * Size, 0, -coord.y * Size);
            tile.Height = Grid(chunk["height"], Vertices);
            tile.Depth = Grid(chunk["base_water_depth"], Cells);
            var ice = chunk["initial_ice"];
            tile.Ice = ice != null && ice.Type == JTokenType.Array ? Grid(ice, Cells) : new float[Cells * Cells];
            tile.Flow = new Vector2[Cells * Cells];
            for (var row = 0; row < Cells; row++)
            for (var col = 0; col < Cells; col++)
            {
                var vector = chunk["water_flow"][row][col];
                tile.Flow[row * Cells + col] = new Vector2(vector[0].Value<float>(), -vector[1].Value<float>());
            }
            tile.ReadBiomeWeights(chunk["biome_weights"]);
            tile.BuildGround();
            loaded.Add(coord, tile);
            BuildWater(coord, tile);
            foreach (var offset in Neighbors)
                if (loaded.TryGetValue(coord + offset, out var neighbor)) BuildWater(coord + offset, neighbor);
            tile.Root.SetActive(true);
            return tile.Root;
        }

        public void RefreshSurface(JToken chunk)
        {
            var coord = Coord(chunk["coord"]);
            if (!loaded.TryGetValue(coord, out var tile)) return;
            var water = Grid(chunk["water_depth"], Cells);
            var ice = Grid(chunk["ice"], Cells);
            var changed = false;
            for (var i = 0; i < water.Length && !changed; i++)
                changed = Mathf.Abs(water[i] - tile.Depth[i]) > .015f ||
                    (ice[i] >= .012f) != (tile.Ice[i] >= .012f);
            if (!changed) return;
            tile.Depth = water;
            tile.Ice = ice;
            BuildWater(coord, tile);
            foreach (var offset in Neighbors)
                if (loaded.TryGetValue(coord + offset, out var neighbor)) BuildWater(coord + offset, neighbor);
        }

        void BuildWater(Vector2Int coord, Tile tile)
        {
            tile.Water.Clear();
            var hasWater = false;
            foreach (var depth in tile.Depth)
                if (depth >= .025f) { hasWater = true; break; }
            if (!hasWater) return;

            var positions = new Vector3[Vertices * Vertices];
            var flow = new Vector2[positions.Length];
            var frost = new Vector2[positions.Length];
            var triangles = new List<int>();
            for (var row = 0; row < Vertices; row++)
            for (var col = 0; col < Vertices; col++)
            {
                var depth = 0f;
                var speed = Vector2.zero;
                var frozen = 0f;
                for (var dz = -1; dz <= 0; dz++)
                for (var dx = -1; dx <= 0; dx++)
                {
                    var x = col + dx;
                    var z = row + dz;
                    var neighbor = coord + new Vector2Int(x < 0 ? -1 : x >= Cells ? 1 : 0,
                                                       z < 0 ? -1 : z >= Cells ? 1 : 0);
                    var available = loaded.TryGetValue(neighbor, out var source);
                    source ??= tile;
                    var i = available ? (z + Cells) % Cells * Cells + (x + Cells) % Cells
                        : Mathf.Clamp(z, 0, Cells - 1) * Cells + Mathf.Clamp(x, 0, Cells - 1);
                    depth += source.Depth[i] * .25f;
                    speed += source.Flow[i] * .25f;
                    frozen += source.Ice[i] >= .012f ? .25f : 0;
                }
                var index = row * Vertices + col;
                positions[index] = new Vector3(col * Size / Cells, tile.Height[index] + depth + .015f,
                    -row * Size / Cells);
                flow[index] = speed;
                frost[index].x = frozen;
                if (row < Cells && col < Cells && tile.Depth[row * Cells + col] >= .025f)
                    Face(triangles, index, Vertices);
            }
            tile.Water.vertices = positions;
            tile.Water.uv = flow;
            tile.Water.uv2 = frost;
            tile.Water.SetTriangles(triangles, 0);
        }

        static float[] Grid(JToken grid, int size)
        {
            var values = new float[size * size];
            for (var row = 0; row < size; row++)
            for (var col = 0; col < size; col++)
                values[row * size + col] = grid[row][col].Value<float>();
            return values;
        }

        static Vector2Int Coord(JToken coord) => new(coord[0].Value<int>(), coord[1].Value<int>());

        static int[] GridIndices(int cells)
        {
            var indices = new List<int>(cells * cells * 6);
            for (var row = 0; row < cells; row++)
            for (var col = 0; col < cells; col++)
                Face(indices, row * (cells + 1) + col, cells + 1);
            return indices.ToArray();
        }

        static void Face(List<int> triangles, int first, int stride)
        {
            triangles.Add(first);
            triangles.Add(first + 1);
            triangles.Add(first + stride);
            triangles.Add(first + 1);
            triangles.Add(first + stride + 1);
            triangles.Add(first + stride);
        }

        internal static void Release(Object item)
        {
            if (Application.isPlaying) Object.Destroy(item); else Object.DestroyImmediate(item);
        }

        public void Dispose()
        {
            foreach (var tile in loaded.Values) tile.Dispose();
            foreach (var tile in pool) tile.Dispose();
            loaded.Clear();
            pool.Clear();
        }

        sealed class Tile : IDisposable
        {
            public readonly GameObject Root;
            public readonly Mesh Water;
            public float[] Height, Depth, Ice;
            public Vector2[] Flow;
            readonly Mesh ground;
            readonly MeshCollider collider;
            readonly Color[] coarseColors = new Color[Vertices * Vertices];
            static readonly Color[] Biomes =
            {
                new(.33f, .41f, .27f), new(.36f, .39f, .33f), new(.51f, .46f, .33f),
            };

            public Tile(Transform parent, Material groundMaterial, Material waterMaterial)
            {
                Root = new GameObject("Chunk");
                Root.SetActive(false);
                Root.transform.SetParent(parent, false);
                ground = MakeMesh(Root, groundMaterial, "Ground");
                collider = Root.AddComponent<MeshCollider>();
                var waterObject = new GameObject("Water");
                waterObject.transform.SetParent(Root.transform, false);
                Water = MakeMesh(waterObject, waterMaterial, "Water");
                waterObject.GetComponent<MeshRenderer>().shadowCastingMode = ShadowCastingMode.Off;
            }

            static Mesh MakeMesh(GameObject host, Material material, string name)
            {
                var mesh = new Mesh { name = name };
                host.AddComponent<MeshFilter>().sharedMesh = mesh;
                host.AddComponent<MeshRenderer>().sharedMaterial = material;
                return mesh;
            }

            public void ReadBiomeWeights(JToken weights)
            {
                for (var row = 0; row < Vertices; row++)
                for (var col = 0; col < Vertices; col++)
                {
                    var values = weights[row][col];
                    var blend = Biomes[0] * values[0].Value<float>() + Biomes[1] * values[1].Value<float>()
                        + Biomes[2] * values[2].Value<float>();
                    coarseColors[row * Vertices + col] = blend;
                }
            }

            public void BuildGround()
            {
                const int width = GroundCells + 1;
                var vertices = new Vector3[width * width];
                var colors = new Color[vertices.Length];
                for (var row = 0; row < width; row++)
                for (var col = 0; col < width; col++)
                {
                    var x = Mathf.Min(Cells - 1, col / 2);
                    var z = Mathf.Min(Cells - 1, row / 2);
                    var u = col * .5f - x;
                    var v = row * .5f - z;
                    var first = z * Vertices + x;
                    var second = first + Vertices;
                    var height = Mathf.Lerp(Mathf.Lerp(Height[first], Height[first + 1], u),
                        Mathf.Lerp(Height[second], Height[second + 1], u), v);
                    vertices[row * width + col] = new Vector3(col * Size / GroundCells, height, -row * Size / GroundCells);
                    colors[row * width + col] = Color.Lerp(Color.Lerp(coarseColors[first], coarseColors[first + 1], u),
                        Color.Lerp(coarseColors[second], coarseColors[second + 1], u), v);
                }
                collider.sharedMesh = null;
                ground.Clear();
                ground.vertices = vertices;
                ground.colors = colors;
                ground.triangles = GroundIndices;
                ground.RecalculateNormals();
                collider.sharedMesh = ground;
            }

            public void Dispose()
            {
                Release(Root);
                Release(ground);
                Release(Water);
            }
        }
    }
}

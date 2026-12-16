using System;
using System.Collections.Generic;
using System.Threading.Tasks;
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
        static readonly int AerialId = Shader.PropertyToID("_S3Aerial");
        static readonly int[] GroundIndices = GridIndices(GroundCells);
        static readonly Vector2Int[] Neighbors =
        {
            Vector2Int.up, Vector2Int.down, Vector2Int.left, Vector2Int.right,
        };

        readonly Transform parent;
        readonly Material groundMaterial, waterMaterial, grassMaterial;
        readonly Dictionary<Vector2Int, Tile> loaded = new();
        readonly Stack<Tile> pool = new();
        readonly HashSet<Vector2Int> active = new();
        readonly List<Vector2Int> retired = new();
        readonly HashSet<Vector2Int> dirtyWater = new();
        readonly Queue<Vector2Int> waterQueue = new();
        Tile building;
        Vector2Int buildingCoord;
        Task baking;
        bool buildingDiscarded;
        Vector2Int center;
        Vector2 playerXZ;
        float viewRadius;

        public int Count => loaded.Count;
        public bool HasCenter => loaded.ContainsKey(center);
        public Vector2Int Center => center;
        public float Clearance { get; private set; }

        public S3ChunkStream(Transform parent, Material ground, Material water, Material grass = null)
        {
            this.parent = parent;
            groundMaterial = ground;
            waterMaterial = water;
            grassMaterial = grass;
        }

        public void Sync(JToken snapshot, bool reset = false)
        {
            center = Coord(snapshot["current_chunk"]);
            if (snapshot["player"]?["pos"] is JArray point && snapshot["surface"] is JObject surface)
            {
                playerXZ = new Vector2(point[0].Value<float>(), point[2].Value<float>());
                var floor = surface.Value<float>("height") + surface.Value<float>("water_depth");
                Clearance = Mathf.Max(0, point[1].Value<float>() - floor);
            }
            if (reset) viewRadius = 0;
            active.Clear();
            foreach (var coord in snapshot["active_chunks"]) active.Add(Coord(coord));
            if (building != null && (reset || !active.Contains(buildingCoord)))
                buildingDiscarded = true;
            retired.Clear();
            foreach (var coord in loaded.Keys)
                if (reset || !active.Contains(coord)) retired.Add(coord);
            foreach (var coord in retired)
            {
                var tile = loaded[coord];
                tile.Root.SetActive(false);
                loaded.Remove(coord);
                pool.Push(tile);
                dirtyWater.Remove(coord);
            }
            foreach (var pair in loaded)
                pair.Value.ShowGrass(Mathf.Abs(pair.Key.x - center.x) <= 1 && Mathf.Abs(pair.Key.y - center.y) <= 1);
            UpdateHorizon();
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
                QueueWater(coord);
            }
        }

        // 仅使用已经完成网格和碰撞装配的区域。跨区时新一列还在异步生成，
        // 先收拢到最近缺块，再逐步放远，避免看到方形切口或整列地面突然出现。
        void UpdateHorizon()
        {
            if (!Application.isPlaying || !HasCenter) return;
            var edge = Size * 2;
            for (var row = -2; row <= 2; row++)
            for (var col = -2; col <= 2; col++)
            {
                var key = center + new Vector2Int(col, row);
                if (loaded.ContainsKey(key)) continue;
                edge = Mathf.Min(edge, DistanceToTile(key));
            }
            var target = Mathf.Max(1f, edge - 5f);
            viewRadius = viewRadius <= 0 ? target : Mathf.Min(target, viewRadius + 8f);
            var high = Mathf.SmoothStep(0, 1, Mathf.InverseLerp(12f, 100f, Clearance));
            Shader.SetGlobalVector(AerialId, new Vector4(viewRadius, high, Clearance, 0));
        }

        float DistanceToTile(Vector2Int key)
        {
            var x = Mathf.Max(0, Mathf.Abs(playerXZ.x - (key.x + .5f) * Size) - Size * .5f);
            var z = Mathf.Max(0, Mathf.Abs(playerXZ.y - (key.y + .5f) * Size) - Size * .5f);
            return Mathf.Sqrt(x * x + z * z);
        }

        public Vector2Int? Next()
        {
            Vector2Int? next = null;
            var best = float.PositiveInfinity;
            foreach (var coord in active)
            {
                if (loaded.ContainsKey(coord) || (building != null && coord == buildingCoord)) continue;
                if (coord == center) return center;
                var distance = DistanceToTile(coord);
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
            var tile = PrepareTile(chunk, coord);
            tile.BuildGround();
            FinishTile(coord, tile);
            if (!Application.isPlaying)
                while (waterQueue.Count > 0) PumpWater();
            return tile.Root;
        }

        public bool IsBuilding => building != null;

        public void BeginAdd(JToken chunk)
        {
            var coord = Coord(chunk["coord"]);
            if (!active.Contains(coord) || loaded.ContainsKey(coord)) return;
            if (building != null) throw new InvalidOperationException("区块碰撞仍在准备");
            building = PrepareTile(chunk, coord);
            buildingCoord = coord;
            buildingDiscarded = false;
            building.BuildGround(bindCollider: false);
            var meshId = building.GroundId;
            var options = building.CookingOptions;
            baking = Task.Run(() => Physics.BakeMesh(meshId, false, options));
        }

        public void Pump()
        {
            if (building != null && baking.IsCompleted)
            {
                baking.GetAwaiter().GetResult();
                if (buildingDiscarded || !active.Contains(buildingCoord))
                {
                    pool.Push(building);
                }
                else
                {
                    building.BindGround();
                    FinishTile(buildingCoord, building);
                }
                building = null;
                baking = null;
                return;
            }
            PumpWater();
        }

        Tile PrepareTile(JToken chunk, Vector2Int coord)
        {
            var tile = pool.Count > 0 ? pool.Pop() : new Tile(parent, groundMaterial, waterMaterial, grassMaterial);
            tile.Water.Clear();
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
            // 港口水面和栈道是地标网格，基础水深无法反映其占地。
            Rect? harbor = null;
            if (chunk["landmarks"] is JArray sites)
                foreach (var site in sites)
                    if (site.Value<string>("id") == S5HarborGround.Id && site["bounds_xz"] is JArray bounds)
                        harbor = Rect.MinMaxRect(bounds[0].Value<float>(), bounds[1].Value<float>(),
                            bounds[2].Value<float>(), bounds[3].Value<float>());
            tile.BuildGrass(coord, harbor);
            return tile;
        }

        void FinishTile(Vector2Int coord, Tile tile)
        {
            loaded.Add(coord, tile);
            tile.ShowGrass(Mathf.Abs(coord.x - center.x) <= 1 && Mathf.Abs(coord.y - center.y) <= 1);
            QueueWater(coord);
            foreach (var offset in Neighbors)
                QueueWater(coord + offset);
            tile.Root.SetActive(true);
        }

        void QueueWater(Vector2Int coord)
        {
            if (loaded.ContainsKey(coord) && dirtyWater.Add(coord))
                waterQueue.Enqueue(coord);
        }

        void PumpWater()
        {
            while (waterQueue.Count > 0)
            {
                var coord = waterQueue.Dequeue();
                if (!dirtyWater.Remove(coord) || !loaded.TryGetValue(coord, out var tile)) continue;
                BuildWater(coord, tile);
                return;
            }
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
            QueueWater(coord);
            foreach (var offset in Neighbors)
                QueueWater(coord + offset);
        }

        void BuildWater(Vector2Int coord, Tile tile)
        {
            tile.Water.Clear();
            var hasWater = false;
            foreach (var depth in tile.Depth)
                if (depth >= .025f) { hasWater = true; break; }
            if (!hasWater) return;

            var coarseDepth = new float[Vertices * Vertices];
            var coarseFlow = new Vector2[coarseDepth.Length];
            var coarseFrost = new float[coarseDepth.Length];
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
                coarseDepth[index] = depth;
                coarseFlow[index] = speed;
                coarseFrost[index] = frozen;
            }

            const int fine = Cells * 2, width = fine + 1;
            var positions = new Vector3[width * width];
            var flow = new Vector2[positions.Length];
            var frost = new Vector2[positions.Length];
            var triangles = new List<int>();
            for (var row = 0; row < width; row++)
            for (var col = 0; col < width; col++)
            {
                var x = Mathf.Min(Cells - 1, col / 2);
                var z = Mathf.Min(Cells - 1, row / 2);
                var u = col * .5f - x;
                var v = row * .5f - z;
                var a = z * Vertices + x;
                var b = a + Vertices;
                var depth = Mathf.Lerp(Mathf.Lerp(coarseDepth[a], coarseDepth[a + 1], u),
                    Mathf.Lerp(coarseDepth[b], coarseDepth[b + 1], u), v);
                var ground = Mathf.Lerp(Mathf.Lerp(tile.Height[a], tile.Height[a + 1], u),
                    Mathf.Lerp(tile.Height[b], tile.Height[b + 1], u), v);
                var index = row * width + col;
                positions[index] = new Vector3(col * Size / fine, ground + depth + .012f, -row * Size / fine);
                flow[index] = Vector2.Lerp(Vector2.Lerp(coarseFlow[a], coarseFlow[a + 1], u),
                    Vector2.Lerp(coarseFlow[b], coarseFlow[b + 1], u), v);
                frost[index] = new Vector2(Mathf.Lerp(Mathf.Lerp(coarseFrost[a], coarseFrost[a + 1], u),
                    Mathf.Lerp(coarseFrost[b], coarseFrost[b + 1], u), v), depth);
            }
            for (var row = 0; row < fine; row++)
            for (var col = 0; col < fine; col++)
            {
                var index = row * width + col;
                if (Mathf.Max(Mathf.Max(frost[index].y, frost[index + 1].y),
                    Mathf.Max(frost[index + width].y, frost[index + width + 1].y)) > .015f)
                    Face(triangles, index, width);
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
            if (building != null)
            {
                baking.GetAwaiter().GetResult();
                building.Dispose();
            }
            loaded.Clear();
            pool.Clear();
            if (Application.isPlaying) Shader.SetGlobalVector(AerialId, Vector4.zero);
        }

        sealed class Tile : IDisposable
        {
            public readonly GameObject Root;
            public readonly Mesh Water;
            public float[] Height, Depth, Ice;
            public Vector2[] Flow;
            readonly Mesh ground;
            readonly Mesh grass;
            readonly GameObject grassObject;
            readonly MeshCollider collider;
            public EntityId GroundId => ground.GetEntityId();
            public MeshColliderCookingOptions CookingOptions => collider.cookingOptions;
            readonly Color[] coarseColors = new Color[Vertices * Vertices];
            static readonly Color[] Biomes =
            {
                new(.33f, .41f, .27f), new(.36f, .39f, .33f), new(.51f, .46f, .33f),
            };
            // 与 M2 世界返回的群系列顺序一致。
            static readonly Color[] CultivationBiomes =
            {
                new(.28f, .38f, .24f), new(.49f, .40f, .29f), new(.24f, .34f, .27f), new(.43f, .38f, .34f),
                new(.30f, .42f, .43f), new(.50f, .50f, .43f), new(.48f, .56f, .60f), new(.32f, .31f, .35f),
            };

            public Tile(Transform parent, Material groundMaterial, Material waterMaterial, Material grassMaterial)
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
                if (grassMaterial)
                {
                    grassObject = new GameObject("Meadow detail");
                    grassObject.transform.SetParent(Root.transform, false);
                    grass = MakeMesh(grassObject, grassMaterial, "Meadow detail");
                    grassObject.GetComponent<MeshRenderer>().shadowCastingMode = ShadowCastingMode.Off;
                }
            }

            public void ShowGrass(bool visible)
            {
                if (grassObject && grassObject.activeSelf != visible) grassObject.SetActive(visible);
            }

            public void BuildGrass(Vector2Int coord, Rect? harbor)
            {
                if (!grass) return;
                var vertices = new List<Vector3>(10000);
                var colors = new List<Color>(10000);
                var random = new System.Random(unchecked(coord.x * 73856093 ^ coord.y * 19349663 ^ 1987));
                for (var row = 0; row < Cells; row++)
                for (var col = 0; col < Cells; col++)
                {
                    if (Depth[row * Cells + col] > .035f) continue;
                    if (harbor.HasValue && harbor.Value.Overlaps(new Rect(coord.x * Size + col * 4,
                        coord.y * Size + row * 4, 4, 4))) continue;
                    var a = row * Vertices + col;
                    var b = a + Vertices;
                    for (var patch = 0; patch < 2; patch++)
                    {
                        float u = (float)random.NextDouble(), v = (float)random.NextDouble();
                        var y = Mathf.Lerp(Mathf.Lerp(Height[a], Height[a + 1], u),
                            Mathf.Lerp(Height[b], Height[b + 1], u), v);
                        var root = new Vector3((col + u) * 4, y, -(row + v) * 4);
                        var shade = Color.Lerp(new Color(.16f,.23f,.085f), new Color(.36f,.47f,.18f),
                            (float)random.NextDouble());
                        for (var blade = 0; blade < 3; blade++)
                        {
                            var angle = (float)random.NextDouble() * Mathf.PI * 2;
                            var side = new Vector3(Mathf.Cos(angle), 0, Mathf.Sin(angle)) * .045f;
                            var offset = side * (blade - 1) * 2;
                            var length = .12f + (float)random.NextDouble() * .27f;
                            vertices.Add(root + offset - side);
                            vertices.Add(root + offset + side);
                            vertices.Add(root + offset + Vector3.up * length + side * 1.4f);
                            colors.Add(shade * .7f);
                            colors.Add(shade * .7f);
                            colors.Add(shade * 1.32f);
                        }
                    }
                }
                var triangles = new int[vertices.Count];
                for (var index = 0; index < triangles.Length; index++) triangles[index] = index;
                grass.Clear();
                grass.SetVertices(vertices);
                grass.SetColors(colors);
                grass.triangles = triangles;
                grass.RecalculateBounds();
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
                var palette = ((JArray)weights[0][0]).Count switch
                {
                    3 => Biomes,
                    8 => CultivationBiomes,
                    _ => throw new InvalidOperationException("群系权重列数无效"),
                };
                for (var row = 0; row < Vertices; row++)
                for (var col = 0; col < Vertices; col++)
                {
                    var values = weights[row][col];
                    var blend = Color.clear;
                    for (var index = 0; index < palette.Length; index++)
                        blend += palette[index] * values[index].Value<float>();
                    coarseColors[row * Vertices + col] = blend;
                }
            }

            public void BuildGround()
                => BuildGround(bindCollider: true);

            public void BuildGround(bool bindCollider)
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
                if (bindCollider) BindGround();
            }

            public void BindGround() => collider.sharedMesh = ground;

            public void Dispose()
            {
                Release(Root);
                Release(ground);
                Release(Water);
                if (grass) Release(grass);
            }
        }
    }
}

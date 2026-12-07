using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class S4BreakageLab
{
    const string Root = "Assets/S4Generated";
    const string ScenePath = Root + "/BreakageLab.unity";
    static readonly string[] StateNames = { "intact", "burning", "fractured", "burning_fractured" };
    static readonly float[] Thresholds = { .60f, .32f, .06f };
    static readonly Dictionary<string, Mesh> CollisionAssets = new();

    sealed class Part
    {
        public Mesh mesh;
        public Material[] materials;
        public Vector3 position;
        public Quaternion rotation;
        public Vector3 scale;
    }

    sealed class Source
    {
        public string kind;
        public Dictionary<string, Part[]>[][] shapes;
        public string[] fragments;
        public Dictionary<string, Part[]> collision;
    }

    public static void Build()
    {
        var arguments = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(arguments, "-s4Player");
        if (index < 0 || index + 1 >= arguments.Length)
            throw new InvalidOperationException("缺少 -s4Player 输出路径。");
        var path = arguments[index + 1];
        var scene = MakeScene();
        if (!EditorSceneManager.SaveScene(scene, ScenePath))
            throw new InvalidOperationException("无法保存 S4 验收场。");
        PlayerSettings.productName = "S4BreakageLab";
        PlayerSettings.runInBackground = true;
        PlayerSettings.defaultScreenWidth = 1088;
        PlayerSettings.defaultScreenHeight = 650;
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { ScenePath },
            locationPathName = path,
            target = BuildTarget.StandaloneOSX,
            options = BuildOptions.Development
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"S4 验收程序构建失败 {build.summary.result}。");
    }

    static UnityEngine.SceneManagement.Scene MakeScene()
    {
        Directory.CreateDirectory(Root + "/Generated");
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        if (!pipeline)
            throw new InvalidOperationException("S4 验收场缺少 URP 渲染资源。");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;

        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        CollisionAssets.Clear();
        var sources = new[] { "rock", "pine", "shed", "pillar" }
            .Where(kind => Directory.Exists(Root + "/Imports/" + kind))
            .Select(ReadSource).ToArray();
        if (sources.Length == 0)
            throw new InvalidOperationException("S4 验收场没有导入四态样件。");
        var flame = CreateMaterial("Flame", "WorldModel/S4Flame", Color.white);
        var groundMaterial = CreateMaterial("Ground", "Universal Render Pipeline/Lit", new Color(.23f, .21f, .18f));
        var diagnostic = CreateMaterial("LodDiagnostic", "Universal Render Pipeline/Unlit", Color.white);
        var flameQuad = FlameQuad();

        var ground = GameObject.CreatePrimitive(PrimitiveType.Cube);
        ground.name = "Ground";
        ground.transform.position = new Vector3(3, -.2f, 6f);
        ground.transform.localScale = new Vector3(150f, .4f, 120f);
        ground.GetComponent<Renderer>().sharedMaterial = groundMaterial;

        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.50f, .54f, .60f);
        AddLight("Sun", new Vector3(42, -34, 0), new Color(1f, .92f, .73f), 1.55f, true);
        AddLight("Sky fill", new Vector3(32, 145, 0), new Color(.69f, .81f, 1f), .64f, false);

        var cam = new GameObject("MainCamera").AddComponent<Camera>();
        cam.gameObject.tag = "MainCamera";
        cam.clearFlags = CameraClearFlags.SolidColor;
        cam.backgroundColor = new Color(.14f, .19f, .23f);
        cam.orthographic = true;
        cam.nearClipPlane = .06f;
        cam.farClipPlane = 120f;
        cam.transform.position = new Vector3(3, 6, -11);
        cam.transform.rotation = Quaternion.Euler(23, -5, 0);
        var lab = new GameObject("S4 四态验收").AddComponent<S4BreakageProbe>();
        lab.cameraRig = cam;
        lab.diagnosticMaterial = diagnostic;
        lab.floor = ground.GetComponent<Collider>();
        lab.inputManifestSignature = AssetDatabase.LoadAssetAtPath<TextAsset>(Root + "/InputManifest.sha256.txt");
        if (!lab.inputManifestSignature)
            throw new InvalidOperationException("S4 验收场没有输入指纹。");
        lab.tests = sources.Select((source, index) => PlaceLane(source, index * 17f, flame, flameQuad)).ToArray();
        return scene;
    }

    static S4BreakageProbe.TestLane PlaceLane(Source source, float z, Material flame, Mesh quad)
    {
        var gap = source.kind switch { "pine" => 4.5f, "shed" => 5.2f, "pillar" => 3.4f, _ => 4.1f };
        return new S4BreakageProbe.TestLane
        {
            asset = source.kind,
            intact = MakeBreakable(source, "dry", new Vector3(-4, 0, z + 6), flame, quad),
            source = MakeBreakable(source, "source", new Vector3(0, 0, z), flame, quad),
            neighbor = MakeBreakable(source, "neighbor", new Vector3(gap, 0, z), flame, quad)
        };
    }

    static void AddLight(string name, Vector3 rotation, Color color, float intensity, bool shadows)
    {
        var light = new GameObject(name).AddComponent<Light>();
        light.type = LightType.Directional;
        light.transform.rotation = Quaternion.Euler(rotation);
        light.color = color;
        light.intensity = intensity;
        light.shadows = shadows ? LightShadows.Soft : LightShadows.None;
    }

    static Material CreateMaterial(string name, string shader, Color tint)
    {
        var program = Shader.Find(shader);
        if (!program)
            throw new InvalidOperationException($"找不到材质着色器 {shader}。");
        var material = new Material(program) { name = name };
        if (material.HasProperty("_BaseColor"))
            material.SetColor("_BaseColor", tint);
        AssetDatabase.CreateAsset(material, $"{Root}/Generated/{name}.mat");
        return material;
    }

    static Mesh FlameQuad()
    {
        var mesh = new Mesh { name = "Flame billboard" };
        mesh.vertices = new []
        {
            new Vector3(-.5f, 0, 0), new Vector3(.5f, 0, 0),
            new Vector3(-.5f, 1, 0), new Vector3(.5f, 1, 0)
        };
        mesh.uv = new [] { Vector2.zero, Vector2.right, Vector2.up, Vector2.one };
        mesh.triangles = new [] { 0, 2, 1, 2, 3, 1 };
        mesh.bounds = new Bounds(Vector3.up * .4f, new Vector3(2, 1.4f, 2));
        AssetDatabase.CreateAsset(mesh, $"{Root}/Generated/FlameQuad.asset");
        return mesh;
    }

    static Source ReadSource(string kind)
    {
        var meshPrefix = kind switch
        {
            "pine" => "Pine",
            "shed" => "Shed",
            "pillar" => "Pillar",
            _ => "Rock"
        };
        var intact = meshPrefix + "Intact";
        var fragments = meshPrefix + "Fragment";
        var shapes = StateNames.Select((state, index) =>
            Enumerable.Range(0, 3).Select(level =>
                ReadParts($"{Root}/Imports/{kind}/LOD{level}/{state}.glb",
                    node => node.StartsWith(fragments, StringComparison.Ordinal), index < 2 ? intact : null)).ToArray()
            ).ToArray();
        var fragmentNames = shapes[2][0].Keys.OrderBy(name => name).ToArray();
        if (fragmentNames.Length == 0)
            throw new InvalidOperationException($"{kind} 没有可分离的碎块。");
        for (var state = 0; state < StateNames.Length; state++)
        {
            var names = state < 2 ? new[] { intact } : fragmentNames;
            var previousCount = int.MaxValue;
            for (var level = 0; level < 3; level++)
            {
                var model = shapes[state][level];
                if (!names.SequenceEqual(model.Keys.OrderBy(name => name)))
                    throw new InvalidOperationException($"{kind}/{StateNames[state]}/LOD{level} 节点名称不一致。");
                var triangles = model.Values.SelectMany(parts => parts).Sum(part => Triangles(part.mesh));
                if (triangles <= 0 || triangles >= previousCount)
                    throw new InvalidOperationException($"{kind}/{StateNames[state]} 面数没有逐档降低。");
                previousCount = triangles;
            }
        }
        var collisionPath = $"{Root}/Imports/{kind}/collision.glb";
        var collision = File.Exists(collisionPath) ? ReadParts(collisionPath,
            node => node == intact || node.StartsWith(fragments, StringComparison.Ordinal)) : new();
        if (collision.Count > 0 && !collision.Keys.OrderBy(name => name).SequenceEqual(fragmentNames.Append(intact).OrderBy(name => name)))
            throw new InvalidOperationException($"{kind} 碰撞节点无法与外观节点一一对应。");
        return new Source { kind = kind, shapes = shapes, fragments = fragmentNames, collision = collision };
    }

    static int Triangles(Mesh mesh) => Enumerable.Range(0, mesh.subMeshCount)
        .Where(index => mesh.GetTopology(index) == MeshTopology.Triangles)
        .Sum(index => (int)mesh.GetIndexCount(index) / 3);

    static Dictionary<string, Part[]> ReadParts(string path, Func<string, bool> matches, string singleNode = null)
    {
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (!prefab)
            throw new InvalidOperationException($"Unity 未能导入 {path}。");
        var instance = UnityEngine.Object.Instantiate(prefab);
        try
        {
            var groups = new Dictionary<string, List<Part>>();
            foreach (var mesh in instance.GetComponentsInChildren<MeshFilter>(true))
            {
                if (!mesh.sharedMesh || !mesh.TryGetComponent<MeshRenderer>(out var renderer))
                    continue;
                var key = singleNode;
                if (key == null)
                {
                    var node = mesh.transform;
                    while (node && !matches(node.name))
                        node = node.parent;
                    if (!node)
                        throw new InvalidOperationException($"{path} 的网格 {mesh.name} 没有匹配的状态节点。");
                    key = node.name;
                }
                if (!groups.TryGetValue(key, out var items))
                    groups[key] = items = new List<Part>();
                items.Add(new Part
                {
                    mesh = mesh.sharedMesh,
                    materials = renderer.sharedMaterials,
                    position = mesh.transform.position,
                    rotation = mesh.transform.rotation,
                    scale = mesh.transform.lossyScale
                });
            }
            return groups.ToDictionary(pair => pair.Key, pair => pair.Value.ToArray());
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(instance);
        }
    }

    static S4Breakable MakeBreakable(Source source, string role, Vector3 location, Material flame, Mesh quad)
    {
        var name = $"{source.kind}-{role}";
        var entity = new GameObject(name);
        entity.transform.position = location;
        var whole = source.shapes[0][0].Single().Key;
        var intact = MakeLod("Intact", entity.transform, source.shapes[0], whole, Vector3.zero);
        var burning = MakeLod("Burning", entity.transform, source.shapes[1], whole, Vector3.zero);
        var vertices = Points(source.shapes[0][0][whole], Vector3.zero);
        var bounds = MeasureBounds(vertices);
        var solid = source.kind == "pine" ? MakeTrunk(entity, vertices, bounds) :
            MakeMeshCollider(entity, vertices, whole, source, Vector3.zero, source.kind != "shed");
        var fireHeight = source.kind switch { "pine" => .22f, "shed" => .72f, "pillar" => .17f, _ => .55f };
        var fireShift = source.kind == "shed" ? new Vector3(.77f, 0, .4f) : Vector3.zero;
        var intactFire = MakeFlame(entity.transform, bounds, flame, quad, true, fireHeight, fireShift);

        var shards = new List<S4Breakable.DebrisPiece>();
        foreach (var node in source.fragments)
        {
            var pieces = source.shapes[2][0][node];
            var pivot = pieces[0].position;
            var normals = Points(pieces, pivot);
            var visibleBounds = MeasureBounds(normals);
            var shard = new GameObject(node);
            shard.transform.SetParent(entity.transform, false);
            shard.transform.localPosition = pivot;
            var body = shard.AddComponent<Rigidbody>();
            body.mass = Mathf.Max(.35f, visibleBounds.size.x * visibleBounds.size.y * visibleBounds.size.z * 5f);
            body.collisionDetectionMode = CollisionDetectionMode.ContinuousSpeculative;
            body.solverIterations = 12;
            body.solverVelocityIterations = 4;
            // 长断木和树冠的末端在同样转速下会跨过更长距离。
            body.maxAngularVelocity = Mathf.Clamp(2.5f / visibleBounds.extents.magnitude, .75f, 4f);
            body.interpolation = RigidbodyInterpolation.Interpolate;
            body.linearDamping = .36f;
            body.angularDamping = .6f;
            var collider = MakeMeshCollider(shard, normals, node, source, pivot);
            collider.contactOffset = .035f;
            shards.Add(new S4Breakable.DebrisPiece
            {
                body = body,
                collider = collider,
                intactLod = MakeLod("Fractured", shard.transform, source.shapes[2], node, pivot),
                burningLod = MakeLod("Burning fractured", shard.transform, source.shapes[3], node, pivot),
                flame = MakeFlame(shard.transform, visibleBounds, flame, quad, false)
            });
        }
        var component = entity.AddComponent<S4Breakable>();
        component.Configure(solid, intact, burning, intactFire, shards.ToArray(),
            source.kind is "pine" or "shed" ? 1.02f : .86f);
        return component;
    }

    static LODGroup MakeLod(string name, Transform parent, Dictionary<string, Part[]>[] levels,
        string node, Vector3 pivot)
    {
        var visual = new GameObject(name);
        visual.transform.SetParent(parent, false);
        var lods = new LOD[levels.Length];
        for (var level = 0; level < levels.Length; level++)
        {
            var renderers = new List<Renderer>();
            foreach (var part in levels[level][node])
            {
                var leaf = new GameObject($"LOD{level}-{renderers.Count + 1}");
                leaf.transform.SetParent(visual.transform, false);
                leaf.transform.localPosition = part.position - pivot;
                leaf.transform.localRotation = part.rotation;
                leaf.transform.localScale = part.scale;
                leaf.AddComponent<MeshFilter>().sharedMesh = part.mesh;
                var renderer = leaf.AddComponent<MeshRenderer>();
                renderer.sharedMaterials = part.materials;
                renderers.Add(renderer);
            }
            lods[level] = new LOD(Thresholds[level], renderers.ToArray());
        }
        var group = visual.AddComponent<LODGroup>();
        group.SetLODs(lods);
        group.RecalculateBounds();
        return group;
    }

    static Vector3[] Points(Part[] parts, Vector3 pivot) => parts.SelectMany(part =>
    {
        var matrix = Matrix4x4.TRS(part.position - pivot, part.rotation, part.scale);
        return part.mesh.vertices.Select(matrix.MultiplyPoint3x4);
    }).ToArray();

    static Bounds MeasureBounds(Vector3[] points)
    {
        var bounds = new Bounds(points[0], Vector3.zero);
        foreach (var point in points)
            bounds.Encapsulate(point);
        return bounds;
    }

    static Collider MakeTrunk(GameObject entity, Vector3[] points, Bounds total)
    {
        var low = total.min.y + total.size.y * .12f;
        var high = total.min.y + total.size.y * .30f;
        var band = points.Where(point => point.y >= low && point.y <= high).ToArray();
        var baseBounds = band.Length > 0 ? MeasureBounds(band) : total;
        var collider = entity.AddComponent<CapsuleCollider>();
        collider.radius = Mathf.Clamp(Mathf.Min(baseBounds.extents.x, baseBounds.extents.z), .10f, .58f);
        collider.height = Mathf.Max(total.size.y * .67f, collider.radius * 2f);
        collider.center = new Vector3(baseBounds.center.x, total.min.y + collider.height / 2f, baseBounds.center.z);
        return collider;
    }

    static MeshCollider MakeMeshCollider(GameObject entity, Vector3[] vertices, string node, Source source,
        Vector3 pivot, bool convex = true)
    {
        if (!CollisionAssets.TryGetValue(node, out var hull))
        {
            if (source.collision.TryGetValue(node, out var proxy))
                hull = ImportCollisionProxy(proxy, pivot);
            else if (convex)
                hull = CreateSupportMesh(vertices);
            else
                throw new InvalidOperationException($"{node} 缺少闭合的建筑静态碰撞网格。");
            hull.name = node + " collision";
            AssetDatabase.CreateAsset(hull, $"{Root}/Generated/{node}-collision.asset");
            CollisionAssets[node] = hull;
        }
        var collider = entity.AddComponent<MeshCollider>();
        collider.convex = convex;
        collider.sharedMesh = hull;
        return collider;
    }

    static Mesh ImportCollisionProxy(Part[] parts, Vector3 pivot)
    {
        var vertices = new List<Vector3>();
        var indices = new List<int>();
        foreach (var part in parts)
        {
            var offset = vertices.Count;
            vertices.AddRange(Points(new[] { part }, pivot));
            indices.AddRange(part.mesh.triangles.Select(index => index + offset));
        }
        return new Mesh { vertices = vertices.ToArray(), triangles = indices.ToArray() };
    }

    static Mesh CreateSupportMesh(Vector3[] vertices)
    {
        var support = new HashSet<Vector3>();
        const int samples = 62;
        for (var index = 0; index < samples; index++)
        {
            var y = 1f - (index + .5f) / samples * 2f;
            var radius = Mathf.Sqrt(1f - y * y);
            var angle = index * 2.399963f;
            var direction = new Vector3(Mathf.Cos(angle) * radius, y, Mathf.Sin(angle) * radius);
            support.Add(Furthest(vertices, direction));
        }
        foreach (var axis in new[] { Vector3.right, Vector3.up, Vector3.forward })
        {
            support.Add(Furthest(vertices, axis));
            support.Add(Furthest(vertices, -axis));
        }
        if (support.Count < 4)
            throw new InvalidOperationException("该网格无法生成碰撞凸体。");
        var hullVertices = support.ToArray();
        var indices = new int[(hullVertices.Length - 2) * 3];
        for (var i = 0; i < hullVertices.Length - 2; i++)
        {
            indices[i * 3 + 1] = i + 1;
            indices[i * 3 + 2] = i + 2;
        }
        return new Mesh { vertices = hullVertices, triangles = indices };
    }

    static Vector3 Furthest(Vector3[] points, Vector3 direction)
    {
        var winner = points[0];
        var best = Vector3.Dot(winner, direction);
        foreach (var point in points)
        {
            var projection = Vector3.Dot(point, direction);
            if (projection > best)
            {
                best = projection;
                winner = point;
            }
        }
        return winner;
    }

    static GameObject MakeFlame(Transform parent, Bounds bounds, Material material, Mesh quad, bool intact,
        float height = .55f, Vector3 shift = default)
    {
        var root = new GameObject("Fire");
        root.transform.SetParent(parent, false);
        var center = bounds.center;
        center.y = bounds.min.y + bounds.size.y * height;
        root.transform.localPosition = center + shift + Vector3.back * Mathf.Min(bounds.extents.z * .26f, .38f);
        var scale = Mathf.Clamp(bounds.size.magnitude * (intact ? .39f : .27f), .42f, 1.55f);
        for (var i = 0; i < (intact ? 3 : 2); i++)
        {
            var tongue = new GameObject($"Flame {i + 1}");
            tongue.transform.SetParent(root.transform, false);
            tongue.transform.localPosition = new Vector3((i - .75f) * scale * .34f, i * scale * .07f, i * scale * .16f);
            tongue.transform.localScale = new Vector3(scale * (.72f + i * .09f), scale * (1.35f - i * .16f), 1);
            tongue.AddComponent<MeshFilter>().sharedMesh = quad;
            var renderer = tongue.AddComponent<MeshRenderer>();
            renderer.sharedMaterial = material;
            renderer.shadowCastingMode = ShadowCastingMode.Off;
            renderer.receiveShadows = false;
        }
        return root;
    }
}

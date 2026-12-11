using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static partial class S4LandmarkLab
{
    const int CombinedColumns = 7;
    const int CombinedRows = 3;
    const float CombinedTileX = 76f;
    const float CombinedTileZ = 92f;
    const float CombinedRoadZ = 43f;
    const string TransportId = "outer-sea-transport-hall-ep121";

    static readonly string[] CombinedOrder =
    {
        "pine-valley", "yue-town", "tainan-market", "yan-fortress-route", "hundred-herb-garden",
        "yellow-maple-terrace", "shenshou-valley",
        "forbidden-swamp", "bloody-forbidden-ring", "ancient-battlefield", "luoyun-breakthrough",
        "huanglong-defense", "ice-fire-palace", "nether-wastes",
        "star-sea", "coastal-mountain-port", "celestial-city-watergate", "holy-mountain",
        "celestial-sacred-mountain", "ice-fire-trial", "xutian-inner-hall", "spirit-abyss"
    };

    static void CreateCombined(Inputs inputs, Camera camera, S4LandmarkCamera avoid,
        CharacterController actor, Light daylight, TextAsset fingerprint)
    {
        var entries = inputs.biomes.ToDictionary(entry => entry.id);
        if (entries.Count != CombinedOrder.Length + 1 || CombinedOrder.Any(id => !entries.ContainsKey(id))
            || !entries.ContainsKey(TransportId))
            throw new InvalidOperationException("合体场需要八群系和十五处地标的完整输入。");

        var combined = new GameObject("S4 Connected World").AddComponent<S4LandmarkCombined>();
        combined.cameraView = camera;
        combined.followCamera = avoid;
        combined.actor = actor;
        combined.cloudDeck = new GameObject("Clouds over the connected world");
        combined.cloudDeck.transform.SetParent(combined.transform, false);
        PutCloud(combined.cloudDeck.transform, 59f);
        PutCloud(combined.cloudDeck.transform, 72f);
        if (inputs.hanLiDisplay is { bones: > 0 })
            combined.hanLiDisplay = CreateHanLiDisplay(actor.transform, inputs.hanLiDisplay);
        if (inputs.hanLiSwordFlight is { sword: { Length: > 0 } })
            BindHanLiSwordFlight(combined, inputs.hanLiSwordFlight);
        if (inputs.spiritPouch is { Length: > 0 })
            combined.spiritPouch = CreateSpiritPouch(inputs.spiritPouch, combined.hanLiDisplay, combined.transform);
        combined.inputsSha = fingerprint;
        combined.coverageShader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkCoverage.shader");
        if (!combined.coverageShader)
            throw new InvalidOperationException("缺少合体场屏幕覆盖验收着色器。");

        var links = new GameObject("Inter-tile terrain and roads").transform;
        links.SetParent(combined.transform, false);
        if (inputs.tiannanTransition is { renderers: > 0 })
        {
            combined.tiannanTransition = LoadTransition("tiannan-pine-yue-edge", inputs.tiannanTransition, combined.transform);
            combined.transitionSha256 = inputs.tiannanTransition.sha256;
        }
        if (inputs.forbiddenTransition is { renderers: > 0 })
        {
            combined.forbiddenTransition = LoadTransition("tiannan-pine-forbidden-edge", inputs.forbiddenTransition, combined.transform);
            combined.forbiddenTransitionSha256 = inputs.forbiddenTransition.sha256;
            combined.forbiddenTransitionRoute = inputs.forbiddenTransition.route;
        }
        if (inputs.starSeaTransition is { renderers: > 0 })
        {
            combined.starSeaTransition = LoadTransition("xinghai-star-sea-kuixing-port-edge", inputs.starSeaTransition, combined.transform);
            combined.starSeaTransitionSha256 = inputs.starSeaTransition.sha256;
            combined.starSeaTransitionRoute = inputs.starSeaTransition.route;
        }
        if (inputs.cityGateTransition is { renderers: > 0 } cityGate)
        {
            if (!combined.starSeaTransition || cityGate.precedingSha256 != combined.starSeaTransitionSha256
                || cityGate.route is not { Length: 6 } || cityGate.routeToSacred is not { Length: 7 }
                || cityGate.views is not { Length: 3 } || string.IsNullOrEmpty(cityGate.scope))
                throw new InvalidOperationException("水门与圣山脚过渡需要匹配的星海北岸、两段步行路线和三对机位。");
            combined.cityGateTransition = LoadTransition("xinghai-kuixing-watergate-sacred-shore", cityGate, combined.transform);
            combined.cityGateTransitionSha256 = cityGate.sha256;
            combined.cityGateScope = cityGate.scope;
            combined.cityGateRoute = cityGate.route;
            combined.cityGateSacredRoute = cityGate.routeToSacred;
            combined.cityGateViews = cityGate.views;
        }
        var soil = Surface("Inter-tile soil", new Color(.22f, .25f, .22f));
        var road = Surface("Inter-tile road", new Color(.34f, .31f, .24f));
        var stone = Surface("Inter-tile low wall", new Color(.32f, .34f, .34f));
        var lastX = CombinedColumns * CombinedTileX;
        const float west = -42f;
        const float outer = 54f;
        const float halfTile = 32f;
        var lastZ = -(CombinedRows - 1) * CombinedTileZ;
        void GroundStrip(string name, float xMin, float xMax, float zMin, float zMax)
        {
            Box(name, links, new Vector3((xMin + xMax) / 2f, -.45f, (zMin + zMax) / 2f),
                new Vector3(xMax - xMin, .6f, zMax - zMin), soil).layer = SolidLayer;
        }

        // 只填模块外的间隙，保留模块里的海湾、沼泽和原生低地。
        GroundStrip("North ground margin", -outer, lastX + outer, halfTile, outer);
        GroundStrip("South ground margin", -outer, lastX + outer, lastZ - outer, lastZ - halfTile);
        for (var row = 0; row < CombinedRows; row++)
        {
            var centerZ = -row * CombinedTileZ;
            var columns = row == CombinedRows - 1 ? CombinedColumns + 1 : CombinedColumns;
            if (row < CombinedRows - 1)
                GroundStrip($"Between rows {row + 1} and {row + 2}", -outer, lastX + outer,
                    centerZ - CombinedTileZ + halfTile, centerZ - halfTile);
            GroundStrip($"West ground margin {row + 1}", -outer, -halfTile, centerZ - halfTile, centerZ + halfTile);
            GroundStrip($"East ground margin {row + 1}", (columns - 1) * CombinedTileX + halfTile, lastX + outer,
                centerZ - halfTile, centerZ + halfTile);
            for (var column = 0; column < columns - 1; column++)
                GroundStrip($"Lateral ground link {row + 1}-{column + 1}", column * CombinedTileX + halfTile,
                    (column + 1) * CombinedTileX - halfTile, centerZ - halfTile, centerZ + halfTile);
        }
        // 每排道路在主地块边缘外。短支路从已经核过的北向路线进入每块地形。
        for (var row = 0; row < CombinedRows; row++)
        {
            var z = CombinedRoadZ - row * CombinedTileZ;
            Box($"Row {row + 1} road", links, new Vector3((west + lastX) / 2f, -.31f, z),
                new Vector3(lastX - west + 6f, .6f, 6f), road).layer = SolidLayer;
        }
        Box("West connector", links, new Vector3(west, -.32f, CombinedRoadZ + lastZ / 2f),
            new Vector3(6f, .6f, -lastZ + 5.95f), road).layer = SolidLayer;
        var tiles = new List<S4LandmarkCombined.Tile>();
        for (var index = 0; index < CombinedOrder.Length; index++)
        {
            var entry = entries[CombinedOrder[index]];
            var row = Mathf.Min(index / CombinedColumns, CombinedRows - 1);
            var column = index - row * CombinedColumns;
            var center = new Vector3(column * CombinedTileX, 0, -row * CombinedTileZ);
            var tileRoot = new GameObject(entry.id);
            tileRoot.transform.SetParent(combined.transform, false);
            tileRoot.transform.position = center;
            var detailed = true;
            switch (entry.id)
            {
                case "yan-fortress-route":
                    combined.fortress = CreateYanFortress(entry, camera, avoid, actor, daylight, fingerprint, tileRoot.transform);
                    break;
                case "luoyun-breakthrough":
                    combined.cave = CreateLuoyunBreakthrough(entry, camera, avoid, actor, daylight, fingerprint,
                        inputs.nascentSoul, tileRoot.transform);
                    break;
                case "huanglong-defense":
                    combined.defense = CreateHuanglongDefense(entry, camera, avoid, actor, daylight, fingerprint,
                        inputs.huanglingDing, inputs.tianlanAvatar, tileRoot.transform);
                    break;
                case "xutian-inner-hall":
                    combined.palace = CreateXutianPalace(entry, camera, avoid, actor, daylight, fingerprint, tileRoot.transform);
                    break;
                default:
                    detailed = false;
                    ImportSolidMeshes(Fixture(Load(entry.id), tileRoot.transform, Vector3.zero));
                    break;
            }
            var solid = tileRoot.GetComponentsInChildren<Collider>().Count(collider => collider.gameObject.layer == SolidLayer);
            var renderers = tileRoot.GetComponentsInChildren<MeshRenderer>().Count(renderer => renderer.enabled);
            if (solid == 0 || renderers == 0)
                throw new InvalidOperationException($"{entry.id} 缺少可见模型或实体网格。");
            var tileEdge = detailed ? 40f : halfTile;
            var boundary = center + Vector3.forward * tileEdge;
            var junction = center + Vector3.forward * CombinedRoadZ;
            var spur = Box($"Entrance {entry.id}", links, (boundary + junction) / 2f + Vector3.down * .32f,
                new Vector3(4.4f, .6f, CombinedRoadZ - tileEdge + .08f), road);
            spur.layer = SolidLayer;
            tiles.Add(new S4LandmarkCombined.Tile
            {
                id = entry.id, title = entry.title, kind = entry.kind, root = tileRoot,
                center = center, junction = junction, boundary = boundary,
                entrance = center + entry.routeUnity[1], solids = solid, renderers = renderers,
                detailedRoute = detailed ? entry.routeUnity.Select(point => center + point).ToArray() : null,
                flightRoute = entry.flightUnity?.Select(point => center + point).ToArray()
            });
        }
        var transportEntry = entries[TransportId];
        var transportRoot = new GameObject(TransportId);
        transportRoot.transform.SetParent(combined.transform, false);
        var transportCenter = new Vector3(6 * CombinedTileX, 0, 72f);
        transportRoot.transform.position = transportCenter;
        combined.transport = S4OuterSeaTransportBuild.CreateSite(transportRoot.transform, true);
        combined.transport.actor = actor;
        if (inputs.cryingSoul is { Length: > 0 })
            combined.cryingSoul = CreateCryingSoul(inputs.cryingSoul, combined.transport, inputs.cryingSoulHammer,
                combined.hanLiDisplay && inputs.cryingSoulHammer ? inputs.hanLiDisplay.hammerYaw : -48f);
        var transportJunction = new Vector3(transportCenter.x, 0, CombinedRoadZ);
        var transportSeam = transportCenter + Vector3.back * 18.15f;
        const float branchEndZ = 54.13f;
        Box("Road to outer sea transport hall", links,
            new Vector3(transportCenter.x, -.32f, (CombinedRoadZ + branchEndZ) / 2f),
            new Vector3(5.8f, .6f, branchEndZ - CombinedRoadZ), road).layer = SolidLayer;
        tiles.Add(new S4LandmarkCombined.Tile
        {
            id = TransportId, title = transportEntry.title, kind = transportEntry.kind, root = transportRoot,
            center = transportCenter, junction = transportJunction, boundary = transportSeam,
            entrance = combined.transport.hallStart.position, roadFacesSouth = true,
            solids = transportRoot.GetComponentsInChildren<Collider>().Count(collider => collider.gameObject.layer == SolidLayer),
            renderers = transportRoot.GetComponentsInChildren<MeshRenderer>().Count(renderer => renderer.enabled),
        });
        combined.tiles = tiles.ToArray();
        PlaceCoreCharacters(combined, inputs.coreCharacters, inputs.coreMotions);
        if (inputs.crowdSample is { triangles: > 0 })
            PlaceCrowdSample(combined, inputs.crowdSample, tiles.Single(tile => tile.id == "yellow-maple-terrace"));
        ValidateCharacterSpacing(combined);
        if (inputs.goldSwarm is { site: { Length: > 0 } })
            combined.goldSwarm = CreateGoldSwarm(inputs.goldSwarm, tiles.Single(tile => tile.id == inputs.goldSwarm.site));
        if (inputs.breakage)
            CreateBreakageSites(combined, links);
        combined.structuralRoot = links;
        combined.westRoad = west;
        combined.overviewTarget = new Vector3(lastX / 2f, 0, -45f);
        combined.overviewEye = new Vector3(lastX / 2f, 330f, 278f);
        var market = tiles.Single(tile => tile.id == "tainan-market");
        var wall = Box("Market road low wall", links, market.junction + new Vector3(0, 1.5f, 6f),
            new Vector3(6f, 3f, .7f), stone);
        wall.layer = SolidLayer;
        combined.testWall = wall.GetComponent<Collider>();
        camera.farClipPlane = 920f;
    }

    static void PlaceCrowdSample(S4LandmarkCombined combined, ModelInput input, S4LandmarkCombined.Tile tile)
    {
        using var digest = SHA256.Create();
        var sha = BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes($"{Root}/Imports/{input.model}.glb")))
            .Replace("-", "").ToLowerInvariant();
        if (sha != input.sha256)
            throw new InvalidOperationException("黄枫谷群演与独立 Metal 回执的模型指纹不一致。");

        var at = tile.junction + new Vector3(4.2f, 0, 2f);
        Physics.SyncTransforms();
        if (!Physics.Raycast(at + Vector3.up, Vector3.down, out var ground, 2f, 1 << SolidLayer))
            throw new InvalidOperationException("黄枫谷群演路旁站位缺少合体地图地面。");
        var sample = Fixture(Load(input.model), tile.root.transform, tile.root.transform.InverseTransformPoint(ground.point));
        sample.transform.rotation = Quaternion.Euler(0, 180, 0);
        combined.crowdSample = sample;
        combined.crowdSampleSha256 = sha;
        combined.crowdSampleTriangles = input.triangles;
    }

    static GameObject LoadTransition(string id, TransitionInput transition, Transform parent)
    {
        using var digest = SHA256.Create();
        var sha = BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes($"{Root}/Imports/{id}.glb")))
            .Replace("-", "").ToLowerInvariant();
        if (sha != transition.sha256)
            throw new InvalidOperationException($"{id} 与本地回执的模型指纹不一致。");
        var layer = Fixture(Load(id), parent, Vector3.zero);
        if (transition.renderers <= 0 || layer.GetComponentsInChildren<MeshRenderer>().Length != transition.renderers
            || layer.GetComponentInChildren<Collider>(true))
            throw new InvalidOperationException($"{id} 的渲染节点与碰撞隔离未通过。");
        return layer;
    }

    static S4LandmarkSpiritPouch CreateSpiritPouch(ModelInput[] inputs, S4LandmarkHanLiDisplay hero, Transform destination)
    {
        if (inputs.Length != 3 || !hero)
            throw new InvalidOperationException("灵兽袋需要韩立展示模型及道具三档。");
        var hips = hero.skin.bones.Single(bone => bone.name == "Hips");
        var mount = new GameObject("Han Li spirit pouch");
        mount.transform.SetPositionAndRotation(hips.position + hero.transform.rotation * new Vector3(-.222f, .075f, .12f),
            hero.transform.rotation);
        mount.transform.SetParent(hips, true);
        var group = mount.AddComponent<LODGroup>();
        var lods = new LOD[3];
        var sha256 = new string[3];
        var thresholds = new[] { .055f, .023f, .004f };
        Transform opening = null;
        for (var index = 0; index < inputs.Length; index++)
        {
            var input = inputs[index];
            var path = $"{Root}/Imports/{input.model}.glb";
            using var hash = SHA256.Create();
            var sha = BitConverter.ToString(hash.ComputeHash(File.ReadAllBytes(path))).Replace("-", "").ToLowerInvariant();
            var fixture = Fixture(Load(input.model), mount.transform, new Vector3(0, -.182f, .04f));
            var renderers = fixture.GetComponentsInChildren<MeshRenderer>();
            var triangles = fixture.GetComponentsInChildren<MeshFilter>().Sum(filter =>
                Enumerable.Range(0, filter.sharedMesh.subMeshCount).Sum(sub => (int)filter.sharedMesh.GetIndexCount(sub) / 3));
            if (sha != input.sha256 || triangles != input.triangles || renderers.Length == 0)
                throw new InvalidOperationException($"灵兽袋 LOD{index} 指纹或渲染网格不符。");
            sha256[index] = sha;
            lods[index] = new LOD(thresholds[index], renderers);
            if (index == 0)
                opening = fixture.GetComponentsInChildren<Transform>().Single(node => node.name == "PouchMouth");
        }
        group.SetLODs(lods);
        group.RecalculateBounds();

        var pet = Fixture(Load("crying-soul-LOD0"), mount.transform, Vector3.zero);
        pet.name = "Pouch familiar";
        pet.layer = SolidLayer;
        var shape = pet.AddComponent<CapsuleCollider>();
        shape.radius = .23f;
        shape.height = .55f;
        shape.center = Vector3.up * .29f;
        var release = mount.AddComponent<S4SpiritPouch>();
        release.Bind(opening);
        var trial = mount.AddComponent<S4LandmarkSpiritPouch>();
        trial.release = release;
        trial.opening = opening;
        trial.pet = pet;
        trial.shape = shape;
        trial.releasedParent = destination;
        trial.solidLayers = 1 << SolidLayer;
        trial.lodGroup = group;
        trial.sha256 = sha256;
        trial.ResetPocket();
        return trial;
    }

    static S4LandmarkHanLiDisplay CreateHanLiDisplay(Transform actor, HanLiDisplayInput input)
    {
        const string id = "luoyun-hanli";
        using var digest = SHA256.Create();
        var sha = BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes($"{Root}/Imports/{id}.glb")))
            .Replace("-", "").ToLowerInvariant();
        if (sha != input.sha256)
            throw new InvalidOperationException("韩立展示模型与交付清单指纹不一致。");
        var node = new GameObject("Han Li display direction");
        node.transform.SetParent(actor, false);
        var model = Fixture(Load(id), node.transform, Vector3.zero);
        model.name = "Han Li formal LOD0";
        var skin = model.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
        var triangles = Enumerable.Range(0, skin.sharedMesh.subMeshCount)
            .Sum(index => (int)skin.sharedMesh.GetIndexCount(index) / 3);
        if (skin.bones.Length != input.bones || triangles != input.triangles || model.GetComponentInChildren<Collider>())
            throw new InvalidOperationException("韩立展示模型的蒙皮、三角面或碰撞隔离未通过。");
        var foot = skin.bones.Single(bone => bone.name == "Right_Foot");
        var toe = skin.bones.Single(bone => bone.name == "Right_Toes");
        var rightLeg = skin.bones.Single(bone => bone.name == "Right_UpperLeg");
        var leftLeg = skin.bones.Single(bone => bone.name == "Left_UpperLeg");
        var forward = Vector3.Cross(Vector3.up, rightLeg.position - leftLeg.position).normalized;
        if (Vector3.Dot(toe.position - foot.position, forward) < 0)
            forward = -forward;
        model.transform.rotation = Quaternion.FromToRotation(forward, node.transform.forward) * model.transform.rotation;
        var baked = new Mesh();
        try
        {
            skin.BakeMesh(baked);
            var points = baked.vertices.Select(skin.transform.TransformPoint).ToArray();
            model.transform.position -= Vector3.up * (points.Min(point => point.y) - actor.position.y);
        }
        finally { UnityEngine.Object.DestroyImmediate(baked); }
        var display = node.AddComponent<S4LandmarkHanLiDisplay>();
        display.skin = skin;
        display.sha256 = sha;
        if (input.motions is { Length: > 0 })
            BindHanLiMotion(model, display, input.motions);
        return display;
    }

    static void CreateBreakageSites(S4LandmarkCombined combined, Transform links)
    {
        var assembly = new S4BreakageAssembly();
        var positions = new[]
        {
            (asset: "rock", tile: "pine-valley"),
            (asset: "pine", tile: "shenshou-valley"),
            (asset: "shed", tile: "yue-town"),
            (asset: "pillar", tile: "yellow-maple-terrace")
        };
        Physics.SyncTransforms();
        combined.breakageSites = positions.Select(site =>
        {
            var tile = combined.tiles.Single(tile => tile.id == site.tile);
            var center = tile.junction + new Vector3(10f, 0f, 7f);
            if (!Physics.Raycast(center + Vector3.up, Vector3.down, out var floor, 2f, 1 << SolidLayer)
                || !floor.collider.transform.IsChildOf(links))
                throw new InvalidOperationException($"四态件 {site.asset} 的路旁点缺少合体地图地面。");
            var root = new GameObject(site.asset + " roadside breakage").transform;
            root.SetParent(tile.root.transform, false);
            var lane = assembly.CreateLane(site.asset, floor.point, floor.point - Vector3.right * 10f,
                floor.collider, root, SolidLayer);
            return new S4LandmarkCombined.BreakageSite { tileId = site.tile, lane = lane, junction = tile.junction };
        }).ToArray();
    }

    static S4LandmarkCryingSoul CreateCryingSoul(CryingSoulInput[] inputs, S4OuterSeaTransportRoute transport, bool withHammer, float yaw)
    {
        if (inputs.Length != 3 || !inputs.Select(level => level.lod).SequenceEqual(new[] { 0, 1, 2 }))
            throw new InvalidOperationException("啼魂合体场需要按序的三档参战模型。");

        var node = new GameObject("Crying Soul encounter");
        node.transform.SetParent(transport.transform, false);
        var at = transport.arrivalExit.position + new Vector3(1.05f, 0, -.55f);
        Physics.SyncTransforms();
        if (!Physics.Raycast(at + Vector3.up, Vector3.down, out var ground, 2f, 1 << SolidLayer)
            || !ground.collider.transform.IsChildOf(transport.transform))
            throw new InvalidOperationException("啼魂出场点没有传送落脚区石面。");
        node.transform.SetPositionAndRotation(ground.point, Quaternion.Euler(0f, yaw, 0f));

        var soul = node.AddComponent<S4LandmarkCryingSoul>();
        soul.hammerEnabled = withHammer;
        soul.hammerVisitor = transport.actor;
        soul.lodGroup = node.AddComponent<LODGroup>();
        soul.lodEvidenceShader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/Scripts/S4LandmarkCryingSoulLodProof.shader");
        if (!soul.lodEvidenceShader)
            throw new InvalidOperationException("缺少啼魂自动切档验收着色器。");
        soul.levels = new S4LandmarkCryingSoul.Level[3];
        float[] thresholds = { .23f, .11f, .025f };
        var lods = new LOD[3];
        foreach (var input in inputs)
        {
            var path = $"{Root}/Imports/{input.model}.glb";
            using var digest = SHA256.Create();
            var sha = BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes(path))).Replace("-", "").ToLowerInvariant();
            if (sha != input.sha256)
                throw new InvalidOperationException($"啼魂 LOD{input.lod} 的导入文件指纹不符。");
            var model = (GameObject)PrefabUtility.InstantiatePrefab(Load(input.model), node.transform);
            var skin = model.GetComponentsInChildren<SkinnedMeshRenderer>(true).Single();
            var animator = model.GetComponentInChildren<Animator>(true) ?? model.AddComponent<Animator>();
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            animator.applyRootMotion = false;
            var clip = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                .Single(asset => asset.name == S4LandmarkCryingSoul.ClipName);
            var hips = skin.bones.Single(bone => bone.name == "Hips");
            var hand = skin.bones.Single(bone => bone.name == "Hand.R");
            var triangles = Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                .Sum(index => (int)skin.sharedMesh.GetIndexCount(index) / 3);
            if (skin.bones.Length != input.bones || input.bones != 23 || triangles != input.triangles
                || Mathf.Abs(clip.length - S4LandmarkCryingSoul.Duration) > .009f)
                throw new InvalidOperationException($"啼魂 LOD{input.lod} 的骨骼、面数或动作时长未通过导入复核。");
            skin.updateWhenOffscreen = true;
            var palm = hand.gameObject.AddComponent<SphereCollider>();
            palm.center = new Vector3(0, .015f, 0);
            palm.radius = .022f;
            palm.enabled = input.lod == 0;
            soul.levels[input.lod] = new S4LandmarkCryingSoul.Level
            {
                sha256 = sha, triangles = triangles, model = model, skin = skin, animator = animator,
                clip = clip, hips = hips, hand = hand, palm = palm
            };
            lods[input.lod] = new LOD(thresholds[input.lod], new Renderer[] { skin });
        }
        soul.lodGroup.SetLODs(lods);
        soul.lodGroup.RecalculateBounds();
        return soul;
    }
}

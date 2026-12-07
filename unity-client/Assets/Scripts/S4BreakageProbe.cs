using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

public sealed class S4BreakageProbe : MonoBehaviour
{
    [Serializable]
    public sealed class TestLane
    {
        public string asset = string.Empty;
        public S4Breakable intact;
        public S4Breakable source;
        public S4Breakable neighbor;
    }

    [Serializable]
    sealed class PieceLods
    {
        public string node;
        public int[] selected;
    }

    [Serializable]
    sealed class DebrisObservation
    {
        public string node;
        public Vector3 start;
        public Vector3 end;
        public float finalSpeed;
        public float finalBottom;
        public string[] contactObjects;
        public string[] isolatedContactObjects;
        public float isolatedFinalBottom;
    }

    [Serializable]
    sealed class Result
    {
        public string asset;
        public string intactColliderType;
        public int[] debrisColliderTriangles;
        public bool intactSolid;
        public bool scorchedSolid;
        public bool intactPassageClear;
        public bool scorchedPassageClear;
        public bool dryBreakKeepsFireOff;
        public bool targetedFragmentIgnition;
        public int debris;
        public int debrisWithSolidCollider;
        public int debrisWithFire;
        public int debrisWithFlameRenderer;
        public int debrisMoved;
        public int debrisGrounded;
        public int debrisWithSolidContact;
        public int isolatedDebrisGrounded;
        public float[] isolatedStartClearance;
        public string[] isolatedGroundedNodes;
        public float minimumDebrisFloorClearance;
        public float minimumDebrisBoundsClearance;
        public string lowestDebrisNode;
        public int lowestDebrisFixedStep;
        public DebrisObservation[] pieceMotion;
        public bool neighborWasUnlit;
        public bool neighborIgnitedByMovingDebris;
        public float ignitingDebrisTravelMeters;
        public int[] intactLods;
        public int[] burningLods;
        public PieceLods[] fracturedLods;
        public PieceLods[] burningFracturedLods;
        public int darkenedMaterialPixels;
        public int sourceFlamePixels;
        public bool pass;
    }

    [Serializable]
    sealed class Report
    {
        public string status;
        public string mode;
        public string inputSha256;
        public string unityVersion;
        public string graphicsDevice;
        public bool standalonePlayer;
        public int framesAdvanced;
        public int fixedStepsAdvanced;
        public float fixedTimeStepSeconds;
        public List<Result> assets = new();
        public List<string> screenshots = new();
        public string error;
    }

    public TestLane[] tests;
    public Camera cameraRig;
    public Material diagnosticMaterial;
    public Collider floor;
    public TextAsset inputManifestSignature;
    int selectedTest;
    int testedFixedSteps;

    void Start()
    {
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = 60;
        Time.fixedDeltaTime = .005f;
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4Output");
        if (index >= 0 && index + 1 < args.Length)
        {
            Application.runInBackground = true;
            StartCoroutine(RunAcceptance(args[index + 1]));
        }
        else if (tests.Length > 0)
            FrameTest(tests[0]);
    }

    void FixedUpdate() => testedFixedSteps++;

    void Update()
    {
        var input = Keyboard.current;
        if (input == null || tests.Length == 0)
            return;
        for (var index = 0; index < tests.Length; index++)
        {
            if (!input[(Key)((int)Key.Digit1 + index)].wasPressedThisFrame)
                continue;
            selectedTest = index;
            FrameTest(tests[selectedTest]);
            break;
        }
        var current = tests[selectedTest].source;
        if (input.fKey.wasPressedThisFrame)
            current.Ignite();
        if (input.bKey.wasPressedThisFrame)
            current.Shatter(Vector3.right, 6.2f);
        if (input.rKey.wasPressedThisFrame)
            SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex);
    }

    IEnumerator RunAcceptance(string output)
    {
        var report = new Report
        {
            status = "FAIL",
            mode = tests.Length == 1 ? tests[0].asset + "-only" : string.Join("-and-", tests.Select(lane => lane.asset)),
            inputSha256 = inputManifestSignature.text.Trim(),
            unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(),
            standalonePlayer = !Application.isEditor,
            fixedTimeStepSeconds = Time.fixedDeltaTime
        };
        var firstFrame = Time.frameCount;
        var firstStep = testedFixedSteps;
        yield return null;
        foreach (var lane in tests)
        {
            foreach (var other in tests)
            {
                other.source.gameObject.SetActive(other == lane);
                other.neighbor.gameObject.SetActive(other == lane);
                other.intact.gameObject.SetActive(false);
            }
            var probe = RunLane(lane, report, output);
            while (true)
            {
                object waiting;
                try
                {
                    if (!probe.MoveNext())
                        break;
                    waiting = probe.Current;
                }
                catch (Exception error)
                {
                    report.error = error.ToString();
                    break;
                }
                yield return waiting;
            }
            if (!string.IsNullOrEmpty(report.error))
                break;
        }
        report.framesAdvanced = Time.frameCount - firstFrame;
        report.fixedStepsAdvanced = testedFixedSteps - firstStep;
        if (report.assets.Count == tests.Length && tests.Length > 0 && report.assets.All(row => row.pass)
            && report.standalonePlayer && report.framesAdvanced > 8 && report.fixedStepsAdvanced > 50)
            report.status = "PASS";

        Directory.CreateDirectory(output);
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true));
        Debug.Log($"S4 Unity 验收 {report.status}");
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    IEnumerator RunLane(TestLane lane, Report report, string output)
    {
        var result = new Result { asset = lane.asset };
        report.assets.Add(result);
        FrameTest(lane);
        Physics.SyncTransforms();
        result.intactColliderType = lane.source.IntactCollider.GetType().Name;
        var openShed = lane.asset == "shed";
        result.intactSolid = HasSideCollision(lane.source.IntactCollider, openShed);
        result.intactPassageClear = openShed && HasClearPassage(lane.source.IntactCollider);
        result.intactLods = TestLods(lane.source.IntactLod);
        SaveShot($"{lane.asset}-01-intact", output, report);

        lane.source.Ignite();
        yield return new WaitForSeconds(.25f);
        result.scorchedSolid = HasSideCollision(lane.source.IntactCollider, openShed);
        result.scorchedPassageClear = openShed && HasClearPassage(lane.source.IntactCollider);
        result.burningLods = TestLods(lane.source.BurningLod);
        result.darkenedMaterialPixels = MeasureScorch(lane.source);
        result.neighborWasUnlit = lane.neighbor.State == S4Breakable.BreakageState.Intact;
        SaveShot($"{lane.asset}-02-burning", output, report);

        lane.intact.gameObject.SetActive(true);
        lane.intact.Shatter(Vector3.back, 3.2f);
        Physics.SyncTransforms();
        result.dryBreakKeepsFireOff = lane.intact.State == S4Breakable.BreakageState.Fractured
            && lane.intact.VisibleFlames == 0;
        result.fracturedLods = TestPieceLods(lane.intact.Pieces, false);
        lane.source.gameObject.SetActive(false);
        lane.neighbor.gameObject.SetActive(false);
        yield return new WaitForSeconds(.32f);
        var dryBounds = CombinedBounds(lane.intact.Pieces);
        Frame(dryBounds.center, Mathf.Max(2.4f, dryBounds.size.magnitude * .59f), new Vector3(5f, 3.4f, -8f));
        SaveShot($"{lane.asset}-03-fractured", output, report);
        lane.source.gameObject.SetActive(true);
        lane.neighbor.gameObject.SetActive(true);
        var addressed = lane.intact.Pieces[0];
        result.targetedFragmentIgnition = lane.intact.IgniteAt(addressed.collider)
            && addressed.IsBurning && lane.intact.VisibleFlames == 1;
        lane.intact.gameObject.SetActive(false);
        FrameTest(lane);

        var startingPoints = lane.source.Pieces.ToDictionary(piece => piece.body, piece => piece.body.transform.position);
        lane.neighbor.Ignited += (source, shard) =>
        {
            if (source == lane.source && shard && startingPoints.TryGetValue(shard, out var initial))
            {
                result.ignitingDebrisTravelMeters = Vector3.Distance(initial, shard.position);
                result.neighborIgnitedByMovingDebris = result.ignitingDebrisTravelMeters >= .12f;
            }
        };
        var contactProbes = lane.source.Pieces.Select(piece =>
        {
            var probe = piece.body.gameObject.AddComponent<S4GroundContactProbe>();
            probe.floor = floor;
            return probe;
        }).ToArray();
        lane.source.Shatter(Vector3.right, 6.2f);
        Physics.SyncTransforms();
        result.debris = lane.source.Pieces.Length;
        result.debrisColliderTriangles = lane.source.Pieces.Select(piece => piece.collider is MeshCollider mesh ?
            mesh.sharedMesh.triangles.Length / 3 : 0).ToArray();
        result.debrisWithSolidCollider = lane.source.Pieces.Count(piece =>
            piece.collider.enabled && !piece.collider.isTrigger && piece.collider.bounds.size.sqrMagnitude > 0f);
        result.debrisWithFire = lane.source.VisibleFlames;
        result.debrisWithFlameRenderer = lane.source.Pieces.Count(piece => piece.flame.activeInHierarchy
            && piece.flame.GetComponentsInChildren<MeshRenderer>().Any(renderer => renderer.enabled
                && renderer.sharedMaterial && renderer.sharedMaterial.shader.isSupported));
        result.burningFracturedLods = TestPieceLods(lane.source.Pieces, true);

        var traveled = new HashSet<Rigidbody>();
        var pictureTaken = false;
        var shotStep = Mathf.CeilToInt((lane.asset is "pine" or "shed" ? .56f : .3f) / Time.fixedDeltaTime);
        var floorY = floor.bounds.max.y;
        var supportPoints = lane.source.Pieces.Select(piece => ((MeshCollider)piece.collider).sharedMesh.vertices).ToArray();
        result.minimumDebrisFloorClearance = float.PositiveInfinity;
        result.minimumDebrisBoundsClearance = float.PositiveInfinity;
        for (var i = 0; i < Mathf.CeilToInt(3.3f / Time.fixedDeltaTime); i++)
        {
            yield return new WaitForFixedUpdate();
            for (var index = 0; index < lane.source.Pieces.Length; index++)
            {
                var piece = lane.source.Pieces[index];
                if (Vector3.Distance(startingPoints[piece.body], piece.body.position) > .24f)
                    traveled.Add(piece.body);
                var supportClearance = LowestSupport(piece.body, supportPoints[index]) - floorY;
                if (supportClearance < result.minimumDebrisFloorClearance)
                {
                    result.minimumDebrisFloorClearance = supportClearance;
                    result.lowestDebrisNode = piece.body.name;
                    result.lowestDebrisFixedStep = i + 1;
                }
                result.minimumDebrisBoundsClearance = Mathf.Min(result.minimumDebrisBoundsClearance,
                    piece.collider.bounds.min.y - floorY);
            }
            if (!pictureTaken && result.neighborIgnitedByMovingDebris && i >= shotStep)
            {
                FrameSpread(lane);
                result.sourceFlamePixels = SaveShot($"{lane.asset}-04-burning-fractured-spread", output, report,
                    lane.source.Pieces.Select(piece => piece.flame).ToArray());
                pictureTaken = true;
            }
        }
        if (!pictureTaken)
            result.sourceFlamePixels = SaveShot($"{lane.asset}-04-burning-fractured-spread", output, report,
                lane.source.Pieces.Select(piece => piece.flame).ToArray());
        result.debrisMoved = traveled.Count;
        result.debrisGrounded = contactProbes.Count(probe => probe.HasContact);
        result.debrisWithSolidContact = contactProbes.Count(probe => probe.HitObjects.Count > 0);
        result.pieceMotion = lane.source.Pieces.Select((piece, index) => new DebrisObservation
        {
            node = piece.body.name,
            start = startingPoints[piece.body],
            end = piece.body.position,
            finalSpeed = piece.body.linearVelocity.magnitude,
            finalBottom = LowestSupport(piece.body, supportPoints[index]),
            contactObjects = contactProbes[index].HitObjects.OrderBy(name => name).ToArray()
        }).ToArray();

        // 成组碰撞后部分碎片会叠放。将所有碎片移到空地独立落下，检验每个代理都能挡住地板。
        StartIndividualDrops(lane, contactProbes, supportPoints, floorY);
        result.isolatedStartClearance = lane.source.Pieces.Select((piece, index) =>
            LowestSupport(piece.body, supportPoints[index]) - floorY).ToArray();
        for (var i = 0; i < Mathf.CeilToInt(1.6f / Time.fixedDeltaTime); i++)
            yield return new WaitForFixedUpdate();
        for (var i = 0; i < lane.source.Pieces.Length; i++)
        {
            result.pieceMotion[i].isolatedContactObjects = contactProbes[i].HitObjects.OrderBy(name => name).ToArray();
            result.pieceMotion[i].isolatedFinalBottom = LowestSupport(lane.source.Pieces[i].body, supportPoints[i]);
        }
        result.isolatedGroundedNodes = lane.source.Pieces.Where((_, index) => contactProbes[index].HasContact)
            .Select(piece => piece.body.name).ToArray();
        result.isolatedDebrisGrounded = result.isolatedGroundedNodes.Length;
        result.pass = result.intactSolid && result.scorchedSolid && result.dryBreakKeepsFireOff
            && (!openShed || (result.intactPassageClear && result.scorchedPassageClear))
            && result.targetedFragmentIgnition && result.debris >= 2 && result.debrisWithSolidCollider == result.debris
            && result.debrisColliderTriangles.All(triangles => triangles > 0 && triangles <= 160)
            && result.debrisWithFire == result.debris && result.debrisWithFlameRenderer == result.debris
            && result.debrisMoved == result.debris && result.debrisWithSolidContact == result.debris
            && result.isolatedDebrisGrounded == result.debris && result.minimumDebrisFloorClearance >= -.10f
            && result.isolatedStartClearance.All(clearance => Mathf.Abs(clearance - 1.1f) < .005f)
            && result.neighborWasUnlit && result.neighborIgnitedByMovingDebris
            && result.darkenedMaterialPixels > 80 && result.sourceFlamePixels > 80
            && HasAllLods(result.intactLods) && HasAllLods(result.burningLods)
            && result.fracturedLods.All(piece => HasAllLods(piece.selected))
            && result.burningFracturedLods.All(piece => HasAllLods(piece.selected));
    }

    static float LowestSupport(Rigidbody body, Vector3[] points)
    {
        var lowest = float.PositiveInfinity;
        var rotation = body.rotation;
        foreach (var point in points)
            lowest = Mathf.Min(lowest, (rotation * point).y);
        return lowest + body.position.y;
    }

    static void StartIndividualDrops(TestLane lane, S4GroundContactProbe[] probes, Vector3[][] supportPoints, float floorY)
    {
        lane.source.enabled = false;
        var dropLaneZ = lane.asset switch { "pine" => -34f, "shed" => -10f, "pillar" => -45f, _ => -18f };
        for (var i = 0; i < lane.source.Pieces.Length; i++)
        {
            var body = lane.source.Pieces[i].body;
            probes[i].ClearContacts();
            var offset = supportPoints[i].Min(point => point.y);
            body.interpolation = RigidbodyInterpolation.None;
            body.rotation = Quaternion.identity;
            body.position = new Vector3(-30f + i * 10f, floorY + 1.1f - offset, dropLaneZ);
            body.linearVelocity = Vector3.zero;
            body.angularVelocity = Vector3.zero;
            body.WakeUp();
        }
        Physics.SyncTransforms();
    }

    void FrameSpread(TestLane lane)
    {
        var bounds = CombinedBounds(lane.source.Pieces);
        foreach (var renderer in lane.neighbor.BurningLod.GetLODs()[0].renderers)
            bounds.Encapsulate(renderer.bounds);
        var halfHeight = Mathf.Max(lane.asset is "pine" or "shed" ? 4.3f : 2.65f,
            bounds.size.y * .66f, bounds.size.x * .33f);
        Frame(bounds.center + Vector3.up * .3f, halfHeight, new Vector3(3f, 4.3f, -10f));
    }

    static bool HasAllLods(int[] levels) => levels.SequenceEqual(new[] { 0, 1, 2 });

    static bool HasSideCollision(Collider collider, bool openShed)
    {
        if (!collider || !collider.enabled || collider.isTrigger)
            return false;
        var bounds = collider.bounds;
        var origin = bounds.center - Vector3.right * (bounds.extents.x + 1f);
        if (openShed)
            origin.z = bounds.min.z + bounds.size.z * .10f;
        return collider.Raycast(new Ray(origin, Vector3.right), out _, bounds.size.x + 2f);
    }

    static bool HasClearPassage(Collider collider)
    {
        if (collider is not MeshCollider { convex: false })
            return false;
        var bounds = collider.bounds;
        var origin = bounds.center;
        origin.z = bounds.min.z - .5f;
        // 中央通道留给角色，外侧木柱不能被一个整棚凸包代替。
        return !collider.Raycast(new Ray(origin, Vector3.forward), out _, bounds.size.z + 1f);
    }

    static Bounds CombinedBounds(S4Breakable.DebrisPiece[] pieces)
    {
        var bounds = pieces[0].collider.bounds;
        foreach (var piece in pieces)
            bounds.Encapsulate(piece.collider.bounds);
        return bounds;
    }

    void FrameTest(TestLane lane)
    {
        var (height, size) = lane.asset switch
        {
            "pine" => (2.45f, 4f),
            "shed" => (1.30f, 3.45f),
            "pillar" => (1.69f, 2.70f),
            _ => (1.08f, 2.70f)
        };
        var center = (lane.source.transform.position + lane.neighbor.transform.position) / 2;
        center += Vector3.up * height;
        Frame(center, size, new Vector3(3f, 4.3f, -10f));
    }

    void Frame(Vector3 center, float size, Vector3 offset)
    {
        cameraRig.transform.position = center + offset;
        cameraRig.transform.LookAt(center);
        cameraRig.orthographicSize = size;
    }

    int MeasureScorch(S4Breakable source)
    {
        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
            return 0;
        using var frame = new CameraFrame(cameraRig, 576, 344);
        var intact = source.IntactLod.gameObject;
        var burning = source.BurningLod.gameObject;
        source.IntactFire.SetActive(false);
        try
        {
            var charred = frame.ReadPixels();
            burning.SetActive(false);
            intact.SetActive(true);
            var normal = frame.ReadPixels();
            return charred.Where((pixel, index) =>
                normal[index].r + normal[index].g + normal[index].b - pixel.r - pixel.g - pixel.b > 28).Count();
        }
        finally
        {
            intact.SetActive(false);
            burning.SetActive(true);
            source.IntactFire.SetActive(true);
        }
    }

    int SaveShot(string name, string output, Report report, GameObject[] sourceFlames = null)
    {
        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
            return 0;
        using var frame = new CameraFrame(cameraRig, 1088, 650);
        var pixels = frame.ReadPixels();
        Directory.CreateDirectory(output);
        var filename = name + ".png";
        File.WriteAllBytes(Path.Combine(output, filename), frame.Image.EncodeToPNG());
        report.screenshots.Add(filename);
        if (sourceFlames == null)
            return 0;

        foreach (var flame in sourceFlames)
            flame.SetActive(false);
        try
        {
            // 邻居仍在燃烧。两次渲染只改变源碎块的火焰开关。
            var control = frame.ReadPixels();
            return pixels.Where((pixel, index) =>
                pixel.r > 160 && pixel.g > 35 && pixel.r > pixel.b + 40
                && (pixel.r - control[index].r > 23 || pixel.g - control[index].g > 23)).Count();
        }
        finally
        {
            foreach (var flame in sourceFlames)
                flame.SetActive(true);
        }
    }

    PieceLods[] TestPieceLods(S4Breakable.DebrisPiece[] pieces, bool burning) => pieces.Select(piece =>
        new PieceLods
        {
            node = piece.body.name,
            selected = TestLods(burning ? piece.burningLod : piece.intactLod)
        }).ToArray();

    int[] TestLods(LODGroup group)
    {
        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
            return new[] { -1, -1, -1 };
        const int probeLayer = 30;
        var colors = new[] { Color.red, Color.green, Color.blue };
        var heights = new[] { .76f, .45f, .21f };
        var levels = group.GetLODs();
        if (levels.Length != 3)
            return new[] { -1, -1, -1 };
        var diagnostic = colors.Select(color => new Material(diagnosticMaterial) { color = color }).ToArray();
        var original = levels.SelectMany(level => level.renderers)
            .Select(renderer => (renderer, renderer.sharedMaterials, renderer.gameObject.layer)).ToArray();
        var camera = new GameObject("LOD 核验相机").AddComponent<Camera>();
        camera.enabled = false;
        camera.orthographic = true;
        camera.aspect = 16f / 9f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = Color.black;
        camera.cullingMask = 1 << probeLayer;
        var center = group.transform.TransformPoint(group.localReferencePoint);
        camera.transform.position = center + new Vector3(.35f, .14f, -1f).normalized * 8f;
        camera.transform.LookAt(center);
        camera.nearClipPlane = .02f;
        camera.farClipPlane = 30f;
        var oldBias = QualitySettings.lodBias;
        var oldMaximum = QualitySettings.maximumLODLevel;
        var selected = new int[heights.Length];
        try
        {
            QualitySettings.lodBias = 1f;
            QualitySettings.maximumLODLevel = 0;
            for (var level = 0; level < levels.Length; level++)
                foreach (var meshRenderer in levels[level].renderers)
                {
                    meshRenderer.gameObject.layer = probeLayer;
                    meshRenderer.sharedMaterials = Enumerable.Repeat(diagnostic[level], meshRenderer.sharedMaterials.Length).ToArray();
                }
            using var frame = new CameraFrame(camera, 192, 108);
            for (var view = 0; view < heights.Length; view++)
            {
                camera.orthographicSize = group.size / (2f * heights[view]);
                var counts = new int[3];
                foreach (var pixel in frame.ReadPixels())
                {
                    if (pixel.r > 175 && pixel.g < 70 && pixel.b < 70)
                        counts[0]++;
                    else if (pixel.g > 175 && pixel.r < 70 && pixel.b < 70)
                        counts[1]++;
                    else if (pixel.b > 175 && pixel.r < 70 && pixel.g < 70)
                        counts[2]++;
                }
                selected[view] = counts.Count(count => count >= 8) == 1 ? Array.FindIndex(counts, count => count >= 8) : -1;
            }
        }
        finally
        {
            foreach (var (renderer, materials, layer) in original)
            {
                renderer.gameObject.layer = layer;
                renderer.sharedMaterials = materials;
            }
            QualitySettings.lodBias = oldBias;
            QualitySettings.maximumLODLevel = oldMaximum;
            foreach (var material in diagnostic)
                Destroy(material);
            Destroy(camera.gameObject);
        }
        return selected;
    }

    sealed class CameraFrame : IDisposable
    {
        readonly Camera camera;
        readonly RenderTexture target;
        public Texture2D Image { get; }

        public CameraFrame(Camera camera, int width, int height)
        {
            this.camera = camera;
            target = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32);
            Image = new Texture2D(width, height, TextureFormat.RGB24, false);
        }

        public Color32[] ReadPixels()
        {
            var previous = RenderTexture.active;
            try
            {
                RenderPipeline.SubmitRenderRequest(camera, new RenderPipeline.StandardRequest { destination = target });
                RenderTexture.active = target;
                Image.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
                return Image.GetPixels32();
            }
            finally
            {
                RenderTexture.active = previous;
            }
        }

        public void Dispose()
        {
            target.Release();
            Destroy(target);
            Destroy(Image);
        }
    }
}

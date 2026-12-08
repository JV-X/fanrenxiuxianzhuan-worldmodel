using System;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;
using static GoldSwarmMotionCheck;

public sealed class GoldSwarmPlayer : MonoBehaviour
{
    [Serializable]
    public sealed class Model
    {
        public GameObject instance;
        public AnimationClip[] clips;
    }

    [Serializable]
    sealed class Result
    {
        public bool passed, standalone;
        public string unity, graphics, device, error, inputsSha256;
        public LevelResult[] levels;
    }

    [Serializable]
    sealed class LevelResult
    {
        public int lod, count, wings;
        public string sha256;
        public MotionResult[] motions;
    }

    [Serializable]
    sealed class MotionResult
    {
        public string name;
        public MotionCheck original;
        public int flecks, movingSources, goldPixelsOff, goldPixelsOn, goldPixelsAdded, isolatedDustPixels;
        public int nextFrameChangedPixels, nextDustChangedPixels, firstRenderChangedPixels, restoredChangedPixels;
        public float shotSeconds, nextShotSeconds, sourceErrorM, maxFleckDistanceM, meanTailDepthM;
        public float toggleBodyErrorM, toggleWingErrorDegrees;
        public string[] screenshots;
    }

    public GoldSwarmInputs data;
    public string inputsSha256;
    public Model[] models;
    public Material dustMaterial;
    public Camera shot;

    GoldSwarmDust dust;
    Transform[] bodies, wings;
    int level, motion;
    float seconds;
    bool showDust = true;
    string output;
    GUIStyle controls;

    void Start()
    {
        Application.runInBackground = true;
        Application.targetFrameRate = 60;
        shot.transform.position = new Vector3(0, 2.2f, 10);
        shot.transform.LookAt(new Vector3(0, 1.69f, 0));

        var args = Environment.GetCommandLineArgs();
        var marker = Array.IndexOf(args, "-swarmOutput");
        if (marker < 0)
        {
            Select(0, 0);
            SampleLive();
            return;
        }

        output = args[marker + 1];
        Directory.CreateDirectory(output);
        var result = new Result
        {
            standalone = !Application.isEditor && Application.platform == RuntimePlatform.OSXPlayer,
            unity = Application.unityVersion,
            graphics = SystemInfo.graphicsDeviceType.ToString(),
            device = SystemInfo.graphicsDeviceName,
            inputsSha256 = inputsSha256,
            levels = new LevelResult[models.Length],
        };
        try
        {
            Require(result.standalone && SystemInfo.graphicsDeviceType == GraphicsDeviceType.Metal,
                "验收需要 macOS 独立播放器使用 Metal。");
            Require(dustMaterial && dustMaterial.shader.isSupported, "亮尘材质未在独立播放器成功加载。");
            for (var lod = 0; lod < models.Length; lod++)
                Inspect(lod, result);
            result.passed = true;
        }
        catch (Exception error)
        {
            result.error = error.ToString();
            Debug.LogException(error);
        }

        File.WriteAllText(Path.Combine(output, "player-result.json"), JsonUtility.ToJson(result, true) + "\n");
        Application.Quit(result.passed ? 0 : 1);
    }

    void Select(int nextLevel, int nextMotion)
    {
        if (dust == null || level != nextLevel)
        {
            if (dust != null)
            {
                dust.Visible = false;
                dust.Dispose();
            }

            for (var i = 0; i < models.Length; i++)
                models[i].instance.SetActive(i == nextLevel);
            (bodies, wings) = Bind(models[nextLevel].instance, data.levels[nextLevel].count);
            dust = new GoldSwarmDust(bodies, dustMaterial);
        }

        level = nextLevel;
        motion = nextMotion;
        dust.Visible = showDust;
    }

    void Update()
    {
        if (output != null)
            return;

        seconds = Mathf.Repeat(seconds + Time.deltaTime, models[level].clips[motion].length);
        SampleLive();
    }

    void SampleLive()
    {
        var model = models[level];
        var clip = model.clips[motion];
        var dash = clip.name == "dash";
        shot.orthographicSize = Mathf.Max(ShotSize(dash), (dash ? 3.8f : 3.0f) / shot.aspect);
        dust.Visible = showDust;
        if (showDust)
            dust.Sample(model.instance, clip, seconds, shot.transform);
        else
            clip.SampleAnimation(model.instance, seconds);
    }

    void OnGUI()
    {
        if (output != null)
            return;
        var key = Event.current;
        if (key.type == EventType.KeyUp)
        {
            switch (key.keyCode)
            {
                case KeyCode.Alpha1: Select(0, motion); break;
                case KeyCode.Alpha2: Select(1, motion); break;
                case KeyCode.Alpha3: Select(2, motion); break;
                case KeyCode.Space:
                    Select(level, 1 - motion);
                    seconds = 0;
                    break;
                case KeyCode.D: showDust = !showDust; break;
            }
        }

        if (controls == null)
        {
            controls = new GUIStyle(GUI.skin.label);
            controls.font = Font.CreateDynamicFontFromOSFont("PingFang SC", 15);
            controls.fontSize = 15;
        }

        var action = models[level].clips[motion].name == "dash" ? "三束掠过" : "汇聚成形";
        var effect = showDust ? "开" : "关";
        GUI.Label(new Rect(18, 14, 650, 32),
            $"LOD{level} · {action} · 亮尘{effect}     1/2/3 切换档位     空格 切换动作     D 开关亮尘", controls);
    }

    void OnDestroy() => dust?.Dispose();

    void Inspect(int lod, Result result)
    {
        Select(lod, 0);
        var source = data.levels[lod];
        var model = models[lod];
        var row = new LevelResult
        {
            lod = lod,
            count = bodies.Length,
            wings = wings.Length,
            sha256 = source.sha256,
            motions = new MotionResult[source.motions.Length],
        };
        result.levels[lod] = row;
        for (var i = 0; i < source.motions.Length; i++)
        {
            var input = source.motions[i];
            var clip = model.clips[i];
            Require(clip && clip.name == input.name && Mathf.Abs(clip.length - 4) <= .005f,
                $"LOD{lod} 的 {input.name} 缺失或时长改变。");
            var measured = Measure(model.instance, bodies, wings, clip, input);
            var check = new MotionResult { name = input.name, original = measured };
            row.motions[i] = check;
            CompareFrames(model.instance, clip, lod, check);
        }
    }

    void CompareFrames(GameObject instance, AnimationClip clip, int lod, MotionResult row)
    {
        var dash = clip.name == "dash";
        var prefix = $"lod{lod}-{clip.name}";
        shot.orthographicSize = ShotSize(dash);
        row.shotSeconds = dash ? 1.08f : 1.5f;
        row.nextShotSeconds = row.shotSeconds + .25f;
        row.screenshots = new[] { prefix + "-off.png", prefix + "-on.png", prefix + "-next.png" };

        dust.Visible = false;
        clip.SampleAnimation(instance, row.shotSeconds);
        var originalBody = bodies.Select(body => body.position).ToArray();
        var originalWing = wings.Select(wing => wing.localRotation).ToArray();
        // 同机位先预绘透明翼。Metal 首次绘制与后续绘制有细微色阶差。
        var initial = Capture(null);
        var off = Capture(row.screenshots[0]);
        row.firstRenderChangedPixels = CountChanged(initial, off, 0);

        dust.Visible = true;
        // 按 60 Hz 走过第一个取景点，再精确回读同一时刻。
        for (var frame = 0; frame / 60f < row.shotSeconds; frame++)
            dust.Sample(instance, clip, frame / 60f, shot.transform);
        dust.Sample(instance, clip, row.shotSeconds, shot.transform);
        row.flecks = dust.Flecks;
        row.movingSources = dust.MovingSources;
        row.sourceErrorM = dust.SourceErrorM;
        row.maxFleckDistanceM = dust.MaxFleckDistanceM;
        row.meanTailDepthM = dust.MeanTailDepthM;
        row.toggleBodyErrorM = bodies.Zip(originalBody, (body, point) => Vector3.Distance(body.position, point)).Max();
        row.toggleWingErrorDegrees = wings.Zip(originalWing, (wing, rotation) => Quaternion.Angle(wing.localRotation, rotation)).Max();

        var on = Capture(row.screenshots[1]);
        row.goldPixelsOff = off.Count(WarmGold);
        row.goldPixelsOn = on.Count(WarmGold);
        row.goldPixelsAdded = on.Zip(off, (lit, still) => WarmGold(lit) && lit.r > still.r + 20 && lit.g > still.g + 8).Count(added => added);

        dust.Visible = false;
        row.restoredChangedPixels = CountChanged(off, Capture(null), 0);
        dust.Visible = true;
        var dustOnly = Capture(null, 1 << GoldSwarmDust.RenderLayer);
        row.isolatedDustPixels = dustOnly.Count(WarmGold);
        dust.Sample(instance, clip, row.nextShotSeconds, shot.transform);
        row.nextFrameChangedPixels = CountChanged(on, Capture(row.screenshots[2]), 20);
        row.nextDustChangedPixels = CountChanged(dustOnly, Capture(null, 1 << GoldSwarmDust.RenderLayer), 20);

        Require(row.flecks == bodies.Length * GoldSwarmDust.FlecksPerInsect
            && row.movingSources >= bodies.Length * .75f
            && row.sourceErrorM <= .0001f && row.maxFleckDistanceM <= .8f
            && row.meanTailDepthM > .005f
            && row.toggleBodyErrorM <= .0001f && row.toggleWingErrorDegrees < .1f
            && row.goldPixelsOff > 150 && row.goldPixelsAdded > 150 && row.isolatedDustPixels > 150
            && row.restoredChangedPixels == 0 && row.nextFrameChangedPixels > 250 && row.nextDustChangedPixels > 250,
            $"LOD{lod} {clip.name} 的亮尘跟随、开关或画面变化未到验收门槛：{JsonUtility.ToJson(row)}");
    }

    static float ShotSize(bool dash) => dash ? 2.65f : 2.05f;

    static bool WarmGold(Color32 color) => color.r > 85 && color.r > color.b * 1.34f && color.g > color.b;

    static int CountChanged(Color32[] first, Color32[] second, int threshold) =>
        first.Zip(second, (a, b) =>
            Math.Abs(a.r - b.r) > threshold || Math.Abs(a.g - b.g) > threshold || Math.Abs(a.b - b.b) > threshold)
            .Count(changed => changed);

    Color32[] Capture(string filename, int cullingMask = ~0)
    {
        const int width = 760;
        const int height = 456;
        var frame = RenderTexture.GetTemporary(width, height, 24);
        var pixels = new Texture2D(width, height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        var target = shot.targetTexture;
        var previousMask = shot.cullingMask;
        try
        {
            shot.cullingMask = cullingMask;
            shot.targetTexture = frame;
            shot.Render();
            RenderTexture.active = frame;
            pixels.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            pixels.Apply();
            if (filename != null)
                File.WriteAllBytes(Path.Combine(output, filename), pixels.EncodeToPNG());
            return pixels.GetPixels32();
        }
        finally
        {
            shot.cullingMask = previousMask;
            shot.targetTexture = target;
            RenderTexture.active = previous;
            RenderTexture.ReleaseTemporary(frame);
            Destroy(pixels);
        }
    }
}

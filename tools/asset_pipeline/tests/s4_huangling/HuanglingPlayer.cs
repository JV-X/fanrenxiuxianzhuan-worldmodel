using System;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.InputSystem;

public sealed class HuanglingPlayer : MonoBehaviour
{
    public GameObject[] models;
    public Material lightMaterial;
    public Camera shot;
    public string[] sourceHashes;
    public int[] triangles;
    S4HuanglingDing current;
    int level;
    string output;

    [Serializable] sealed class Level
    {
        public int lod, triangles, jadePixels, goldPixels, idlePixels, meshes, goldParticles;
        public float liftM, scaleRatio, anchorErrorM, returnErrorM, replayErrorM;
        public string glbSha256;
    }
    [Serializable] sealed class Result
    {
        public string unity, device, error;
        public bool passed;
        public Level[] levels = new Level[3];
    }

    void Start()
    {
        Application.runInBackground = true;
        var args = Environment.GetCommandLineArgs();
        var marker = Array.IndexOf(args, "-huanglingOutput");
        if (marker >= 0)
            output = args[marker + 1];
        if (output == null)
        {
            Select(0);
            return;
        }
        var result = new Result { unity = Application.unityVersion, device = SystemInfo.graphicsDeviceName };
        try
        {
            if (Application.isEditor || SystemInfo.graphicsDeviceType == UnityEngine.Rendering.GraphicsDeviceType.Null)
                throw new InvalidOperationException("需要有图形设备的独立播放器");
            Directory.CreateDirectory(output);
            for (int i = 0; i < models.Length; i++)
                result.levels[i] = Inspect(i);
            result.passed = true;
        }
        catch (Exception error) { result.error = error.ToString(); Debug.LogException(error); }
        File.WriteAllText(Path.Combine(output, "player-result.json"), JsonUtility.ToJson(result, true));
        Application.Quit(result.passed ? 0 : 1);
    }

    void Select(int next)
    {
        if (current)
            current.StopEffect();
        level = next;
        for (int i = 0; i < models.Length; i++)
            models[i].SetActive(i == next);
        var selected = models[next];
        if (!selected.TryGetComponent(out current))
            current = selected.AddComponent<S4HuanglingDing>();
        current.Bind(lightMaterial);
    }

    void Update()
    {
        if (output != null || Keyboard.current == null)
            return;
        var keys = Keyboard.current;
        if (keys.digit1Key.wasPressedThisFrame) Select(0);
        if (keys.digit2Key.wasPressedThisFrame) Select(1);
        if (keys.digit3Key.wasPressedThisFrame) Select(2);
        if (keys.spaceKey.wasPressedThisFrame) current.Play();
        if (keys.rKey.wasPressedThisFrame) current.StopEffect();
    }

    void OnGUI()
    {
        if (output == null)
            GUI.Label(new Rect(12, 12, 275, 30), $"LOD{level}    1 / 2 / 3    Space    R");
    }

    Level Inspect(int lod)
    {
        Select(lod);
        var model = models[lod];
        var root = model.transform;
        var rest = root.localPosition;
        var scale = root.localScale;
        var transforms = model.GetComponentsInChildren<Transform>(true);
        var anchor = transforms.Single(t => t.name == "TripodVfx");
        var grip = transforms.Single(t => t.name == "TripodGrip");
        var field = transforms.Single(t => t.name == "HuanglingField");
        foreach (var part in field.GetComponentsInChildren<Transform>(true))
            part.gameObject.layer = 28;
        var before = root.InverseTransformPoint(grip.position);
        var meshes = model.GetComponentsInChildren<MeshFilter>(true);
        var actualTriangles = meshes.Sum(m => Enumerable.Range(0, m.sharedMesh.subMeshCount)
            .Sum(s => (int)m.sharedMesh.GetIndexCount(s) / 3));
        if (actualTriangles != triangles[lod] || meshes.Length != 7 || field.parent != anchor)
            throw new InvalidOperationException($"LOD{lod} 模型或挂点不匹配");
        var idle = Pixels(1 << 28, null);
        var row = new Level { lod = lod, triangles = actualTriangles, glbSha256 = sourceHashes[lod],
            meshes = meshes.Length, idlePixels = idle.jade + idle.gold };
        if (lod == 0) Pixels(~0, "idle.png");
        current.Play();
        for (int i = 0; i < 66; i++) current.Advance(1f / 60f);
        var active = Pixels(1 << 28, null);
        if (lod == 0) Pixels(~0, "active.png");
        row.goldPixels = active.gold;
        row.jadePixels = active.jade;
        row.goldParticles = field.GetComponent<ParticleSystem>().particleCount;
        row.liftM = root.localPosition.y - rest.y;
        row.scaleRatio = root.localScale.y / scale.y;
        row.anchorErrorM = Mathf.Max(Vector3.Distance(anchor.position, field.position),
            Vector3.Distance(before, root.InverseTransformPoint(grip.position)));
        current.Play();
        row.replayErrorM = Vector3.Distance(root.localPosition, rest);
        current.Advance(S4HuanglingDing.Duration);
        row.returnErrorM = Vector3.Distance(root.localPosition, rest);
        if (current.IsPlaying || field.gameObject.activeSelf || row.idlePixels > 0 || row.jadePixels < 80 ||
            row.goldPixels < 20 || row.goldParticles < 100 || row.liftM < .16f || row.scaleRatio < 1.5f ||
            row.anchorErrorM > .0001f || row.replayErrorM > .0001f || row.returnErrorM > .0001f ||
            Vector3.Distance(root.localScale, scale) > .0001f)
            throw new InvalidOperationException("黄灵鼎检测失败 " + JsonUtility.ToJson(row));
        if (lod == 0) Pixels(~0, "reset.png");
        return row;
    }

    (int jade, int gold) Pixels(int mask, string file)
    {
        var frame = RenderTexture.GetTemporary(640, 420, 24);
        var previous = RenderTexture.active;
        var oldMask = shot.cullingMask;
        var oldTarget = shot.targetTexture;
        var tex = new Texture2D(frame.width, frame.height, TextureFormat.RGB24, false);
        try
        {
            shot.cullingMask = mask;
            shot.targetTexture = frame;
            shot.Render();
            RenderTexture.active = frame;
            tex.ReadPixels(new Rect(0, 0, frame.width, frame.height), 0, 0);
            tex.Apply();
            if (file != null)
                File.WriteAllBytes(Path.Combine(output, file), tex.EncodeToPNG());
            var colors = tex.GetPixels32();
            int jade = colors.Count(c => c.g > 58 && c.g > c.r + 23 && c.b > c.r + 10);
            int gold = colors.Count(c => c.r > 64 && c.g > 34 && c.r > c.b + 28 && c.g > c.b + 10);
            return (jade, gold);
        }
        finally
        {
            shot.targetTexture = oldTarget;
            shot.cullingMask = oldMask;
            RenderTexture.active = previous;
            RenderTexture.ReleaseTemporary(frame);
            Destroy(tex);
        }
    }
}

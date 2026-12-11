using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class S4LandmarkSecondaryAssets : MonoBehaviour
{
    [Serializable]
    public sealed class Level
    {
        public string asset, file, sha256;
        public int lod;
        public Animator animator;
        public Renderer[] renderers;
        public SkinnedMeshRenderer[] skins;
        public Transform[] bones;
        public string[] moves;
        public Transform pavilion, trunk;
    }

    [Serializable]
    public sealed class Subject
    {
        public LODGroup group;
        public Level[] levels;
    }

    [Serializable]
    sealed class Receipt
    {
        public string inputsSha256, graphicsDevice, overview, overviewSha256, error;
        public bool pass, standalonePlayer;
        public int width, height;
        public List<Result> levels = new();
    }

    [Serializable]
    sealed class Result
    {
        public string asset, file, sha256, screenshot, screenshotSha256;
        public int lod, bones, skins, triangles, visiblePixels, shaderErrors, textureWidth, textureHeight;
        public int pavilionVisiblePixels;
        public float pavilionMountError, pavilionMountAngle, pavilionScaleError, pavilionTravel;
        public bool loaded, pass;
        public List<Motion> motions = new();
    }

    [Serializable]
    sealed class Motion
    {
        public string name, screenshot, screenshotSha256;
        public float degrees, pavilionTravel, pavilionDegrees;
        public int visiblePixels;
    }

    public string inputsSha256;
    public Camera cameraView;
    public Subject[] subjects;

    IEnumerator Start()
    {
        Application.runInBackground = true;
        foreach (var subject in subjects)
            subject.group.ForceLOD(0);
        var overview = BoundsOf(subjects.SelectMany(subject => subject.levels[0].renderers));
        Frame(overview, new Vector3(.11f, .27f, -1f));
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4SecondaryOutput");
        if (index < 0 || index + 1 == args.Length)
            yield break;
        var output = args[index + 1];
        Directory.CreateDirectory(output);
        yield return new WaitForEndOfFrame();
        var receipt = new Receipt
        {
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(), standalonePlayer = !Application.isEditor,
            width = Screen.width, height = Screen.height, inputsSha256 = inputsSha256, overview = "overview.png"
        };
        var run = RunChecks(output, receipt);
        for (;;)
        {
            object current;
            try
            {
                if (!run.MoveNext())
                    break;
                current = run.Current;
            }
            catch (Exception error)
            {
                Debug.LogException(error);
                receipt.error = error.Message;
                break;
            }
            yield return current;
        }
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(receipt, true));
        Application.Quit(receipt.pass ? 0 : 1);
    }

    IEnumerator RunChecks(string output, Receipt receipt)
    {
        Capture(output, receipt.overview);
        receipt.overviewSha256 = FileDigest(Path.Combine(output, receipt.overview));
        foreach (var subject in subjects)
        {
            foreach (var other in subjects)
                other.group.gameObject.SetActive(other == subject);
            foreach (var level in subject.levels)
            {
                subject.group.ForceLOD(level.lod);
                yield return Check(level, output, row => receipt.levels.Add(row));
            }
        }
        receipt.pass = receipt.standalonePlayer && receipt.graphicsDevice == GraphicsDeviceType.Metal.ToString()
            && Screen.width == 1920 && Screen.height == 1080 && receipt.levels.Count == 9
            && receipt.levels.All(row => row.pass);
    }

    IEnumerator Check(Level level, string output, Action<Result> done)
    {
        var report = new Result
        {
            asset = level.asset, lod = level.lod, file = level.file, sha256 = level.sha256,
            skins = level.skins.Length, bones = level.bones.Length,
            screenshot = $"{level.asset}-lod{level.lod}.png"
        };
        report.triangles = level.renderers.Select(renderer => renderer is SkinnedMeshRenderer skin
            ? skin.sharedMesh : renderer.GetComponent<MeshFilter>()?.sharedMesh).Where(mesh => mesh)
            .Sum(mesh => Enumerable.Range(0, mesh.subMeshCount).Sum(subMesh => (int)mesh.GetIndexCount(subMesh) / 3));
        var colorProperties = new[] { "baseColorTexture", "_BaseMap", "_MainTex" };
        var materials = level.skins.SelectMany(skin => skin.sharedMaterials).Distinct().ToArray();
        var baseMap = materials.Length > 0 && materials.All(material => material
            && colorProperties.Where(material.HasProperty).Select(property => material.GetTexture(property))
                .Any(texture => texture && texture.width == 4096 && texture.height == 4096));
        report.textureWidth = report.textureHeight = baseMap ? 4096 : 0;
        Frame(BoundsOf(level.renderers), level.pavilion ? new Vector3(1.15f, .48f, 1f) : new Vector3(.33f, .14f, -1f));
        var attachment = level.pavilion ? level.trunk.InverseTransformPoint(level.pavilion.position) : Vector3.zero;
        var attachmentAngle = level.pavilion ? Quaternion.Inverse(level.trunk.rotation) * level.pavilion.rotation : Quaternion.identity;
        var attachmentScale = level.pavilion ? RelativeScale() : Vector3.one;
        var pavilionRest = level.pavilion ? level.pavilion.position : Vector3.zero;
        level.animator.enabled = true;
        level.animator.speed = 0f;
        level.animator.Rebind();
        yield return null;
        try
        {
            foreach (var name in level.moves)
            {
                var filename = $"{level.asset}-lod{level.lod}-{name}.png";
                var motion = new Motion { name = name, screenshot = filename };
                var state = Animator.StringToHash("Base Layer." + name);
                if (level.pavilion)
                {
                    Sample(level.animator, state, 0f);
                    var startPosition = level.pavilion.position;
                    var startRotation = level.pavilion.rotation;
                    for (var sample = 0; sample <= 12; sample++)
                    {
                        Sample(level.animator, state, sample / 12f);
                        ReadMount();
                        motion.pavilionTravel = Mathf.Max(motion.pavilionTravel, Vector3.Distance(startPosition, level.pavilion.position));
                        motion.pavilionDegrees = Mathf.Max(motion.pavilionDegrees, Quaternion.Angle(startRotation, level.pavilion.rotation));
                    }
                }
                Sample(level.animator, state, .13f);
                yield return null;
                ReadMount();
                var before = level.bones.Select(bone => bone.localRotation).ToArray();
                var first = Capture();
                Sample(level.animator, state, .53f);
                yield return null;
                ReadMount();
                var later = Capture(output, filename);
                motion.screenshotSha256 = FileDigest(Path.Combine(output, filename));
                motion.degrees = level.bones.Select((bone, index) => Quaternion.Angle(before[index], bone.localRotation)).Max();
                motion.visiblePixels = S4LandmarkTour.PixelDifference(first, later);
                report.shaderErrors = Mathf.Max(report.shaderErrors, S4LandmarkTour.CountShaderErrors(later));
                report.motions.Add(motion);
            }
            Sample(level.animator, Animator.StringToHash("Base Layer." + level.moves[0]), .35f);
            yield return null;
            ReadMount();
            var visible = Capture(output, report.screenshot);
            report.screenshotSha256 = FileDigest(Path.Combine(output, report.screenshot));
            var enabled = level.renderers.Select(renderer => renderer.enabled).ToArray();
            foreach (var renderer in level.renderers)
                renderer.enabled = false;
            try { report.visiblePixels = S4LandmarkTour.PixelDifference(visible, Capture()); }
            finally
            {
                for (var part = 0; part < level.renderers.Length; part++)
                    level.renderers[part].enabled = enabled[part];
            }
            if (level.pavilion)
            {
                visible = Capture();
                level.pavilion.gameObject.SetActive(false);
                try { report.pavilionVisiblePixels = S4LandmarkTour.PixelDifference(visible, Capture()); }
                finally { level.pavilion.gameObject.SetActive(true); }
            }
            report.shaderErrors = Mathf.Max(report.shaderErrors, S4LandmarkTour.CountShaderErrors(visible));
            report.loaded = report.bones > 0 && report.skins > 0 && report.triangles > 0;
            report.pass = report.loaded && report.visiblePixels > 20_000 && report.shaderErrors == 0 && baseMap
                && report.motions.All(row => row.degrees > .01f && row.visiblePixels > 120)
                && (!level.pavilion || (report.pavilionVisiblePixels > 1000 && report.pavilionMountError < .001f
                    && report.pavilionMountAngle < .1f && report.pavilionScaleError < .001f && report.pavilionTravel > .005f
                    && report.motions.All(row => row.pavilionTravel > .005f || row.pavilionDegrees > 1f)));
        }
        finally { level.animator.enabled = false; }
        done(report);

        void ReadMount()
        {
            if (!level.pavilion)
                return;
            report.pavilionMountError = Mathf.Max(report.pavilionMountError,
                Vector3.Distance(attachment, level.trunk.InverseTransformPoint(level.pavilion.position)));
            report.pavilionMountAngle = Mathf.Max(report.pavilionMountAngle,
                Quaternion.Angle(attachmentAngle, Quaternion.Inverse(level.trunk.rotation) * level.pavilion.rotation));
            report.pavilionTravel = Mathf.Max(report.pavilionTravel, Vector3.Distance(pavilionRest, level.pavilion.position));
            report.pavilionScaleError = Mathf.Max(report.pavilionScaleError, Vector3.Distance(attachmentScale, RelativeScale()));
        }

        Vector3 RelativeScale()
        {
            var part = level.pavilion.lossyScale;
            var parent = level.trunk.lossyScale;
            return new Vector3(part.x / parent.x, part.y / parent.y, part.z / parent.z);
        }
    }

    static string FileDigest(string path)
    {
        using var algorithm = SHA256.Create();
        using var stream = File.OpenRead(path);
        return BitConverter.ToString(algorithm.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static void Sample(Animator animator, int state, float time)
    {
        animator.Play(state, 0, time);
        animator.Update(0);
        if (animator.GetCurrentAnimatorStateInfo(0).fullPathHash != state)
            throw new InvalidOperationException($"{animator.name} 未进入预定动作。");
    }

    void Frame(Bounds bounds, Vector3 direction)
    {
        var radius = bounds.extents.magnitude;
        var distance = radius / Mathf.Tan(cameraView.fieldOfView * .5f * Mathf.Deg2Rad);
        cameraView.transform.position = bounds.center + direction.normalized * (distance + radius * .42f);
        cameraView.transform.LookAt(bounds.center);
    }

    static Bounds BoundsOf(IEnumerable<Renderer> renderers)
    {
        using var rows = renderers.GetEnumerator();
        if (!rows.MoveNext())
            throw new InvalidOperationException("联合入场模型缺少可显示部件。");
        var bounds = rows.Current.bounds;
        while (rows.MoveNext())
            bounds.Encapsulate(rows.Current.bounds);
        return bounds;
    }

    Color32[] Capture(string output = null, string name = null) =>
        S4LandmarkTour.CaptureFrame(cameraView, output, name, Screen.width, Screen.height);
}

using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public sealed class CrowdPlayerCheck : MonoBehaviour
{
    [Serializable]
    public sealed class Person
    {
        public string asset;
        public string sourceSha256;
        public Transform actor;
        public Animator body;
        public SkinnedMeshRenderer baseMesh;
        public SkinnedMeshRenderer robe;
        public bool mother;
    }

    [Serializable]
    sealed class Report
    {
        public string unity;
        public string graphics;
        public bool standalone;
        public bool passed;
        public bool motionRequested = true;
        public bool motionPassed;
        public string error;
        public List<Row> rows = new();
    }

    [Serializable]
    sealed class Row
    {
        public string asset;
        public string sourceSha256;
        public CrowdMotionCheck.ActorResult motion;
        public List<string> screenshots = new();
        public List<int> visibleActorPixels = new();
        public int magentaPixels;
    }

    public Person[] people;
    public AnimationClip[] clips;
    public Camera preview;
    public Material groundMaterial;
    PlayableGraph demo;
    const int PreviewLayer = 28;

    sealed class PoseFrame
    {
        public string filename;
        public GameObject root;
        public Mesh[] meshes;
        public Bounds bounds;
    }

    IEnumerator Start()
    {
        Application.runInBackground = true;
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4CrowdPlayerReport");
        if (index < 0 || index + 1 >= args.Length)
        {
            RunDemo();
            yield break;
        }

        yield return null;
        var report = new Report {
            unity = Application.unityVersion, standalone = !Application.isEditor,
            graphics = SystemInfo.graphicsDeviceType.ToString()
        };
        var reportPath = args[index + 1];
        var directory = Path.GetDirectoryName(reportPath);
        var mother = people.All(person => person.mother);
        var actions = CrowdMotionCheck.MotionNames(mother).Zip(clips, (name, clip) => (name, clip))
            .ToDictionary(pair => pair.name, pair => pair.clip);
        foreach (var person in people)
        {
            var frames = new List<PoseFrame>();
            var row = new Row { asset = person.asset, sourceSha256 = person.sourceSha256 };
            report.rows.Add(row);
            try
            {
                person.actor.gameObject.SetActive(true);
                var bind = CrowdMotionCheck.BindPose(person.body);
                row.motion = CrowdMotionCheck.Measure(person.actor, person.body, person.baseMesh, person.robe, actions, bind,
                    (action, actor, floor) => frames.Add(Snapshot(actor, floor, $"{person.asset}-{action}.png")), person.mother);
                person.actor.gameObject.SetActive(false);
            }
            catch (Exception error)
            {
                report.error = error.ToString();
            }
            foreach (var frame in frames)
            {
                if (string.IsNullOrEmpty(report.error))
                {
                    frame.root.SetActive(true);
                    yield return new WaitForEndOfFrame();
                    try
                    {
                        var (magenta, visible) = Capture(frame, Path.Combine(directory, frame.filename));
                        row.screenshots.Add(frame.filename);
                        row.magentaPixels += magenta;
                        row.visibleActorPixels.Add(visible);
                    }
                    catch (Exception error)
                    {
                        report.error = error.ToString();
                    }
                }
                frame.root.SetActive(false);
                Destroy(frame.root);
                foreach (var mesh in frame.meshes)
                    Destroy(mesh);
            }
            if (!string.IsNullOrEmpty(report.error))
                break;
            Debug.Log($"群演独立实机 {person.asset}：衣摆 {row.motion.clothIssues} 帧，可见像素 {string.Join(",", row.visibleActorPixels)}");
        }
        if (string.IsNullOrEmpty(report.error))
        {
            var expectedShots = mother ? CrowdMotionCheck.MotionNames(true).Count() : 2;
            report.passed = report.standalone && report.graphics == "Metal" && report.rows.Count == (mother ? 10 : 5);
            report.motionPassed = report.passed && report.rows.All(row =>
                row.motion.passed && row.screenshots.Count == expectedShots && row.magentaPixels < 15 &&
                row.visibleActorPixels.All(count => count > 2000));
        }
        File.WriteAllText(reportPath, JsonUtility.ToJson(report, true));
        Application.Quit(report.motionPassed ? 0 : 1);
    }

    void RunDemo()
    {
        var person = people[0];
        person.actor.gameObject.SetActive(true);
        var clearance = person.robe.gameObject.AddComponent<S4CrowdHemClearance>();
        clearance.Configure(person.body, person.robe);
        clearance.Prepare();
        var floor = GameObject.CreatePrimitive(PrimitiveType.Cube);
        floor.transform.position = Vector3.down * .21f;
        floor.transform.localScale = new Vector3(10, .4f, 10);
        floor.GetComponent<Renderer>().sharedMaterial = groundMaterial;
        Aim(person.actor);
        demo = PlayableGraph.Create("Crowd run");
        var clip = AnimationClipPlayable.Create(demo, clips[1]);
        AnimationPlayableOutput.Create(demo, "Crowd", person.body).SetSourcePlayable(clip);
        demo.Play();
    }

    void OnDestroy()
    {
        if (demo.IsValid())
            demo.Destroy();
    }

    void Aim(Transform actor)
    {
        preview.transform.position = actor.position + new Vector3(2.08f, 1.40f, 2.52f);
        preview.transform.LookAt(actor.position + Vector3.up * .88f);
    }

    PoseFrame Snapshot(Transform actor, Collider floor, string filename)
    {
        var frame = new PoseFrame { root = new GameObject(filename), filename = filename };
        var meshes = new List<Mesh>();
        foreach (var skin in actor.GetComponentsInChildren<SkinnedMeshRenderer>())
        {
            var deformed = new Mesh();
            skin.BakeMesh(deformed);
            if (deformed.vertexCount != skin.sharedMesh.vertexCount)
                throw new InvalidOperationException($"{skin.name} 的烘焙顶点与源网格数量不符。");
            var mesh = Instantiate(skin.sharedMesh);
            mesh.vertices = deformed.vertices;
            if (deformed.HasVertexAttribute(VertexAttribute.Normal))
                mesh.normals = deformed.normals;
            if (deformed.HasVertexAttribute(VertexAttribute.Tangent))
                mesh.tangents = deformed.tangents;
            Destroy(deformed);
            mesh.RecalculateBounds();
            var snapshot = new GameObject(skin.name + " pose snapshot");
            snapshot.layer = PreviewLayer;
            snapshot.transform.SetParent(frame.root.transform, false);
            snapshot.transform.SetPositionAndRotation(skin.transform.position, skin.transform.rotation);
            snapshot.transform.localScale = skin.transform.lossyScale;
            snapshot.AddComponent<MeshFilter>().sharedMesh = mesh;
            var renderer = snapshot.AddComponent<MeshRenderer>();
            renderer.sharedMaterials = skin.sharedMaterials;
            if (renderer.sharedMaterials.Length < mesh.subMeshCount || mesh.GetIndexCount(0) == 0)
                throw new InvalidOperationException($"{skin.name} 的截图网格缺少三角面或材质。");
            if (meshes.Count == 0)
                frame.bounds = renderer.bounds;
            else
                frame.bounds.Encapsulate(renderer.bounds);
            meshes.Add(mesh);
        }
        var ground = GameObject.CreatePrimitive(PrimitiveType.Cube);
        ground.transform.SetParent(frame.root.transform, false);
        ground.transform.SetPositionAndRotation(floor.transform.position, floor.transform.rotation);
        ground.transform.localScale = floor.transform.lossyScale;
        ground.GetComponent<Renderer>().sharedMaterial = groundMaterial;
        ground.GetComponent<Collider>().enabled = false;
        frame.root.SetActive(false);
        frame.meshes = meshes.ToArray();
        return frame;
    }

    (int magenta, int visible) Capture(PoseFrame frame, string target)
    {
        var buffer = new RenderTexture(1280, 720, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(1280, 720, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        var previousMask = preview.cullingMask;
        try
        {
            var bounds = frame.bounds;
            var extent = Mathf.Max(1.25f, bounds.size.y, bounds.size.x, bounds.size.z);
            preview.transform.position = bounds.center + new Vector3(1.0f, .28f, 1.28f) * extent;
            preview.transform.LookAt(bounds.center);
            Color32[] rendered = Render();
            File.WriteAllBytes(target, image.EncodeToPNG());
            preview.cullingMask &= ~(1 << PreviewLayer);
            var empty = Render();
            var visible = rendered.Where((pixel, i) => Different(pixel, empty[i])).Count();
            var magenta = rendered.Count(pixel => pixel.r >= 245 && pixel.b >= 245 && pixel.g <= 9);
            return (magenta, visible);
        }
        finally
        {
            preview.cullingMask = previousMask;
            RenderTexture.active = previous;
            buffer.Release();
            Destroy(buffer);
            Destroy(image);
        }

        Color32[] Render()
        {
            RenderPipeline.SubmitRenderRequest(preview, new RenderPipeline.StandardRequest { destination = buffer });
            RenderTexture.active = buffer;
            image.ReadPixels(new Rect(0, 0, 1280, 720), 0, 0);
            return image.GetPixels32();
        }

        static bool Different(Color32 a, Color32 b) =>
            Mathf.Abs(a.r - b.r) + Mathf.Abs(a.g - b.g) + Mathf.Abs(a.b - b.b) > 24;
    }
}

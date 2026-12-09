using System.IO;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class TunicCapture : MonoBehaviour
{
    public Camera view;
    public Material ground;

    public string Shoot(Transform actor, GameObject floor, string output, string filename)
    {
        const int width = 1280, height = 720;
        var buffer = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(width, height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        var stage = new GameObject("短衣落地取景");
        try
        {
            foreach (var skin in actor.GetComponentsInChildren<SkinnedMeshRenderer>())
            {
                var node = new GameObject(skin.name) { layer = 28 };
                node.transform.SetParent(stage.transform);
                node.transform.SetPositionAndRotation(skin.transform.position, skin.transform.rotation);
                node.transform.localScale = skin.transform.lossyScale;
                var baked = new Mesh();
                node.AddComponent<MeshFilter>().sharedMesh = baked;
                skin.BakeMesh(baked);
                node.AddComponent<MeshRenderer>().sharedMaterials = skin.sharedMaterials;
            }
            floor.layer = 27;
            floor.GetComponent<Renderer>().sharedMaterial = ground;
            var point = actor.position + Vector3.up * 1.4f;
            view.transform.position = point + new Vector3(.26f, 0, 1).normalized * 4.65f + Vector3.up * 1.55f;
            view.transform.LookAt(point);
            view.cullingMask = (1 << 27) | (1 << 28);
            RenderPipeline.SubmitRenderRequest(view, new RenderPipeline.StandardRequest { destination = buffer });
            RenderTexture.active = buffer;
            image.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            image.Apply();
            File.WriteAllBytes(Path.Combine(output, filename), image.EncodeToPNG());
            return filename;
        }
        finally
        {
            RenderTexture.active = previous;
            foreach (var mesh in stage.GetComponentsInChildren<MeshFilter>()) DestroyImmediate(mesh.sharedMesh);
            DestroyImmediate(stage);
            buffer.Release();
            DestroyImmediate(buffer);
            DestroyImmediate(image);
        }
    }
}

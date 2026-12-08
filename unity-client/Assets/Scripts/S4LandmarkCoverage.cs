using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

public static class S4LandmarkCoverage
{
    static readonly int CoverageId = Shader.PropertyToID("_CoverageId");
    static readonly int CoverageTransform = Shader.PropertyToID("_CoverageTransform");

    public static (int renderers, int[] tiles) Read(Camera camera, Shader shader, GameObject[] roots,
        Transform structures, Transform actor, string maskPath)
    {
        var target = RenderTexture.GetTemporary(Screen.width, Screen.height, 24, RenderTextureFormat.ARGB32,
            RenderTextureReadWrite.Linear, 1);
        var previous = RenderTexture.active;
        var image = new Texture2D(target.width, target.height, TextureFormat.RGBA32, false, true);
        var material = new Material(shader);
        Mesh actorMesh = null;
        using var commands = new CommandBuffer { name = "S4 Opaque Screen Coverage" };
        try
        {
            commands.SetRenderTarget(target);
            commands.ClearRenderTarget(true, true, Color.clear);
            var frustum = GeometryUtility.CalculateFrustumPlanes(camera);
            // 在 URP 的主相机渲染之外运行，把当前相机变换直接交给验收着色器。
            var viewProjection = GL.GetGPUProjectionMatrix(camera.projectionMatrix, true) * camera.worldToCameraMatrix;
            var groups = new List<int> { -1 };
            var properties = new MaterialPropertyBlock();
            Draw(structures, -1);
            Draw(actor, -1);
            var skin = actor.GetComponentInChildren<SkinnedMeshRenderer>();
            if (skin && Eligible(skin))
            {
                actorMesh = new Mesh();
                skin.BakeMesh(actorMesh);
                DrawMesh(skin, actorMesh, -1);
            }
            for (var index = 0; index < roots.Length; index++)
                Draw(roots[index].transform, index);
            Graphics.ExecuteCommandBuffer(commands);
            RenderTexture.active = target;
            image.ReadPixels(new Rect(0, 0, image.width, image.height), 0, 0);
            var visibleRenderers = new HashSet<int>();
            var visibleTiles = new HashSet<int>();
            var pixelData = image.GetRawTextureData<Color32>();
            var colors = roots.Select((_, index) => (Color32)Color.HSVToRGB(index * .618034f % 1, .68f, .95f)).ToArray();
            var masked = new Color32(23, 29, 32, 255);
            for (var index = 0; index < pixelData.Length; index++)
            {
                var pixel = pixelData[index];
                var id = pixel.r | (pixel.g << 8) | (pixel.b << 16);
                if (id == 0 || id >= groups.Count || groups[id] < 0)
                {
                    pixelData[index] = masked;
                    continue;
                }
                visibleRenderers.Add(id);
                visibleTiles.Add(groups[id]);
                pixelData[index] = colors[groups[id]];
            }
            File.WriteAllBytes(maskPath, image.EncodeToPNG());
            return (visibleRenderers.Count, visibleTiles.OrderBy(index => index).ToArray());

            void Draw(Transform root, int tile)
            {
                foreach (var renderer in root.GetComponentsInChildren<MeshRenderer>())
                {
                    if (!Eligible(renderer) || !renderer.TryGetComponent<MeshFilter>(out var filter) || !filter.sharedMesh)
                        continue;
                    DrawMesh(renderer, filter.sharedMesh, tile);
                }
            }

            bool Eligible(Renderer renderer) => renderer.enabled && !renderer.forceRenderingOff
                && GeometryUtility.TestPlanesAABB(frustum, renderer.bounds) && (camera.cullingMask & (1 << renderer.gameObject.layer)) != 0;

            void DrawMesh(Renderer renderer, Mesh mesh, int tile)
            {
                var materials = renderer.sharedMaterials;
                var id = groups.Count;
                groups.Add(tile);
                var value = new Vector4((id & 255) / 255f, ((id >> 8) & 255) / 255f, ((id >> 16) & 255) / 255f, 1);
                properties.SetVector(CoverageId, value);
                properties.SetMatrix(CoverageTransform, viewProjection * renderer.localToWorldMatrix);
                for (var submesh = 0; submesh < mesh.subMeshCount && submesh < materials.Length; submesh++)
                    if (materials[submesh] && materials[submesh].renderQueue <= (int)RenderQueue.GeometryLast)
                        commands.DrawMesh(mesh, renderer.localToWorldMatrix, material, submesh, 0, properties);
            }
        }
        finally
        {
            RenderTexture.active = previous;
            RenderTexture.ReleaseTemporary(target);
            Object.Destroy(material);
            Object.Destroy(image);
            if (actorMesh)
                Object.Destroy(actorMesh);
        }
    }
}

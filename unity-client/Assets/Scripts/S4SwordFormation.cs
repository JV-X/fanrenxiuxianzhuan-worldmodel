using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;

[DisallowMultipleComponent]
public sealed class S4SwordFormation : MonoBehaviour
{
    public const int SwordCount = 72;
    const int BandSize = SwordCount / 2;

    [SerializeField] GameObject swordPrototype;
    [SerializeField] Camera targetCamera;
    [SerializeField] Transform formationCenter;
    readonly Matrix4x4[] placements = new Matrix4x4[SwordCount];
    readonly Matrix4x4[] meshMatrices = new Matrix4x4[SwordCount];
    readonly List<Part> parts = new();
    readonly Dictionary<Material, Material> materials = new();

    public Transform FormationCenter
    {
        get => formationCenter ? formationCenter : transform;
        set => formationCenter = value;
    }

    public void SamplePlacements(Matrix4x4[] output, float seconds) =>
        SetPlacements(output, seconds, FormationCenter.localToWorldMatrix);

    struct Part
    {
        public Mesh mesh;
        public Material material;
        public int submesh;
        public Matrix4x4 relative;
    }

    void Awake()
    {
        if (swordPrototype)
            SetPrototype(swordPrototype);
    }

    public void SetPrototype(GameObject prototype)
    {
        if (!prototype)
            throw new ArgumentNullException(nameof(prototype));
        ReleaseMaterials();
        foreach (var filter in prototype.GetComponentsInChildren<MeshFilter>(true))
        {
            var mesh = filter.sharedMesh;
            var renderer = filter.GetComponent<MeshRenderer>();
            if (!mesh || !renderer)
                continue;
            var shared = renderer.sharedMaterials;
            for (var submesh = 0; submesh < mesh.subMeshCount && submesh < shared.Length; submesh++)
            {
                var original = shared[submesh];
                if (!original)
                    continue;
                if (!materials.TryGetValue(original, out var instanced))
                {
                    instanced = new Material(original) { enableInstancing = true };
                    materials.Add(original, instanced);
                }
                parts.Add(new Part {
                    mesh = mesh, material = instanced, submesh = submesh,
                    relative = prototype.transform.worldToLocalMatrix * filter.transform.localToWorldMatrix,
                });
            }
        }
        if (parts.Count == 0)
            throw new InvalidOperationException("飞剑原型没有可实例化的网格与材质");
    }

    public static void SetPlacements(Matrix4x4[] output, float seconds, Matrix4x4 parent)
    {
        if (output.Length != SwordCount)
            throw new ArgumentException("剑阵需要 72 个位置", nameof(output));
        for (var index = 0; index < output.Length; index++)
        {
            var band = index / BandSize;
            var angle = (index % BandSize + band * .5f) * (2f * Mathf.PI / BandSize)
                + seconds * (band == 0 ? .25f : -.32f);
            var radial = new Vector3(Mathf.Cos(angle), 0f, Mathf.Sin(angle));
            var radius = band == 0 ? 4.8f : 3.5f;
            var height = band == 0 ? 1.65f : 2.95f;
            var position = radial * radius + Vector3.up * (height + .06f * Mathf.Sin(5f * angle + seconds));
            var rotation = Quaternion.LookRotation(radial, Vector3.down);
            output[index] = parent * Matrix4x4.TRS(position, rotation, Vector3.one);
        }
    }

    public int Submit(float seconds)
    {
        SamplePlacements(placements, seconds);
        foreach (var part in parts)
        {
            for (var index = 0; index < SwordCount; index++)
                meshMatrices[index] = placements[index] * part.relative;
            var parameters = new RenderParams(part.material) {
                camera = targetCamera, layer = gameObject.layer, shadowCastingMode = ShadowCastingMode.Off,
                receiveShadows = false,
            };
            Graphics.RenderMeshInstanced(parameters, part.mesh, part.submesh, meshMatrices, SwordCount);
        }
        return parts.Count;
    }

    void LateUpdate()
    {
        if (parts.Count != 0 && SystemInfo.supportsInstancing)
            Submit(Time.time);
    }

    void ReleaseMaterials()
    {
        foreach (var material in materials.Values)
        {
            if (Application.isPlaying)
                Destroy(material);
            else
                DestroyImmediate(material);
        }
        materials.Clear();
        parts.Clear();
    }

    void OnDestroy() => ReleaseMaterials();
}

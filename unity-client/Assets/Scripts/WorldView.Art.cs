using System;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Object = UnityEngine.Object;

namespace WorldModel
{
    internal sealed partial class WorldView
    {
        private readonly GameObject nangongModel = Resources.Load<GameObject>("LocalModels/NangongWan");
        private readonly GameObject dragonModel = Resources.Load<GameObject>("LocalModels/MoJiao");
        private readonly GameObject yinyueModel = Resources.Load<GameObject>("LocalModels/Yinyue");
        private readonly GameObject pineModel = Resources.Load<GameObject>("LocalModels/Pine");
        private readonly GameObject[] rockModels =
        {
            Resources.Load<GameObject>("LocalModels/RidgeRock"),
            Resources.Load<GameObject>("LocalModels/MossRock")
        };
        private static readonly int GltfTint = Shader.PropertyToID("baseColorFactor");
        private static readonly AnimationCurve SteadySpellWidth = AnimationCurve.Constant(0, 1, 1);
        private static readonly AnimationCurve SwordTaper = new(
            new Keyframe(0, .10f), new Keyframe(.40f, 1), new Keyframe(.84f, .72f), new Keyframe(1, .035f));
        private GameObject yinyuePreview;
        private Vector3 previewCenter;
        private Vector3 previewFacing;
        private float previewStarted;
        private (Transform Bone, Quaternion BindRotation, float Phase)[] foxLegs;
        private Transform foxTail;
        private Quaternion foxTailRest;

        // Tripo normalizes unit size and puts the origin near the center of the asset.
        private static bool PlaceModel(GameObject asset, Transform parent, float size, bool byLength,
            float yaw, out Renderer[] renderers)
        {
            renderers = Array.Empty<Renderer>();
            if (asset == null)
                return false;

            GameObject instance = Object.Instantiate(asset, parent, false);
            instance.name = asset.name;
            renderers = instance.GetComponentsInChildren<Renderer>();
            if (renderers.Length == 0)
            {
                Object.Destroy(instance);
                return false;
            }

            instance.transform.localRotation = Quaternion.Euler(0, yaw, 0);
            Bounds bounds = ModelBounds(renderers[0], parent);
            foreach (Renderer renderer in renderers)
                bounds.Encapsulate(ModelBounds(renderer, parent));

            float extent = byLength ? Mathf.Max(bounds.size.x, bounds.size.z) : bounds.size.y;
            if (extent <= 0.001f)
            {
                Object.Destroy(instance);
                return false;
            }

            float scale = size / extent;
            Vector3 bottom = new(bounds.center.x, bounds.min.y, bounds.center.z);
            instance.transform.localPosition = -bottom * scale;
            instance.transform.localScale = Vector3.one * scale;
            return true;
        }

        private static Bounds ModelBounds(Renderer renderer, Transform parent)
        {
            Bounds mesh = renderer is SkinnedMeshRenderer skin && skin.sharedMesh != null
                ? skin.sharedMesh.bounds : renderer.localBounds;
            var matrix = parent.worldToLocalMatrix * renderer.localToWorldMatrix;
            var bounds = new Bounds(matrix.MultiplyPoint3x4(mesh.center), Vector3.zero);
            for (int i = 0; i < 8; i++)
            {
                var corner = new Vector3((i & 1) == 0 ? mesh.min.x : mesh.max.x,
                    (i & 2) == 0 ? mesh.min.y : mesh.max.y, (i & 4) == 0 ? mesh.min.z : mesh.max.z);
                bounds.Encapsulate(matrix.MultiplyPoint3x4(corner));
            }
            return bounds;
        }

        private bool CreateEncounterArt(Actor actor, string id)
        {
            bool dragon = id == "mo-jiao";
            GameObject model = dragon ? dragonModel : id == "nangong-wan" ? nangongModel : null;
            if (!PlaceModel(model, actor.Root.transform, dragon ? 3.6f : 1.68f, dragon,
                    dragon ? 0 : 90, out Renderer[] renderers))
                return false;
            actor.MarkerAnchor = renderers[0];
            actor.IsDragon = dragon;
            if (dragon && renderers[0] is SkinnedMeshRenderer skin)
            {
                string[] names = { "tripo::Tail_0", "tripo::Tail_1", "tripo::Tail_2", "bone_4" };
                var chain = new System.Collections.Generic.List<(Transform, Quaternion)>();
                foreach (string name in names)
                {
                    Transform bone = Array.Find(skin.bones, bone => bone.name == name);
                    if (bone != null)
                        chain.Add((bone, bone.localRotation));
                }
                actor.DragonChain = chain.ToArray();
            }
            else if (!dragon)
            {
                property.Clear();
                property.SetColor(GltfTint, new Color(1.24f, 1.04f, 0.90f));
                foreach (Renderer renderer in renderers)
                    renderer.SetPropertyBlock(property);
                actor.Art = actor.Root.transform.GetChild(0);
                actor.ArtRest = actor.Art.localScale;
            }
            return true;
        }

        private static void PoseDragon(Actor actor, bool alive, bool swimming, float time)
        {
            if (actor.DragonChain == null)
                return;
            for (int i = 0; i < actor.DragonChain.Length; i++)
            {
                var (bone, bindRotation) = actor.DragonChain[i];
                Vector3 axis = bone.parent.InverseTransformDirection(alive ? Vector3.up : actor.Root.transform.right);
                float angle = alive ? Mathf.Sin(time * (swimming ? 4.1f : 1.9f) - i * .88f) * (swimming ? 6f : 2.3f)
                    : (i == actor.DragonChain.Length - 1 ? 23 : 0);
                bone.localRotation = Quaternion.AngleAxis(angle, axis) * bindRotation;
            }
        }

        private bool AddRock(Vector3 point, int index, float yaw)
        {
            GameObject model = rockModels[index];
            if (model == null)
                return false;
            var rockRoot = new GameObject("山石");
            rockRoot.transform.SetParent(root.transform, false);
            if (!PlaceModel(model, rockRoot.transform, index == 0 ? 1.48f : 1.22f, true, yaw, out _))
            {
                Object.Destroy(rockRoot);
                return false;
            }
            rockRoot.transform.position = point - Vector3.up * 0.09f;
            return true;
        }

        public bool PlaceYinyuePreview(JObject initial)
        {
            if (yinyueModel == null || initial["entities"]?["han-li"] is not JObject player)
                return false;
            yinyuePreview = new GameObject("银月");
            yinyuePreview.transform.SetParent(root.transform, false);
            if (!PlaceModel(yinyueModel, yinyuePreview.transform, 0.80f, false, 90, out Renderer[] renderers))
            {
                Object.Destroy(yinyuePreview);
                yinyuePreview = null;
                return false;
            }
            foxTail = null;
            var legs = new System.Collections.Generic.List<(Transform, Quaternion, float)>();
            if (renderers[0] is SkinnedMeshRenderer skin)
                foreach (Transform bone in skin.bones)
                {
                    if (bone.name == "bone_34")
                    {
                        foxTail = bone;
                        foxTailRest = bone.localRotation;
                    }
                    if (bone.name is "tripo::0_Right_Limb_0" or "tripo::0_Left_Limb_1"
                        or "tripo::1_Right_Limb_0" or "tripo::1_Left_Limb_1")
                    {
                        bool alternate = bone.name is "tripo::0_Right_Limb_0" or "tripo::1_Left_Limb_1";
                        legs.Add((bone, bone.localRotation, alternate ? 0 : Mathf.PI));
                    }
                }
            foxLegs = legs.ToArray();
            Vector3 forward = Vector3.ProjectOnPlane(player["direction"].Point(Vector3.forward), Vector3.up).normalized;
            Vector3 right = Vector3.Cross(Vector3.up, forward);
            previewFacing = -forward;
            previewCenter = player["position"].Point() + forward * 3.3f + right * 1.15f;
            previewStarted = Time.unscaledTime;
            UpdateYinyuePreview();
            return true;
        }

        private void UpdateYinyuePreview()
        {
            if (yinyuePreview == null)
                return;
            float time = Mathf.Max(0, Time.unscaledTime - previewStarted);
            float t = Mathf.Clamp01((time % 14f - 5f) / 4f);
            float loop = (Mathf.Floor(time / 14f) + t) * Mathf.PI;
            Vector3 offset = new(Mathf.Sin(loop) * 0.68f, 0, Mathf.Cos(loop) * 0.68f);
            Vector3 position = previewCenter + offset;
            if (terrainCollider.Raycast(new Ray(position + Vector3.up * 50, Vector3.down), out RaycastHit hit, 100))
                position.y = hit.point.y;
            yinyuePreview.transform.SetPositionAndRotation(position,
                Quaternion.LookRotation(t == 0 && time < 5 ? previewFacing :
                    new Vector3(Mathf.Cos(loop), 0, -Mathf.Sin(loop))));
            if (foxTail != null)
                foxTail.localRotation = foxTailRest * Quaternion.Euler(0, 0, Mathf.Sin(time * 3.6f) * 13);
            float stride = Mathf.SmoothStep(0, 1, Mathf.Min(t, 1 - t) * 14);
            foreach (var leg in foxLegs)
                leg.Bone.localRotation = leg.BindRotation * Quaternion.Euler(Mathf.Sin(time * 8.1f + leg.Phase) * 13 * stride, 0, 0);
        }

        private static void SetGroundArt(Material material)
        {
            var soil = Resources.Load<Texture2D>("LocalModels/Soil");
            var grass = Resources.Load<Texture2D>("LocalModels/Grass");
            var stone = Resources.Load<Texture2D>("LocalModels/Rock");
            if (soil == null || grass == null || stone == null)
                return;
            material.SetTexture("_Soil", soil);
            material.SetTexture("_Grass", grass);
            material.SetTexture("_Rock", stone);
            material.SetFloat("_UseArt", 1);
        }

        private ParticleSystem CreateSwordSparks()
        {
            var effect = new GameObject("剑气命中");
            effect.transform.SetParent(root.transform, false);
            var sparks = effect.AddComponent<ParticleSystem>();
            sparks.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
            var main = sparks.main;
            main.loop = false;
            main.playOnAwake = false;
            main.startLifetime = new ParticleSystem.MinMaxCurve(.11f, .28f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(1.8f, 5.6f);
            main.startSize = new ParticleSystem.MinMaxCurve(.025f, .073f);
            main.startColor = Hex("9cefd5");
            main.gravityModifier = .35f;
            main.simulationSpace = ParticleSystemSimulationSpace.World;
            var emission = sparks.emission;
            emission.enabled = false;
            var shape = sparks.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = .04f;
            var renderer = effect.GetComponent<ParticleSystemRenderer>();
            renderer.sharedMaterial = sword;
            renderer.renderMode = ParticleSystemRenderMode.Stretch;
            renderer.velocityScale = .12f;
            renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            return sparks;
        }
    }
}

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

public static partial class S4LandmarkLab
{
    [Serializable]
    sealed class CoreCharacterInput
    {
        public string model, title, site, sha256;
    }

    static void PlaceCoreCharacters(S4LandmarkCombined combined, CoreCharacterInput[] entries,
        S4LandmarkHanLiDisplay.MotionSource[] sources)
    {
        if (entries == null || entries.Length == 0) return;
        var motionNames = new[] { "idle", "walk", "run", "jump", "sword-swing", "hit-reaction" };
        if (sources == null || !sources.Select(source => source.name).SequenceEqual(motionNames))
            throw new InvalidOperationException("合体核心角色缺少完整动作输入。");
        using var digest = SHA256.Create();
        var path = Root + "/Generated/Core motion.controller";
        AssetDatabase.DeleteAsset(path);
        var controller = AnimatorController.CreateAnimatorControllerAtPath(path);
        var machine = controller.layers[0].stateMachine;
        foreach (var source in sources)
        {
            var clip = ReadHanLiClip($"{Root}/Imports/core-{source.name}.fbx", source.sha256, digest);
            var state = machine.AddState(source.name);
            state.motion = clip;
            if (source.name == "idle")
                machine.defaultState = state;
        }
        combined.coreMotionSources = sources;
        combined.coreActors = entries.Select(entry =>
        {
            var sha = BitConverter.ToString(digest.ComputeHash(File.ReadAllBytes($"{Root}/Imports/{entry.model}.glb")))
                .Replace("-", "").ToLowerInvariant();
            if (sha != entry.sha256)
                throw new InvalidOperationException($"{entry.title} 合体模型指纹不一致。");
            var tile = combined.tiles.Single(item => item.id == entry.site);
            // 黄枫谷群演占东北站位，神手谷与外海传送殿共享路口。
            var direction = tile.id is "yellow-maple-terrace" or "shenshou-valley" ? -1f : 1f;
            Physics.SyncTransforms();
            var ground = new RaycastHit();
            var found = new[] { 4.2f, -4.2f, 5.5f, -5.5f }.Any(side =>
                Physics.Raycast(tile.junction + new Vector3(side * direction, 2f, 2f * direction),
                    Vector3.down, out ground, 4f, 1 << SolidLayer));
            if (!found) throw new InvalidOperationException($"{entry.title} 缺少合体地面。");
            var stand = new GameObject(entry.title).transform;
            stand.SetParent(tile.root.transform, true);
            stand.position = ground.point;
            var model = Fixture(Load(entry.model), stand, Vector3.zero);
            var skins = model.GetComponentsInChildren<SkinnedMeshRenderer>();
            var bones = skins.SelectMany(part => part.bones).Distinct().ToDictionary(bone => bone.name);
            var forward = Vector3.Cross(Vector3.up, bones["Right_UpperLeg"].position - bones["Left_UpperLeg"].position).normalized;
            if (Vector3.Dot(bones["Right_Toes"].position - bones["Right_Foot"].position, forward) < 0)
                forward = -forward;
            model.transform.rotation = Quaternion.FromToRotation(forward, Vector3.forward);
            var scratch = new Mesh();
            var lowest = float.PositiveInfinity;
            foreach (var skin in skins)
            {
                skin.BakeMesh(scratch);
                lowest = Mathf.Min(lowest, scratch.vertices.Min(point => skin.transform.TransformPoint(point).y));
            }
            UnityEngine.Object.DestroyImmediate(scratch);
            model.transform.position += Vector3.up * (ground.point.y - lowest);
            var animator = S0HumanoidPose.EnsureAvatar(model.transform, Root + $"/Generated/{entry.model}-avatar.asset");
            if (!animator || !animator.avatar.isValid || !animator.avatar.isHuman)
                throw new InvalidOperationException($"{entry.title} 合体待机骨架无效。");
            animator.runtimeAnimatorController = controller;
            animator.applyRootMotion = false;
            animator.cullingMode = AnimatorCullingMode.CullUpdateTransforms;
            stand.rotation = Quaternion.Euler(0, 180, 0);
            return new S4LandmarkCombined.CoreActor
            {
                model = stand.gameObject, animator = animator, id = entry.model,
                title = entry.title, site = entry.site, sha256 = sha,
            };
        }).ToArray();
    }

    static void ValidateCharacterSpacing(S4LandmarkCombined combined)
    {
        const float minimumDistance = 2f;
        var stands = combined.coreActors.Select(actor => (title: actor.title, position: actor.model.transform.position)).ToList();
        if (combined.crowdSample)
            stands.Add(("黄枫谷男群演", combined.crowdSample.transform.position));

        var overlaps = new List<string>();
        for (var first = 0; first < stands.Count; first++)
        for (var second = first + 1; second < stands.Count; second++)
        {
            var delta = stands[first].position - stands[second].position;
            var distance = new Vector2(delta.x, delta.z).magnitude;
            if (distance < minimumDistance)
                overlaps.Add($"{stands[first].title}与{stands[second].title}相距 {distance:F2} 米");
        }
        if (overlaps.Count > 0)
            throw new InvalidOperationException($"合体角色站位的水平距离须至少 {minimumDistance} 米。{string.Join("；", overlaps)}。");
    }
}

using System;
using System.Linq;
using Newtonsoft.Json.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using Object = UnityEngine.Object;

namespace S3
{
    public static class S3SwordContactCheck
    {
        public static void Run()
        {
            S3SceneBuilder.Prepare();
            var host = new GameObject("Sword contact check");
            var surface = new Material(Shader.Find("S3/Terrain"));
            var scratch = new Mesh();
            var graph = PlayableGraph.Create("Sword contact check");
            try
            {
                using var views = new S3WorldViews(host.transform, Shader.Find("Universal Render Pipeline/Lit"), surface);
                var viewRoot = host.transform.Find("World views");
                var hero = viewRoot.Find("Han Li");
                var sword = viewRoot.Find("Flying sword");
                hero.gameObject.SetActive(true);
                var animator = hero.GetComponentInChildren<Animator>();
                var clip = animator.runtimeAnimatorController.animationClips.Single(value => value.name == "sword-stance");
                var animation = AnimationClipPlayable.Create(graph, clip);
                var output = AnimationPlayableOutput.Create(graph, clip.name, animator);
                output.SetSourcePlayable(animation);
                graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
                graph.Play();

                var state = new JObject { ["stance"] = "flying", ["health"] = 100, ["half"] = new JArray(.32f, .875f, .32f),
                    ["acc"] = new JArray(0, 0, 0) };
                var colliders = sword.GetComponentsInChildren<MeshCollider>(true);
                S3BridgeCheck.Require(colliders.Length > 0, "飞剑缺少正式剑面");
                var skins = hero.GetComponentsInChildren<SkinnedMeshRenderer>();
                var left = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
                var right = animator.GetBoneTransform(HumanBodyBones.RightFoot);
                var leftToe = animator.GetBoneTransform(HumanBodyBones.LeftToes);
                var rightToe = animator.GetBoneTransform(HumanBodyBones.RightToes);
                var min = float.PositiveInfinity;
                var max = float.NegativeInfinity;
                var frames = 0;
                foreach (var origin in new[] { new Vector3(64, 15, -64), new Vector3(-5231, 160, 3920) })
                {
                    foreach (var yaw in new[] { 0f, 53f, 155f })
                    {
                        hero.rotation = Quaternion.Euler(0, yaw, 0);
                        for (var sample = 0; sample < 8; sample++)
                        {
                            var time = clip.length * sample / 8f;
                            animation.SetTime(time);
                            graph.Evaluate(0);
                            views.RenderPlayer(origin, state, Vector3.zero, Vector3.zero, time);
                            Physics.SyncTransforms();
                            var gaps = Probe(skins, scratch, colliders, left, right, leftToe, rightToe);
                            Debug.Log($"S3_SWORD_CONTACT origin={origin} yaw={yaw} t={time:F3} left_m={gaps.left:F6} right_m={gaps.right:F6}");
                            min = Mathf.Min(min, gaps.left, gaps.right);
                            max = Mathf.Max(max, gaps.left, gaps.right);
                            frames++;
                        }
                    }
                }
                Debug.Log($"S3_SWORD_CONTACT_SUMMARY frames={frames} min_m={min:F6} max_m={max:F6}");
                S3BridgeCheck.Require(min >= -.001f && max <= .002f, "鞋底与实际剑面须保持 1 毫米内穿入、2 毫米内净空");
                Debug.Log("S3_SWORD_CONTACT_PASS");
            }
            finally
            {
                graph.Destroy();
                Object.DestroyImmediate(scratch);
                Object.DestroyImmediate(surface);
                Object.DestroyImmediate(host);
            }
        }

        static (float left, float right) Probe(SkinnedMeshRenderer[] renderers, Mesh scratch, MeshCollider[] sword,
            Transform left, Transform right, Transform leftToe, Transform rightToe)
        {
            var minimum = new[] { float.PositiveInfinity, float.PositiveInfinity };
            foreach (var renderer in renderers)
            {
                if (!renderer.sharedMesh || !renderer.sharedMesh.isReadable) continue;
                renderer.BakeMesh(scratch);
                var vertices = scratch.vertices;
                var bones = renderer.bones;
                var weights = renderer.sharedMesh.GetAllBoneWeights();
                var counts = renderer.sharedMesh.GetBonesPerVertex();
                var cursor = 0;
                for (var i = 0; i < counts.Length; i++)
                {
                    var leftWeight = 0f;
                    var rightWeight = 0f;
                    for (var j = 0; j < counts[i]; j++, cursor++)
                    {
                        var weight = weights[cursor];
                        var bone = bones[weight.boneIndex];
                        if (bone == left || bone == leftToe) leftWeight += weight.weight;
                        if (bone == right || bone == rightToe) rightWeight += weight.weight;
                    }
                    if (Mathf.Max(leftWeight, rightWeight) < .65f) continue;
                    var point = renderer.transform.TransformPoint(vertices[i]);
                    var ray = new Ray(point + Vector3.up * .4f, Vector3.down);
                    var side = leftWeight >= rightWeight ? 0 : 1;
                    foreach (var collider in sword)
                        if (collider.Raycast(ray, out var hit, 1f))
                            minimum[side] = Mathf.Min(minimum[side], point.y - hit.point.y);
                }
            }
            return (minimum[0], minimum[1]);
        }
    }
}

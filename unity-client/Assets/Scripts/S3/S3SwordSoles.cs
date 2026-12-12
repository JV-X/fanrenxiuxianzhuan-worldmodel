using System.Collections.Generic;
using System.Linq;
using UnityEngine;

namespace S3
{
    sealed class S3SwordSoles
    {
        const float SampleSpacing = .008f;
        const float SoleBand = .035f;
        readonly MeshSoles[] meshes;

        public S3SwordSoles(Animator animator)
        {
            var left = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
            var right = animator.GetBoneTransform(HumanBodyBones.RightFoot);
            var leftToe = animator.GetBoneTransform(HumanBodyBones.LeftToes);
            var rightToe = animator.GetBoneTransform(HumanBodyBones.RightToes);
            meshes = animator.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                .Where(renderer => renderer.sharedMesh && renderer.sharedMesh.isReadable)
                .Select(renderer => new MeshSoles(renderer, left, right, leftToe, rightToe))
                .Where(mesh => mesh.HasSamples).ToArray();
        }

        public (float left, float right) Clearances(Collider[] sword)
        {
            var left = float.PositiveInfinity;
            var right = float.PositiveInfinity;
            foreach (var mesh in meshes)
                mesh.Measure(sword, ref left, ref right);
            return (left, right);
        }

        sealed class MeshSoles
        {
            readonly Transform[] bones;
            readonly Matrix4x4[] bindPoses, poses;
            readonly Sample[] left, right;

            public bool HasSamples => left.Length + right.Length > 0;

            public MeshSoles(SkinnedMeshRenderer renderer, Transform leftFoot, Transform rightFoot,
                Transform leftToe, Transform rightToe)
            {
                var mesh = renderer.sharedMesh;
                bones = renderer.bones;
                bindPoses = mesh.bindposes;
                poses = new Matrix4x4[bindPoses.Length];
                var vertices = mesh.vertices;
                var weights = mesh.boneWeights;
                var leftPoints = new List<Sample>();
                var rightPoints = new List<Sample>();
                var toWorld = renderer.transform.localToWorldMatrix;
                for (var i = 0; i < weights.Length; i++)
                {
                    var weight = weights[i];
                    var leftWeight = WeightFor(weight, leftFoot, leftToe);
                    var rightWeight = WeightFor(weight, rightFoot, rightToe);
                    if (Mathf.Max(leftWeight, rightWeight) < .65f) continue;
                    var sample = new Sample(vertices[i], weight, toWorld.MultiplyPoint3x4(vertices[i]));
                    (leftWeight >= rightWeight ? leftPoints : rightPoints).Add(sample);
                }
                left = Thin(leftPoints);
                right = Thin(rightPoints);
            }

            float WeightFor(BoneWeight weight, Transform foot, Transform toe) =>
                Contribution(weight.boneIndex0, weight.weight0, foot, toe)
                + Contribution(weight.boneIndex1, weight.weight1, foot, toe)
                + Contribution(weight.boneIndex2, weight.weight2, foot, toe)
                + Contribution(weight.boneIndex3, weight.weight3, foot, toe);

            float Contribution(int index, float weight, Transform foot, Transform toe) =>
                weight > 0 && index < bones.Length && bones[index] && (bones[index] == foot || bones[index] == toe)
                    ? weight : 0;

            static Sample[] Thin(List<Sample> points)
            {
                if (points.Count == 0) return System.Array.Empty<Sample>();
                var ceiling = points.Min(sample => sample.BasePoint.y) + SoleBand;
                // 鞋底每小块保留最低点，脊部与独立弯曲的鞋尖各自取样。
                var cells = new Dictionary<(int x, int z, int bone), Sample>();
                foreach (var sample in points)
                {
                    var point = sample.BasePoint;
                    if (point.y > ceiling) continue;
                    var key = (Mathf.FloorToInt(point.x / SampleSpacing), Mathf.FloorToInt(point.z / SampleSpacing),
                        sample.Weight.boneIndex0);
                    if (!cells.TryGetValue(key, out var earlier) || point.y < earlier.BasePoint.y)
                        cells[key] = sample;
                }
                return cells.Values.ToArray();
            }

            public void Measure(Collider[] sword, ref float leftGap, ref float rightGap)
            {
                for (var i = 0; i < poses.Length; i++)
                    if (bones[i]) poses[i] = bones[i].localToWorldMatrix * bindPoses[i];
                leftGap = Measure(left, sword, leftGap);
                rightGap = Measure(right, sword, rightGap);
            }

            float Measure(Sample[] samples, Collider[] sword, float gap)
            {
                foreach (var sample in samples)
                {
                    var weight = sample.Weight;
                    var vertex = sample.Vertex;
                    var point = Weighted(vertex, weight.boneIndex0, weight.weight0)
                        + Weighted(vertex, weight.boneIndex1, weight.weight1)
                        + Weighted(vertex, weight.boneIndex2, weight.weight2)
                        + Weighted(vertex, weight.boneIndex3, weight.weight3);
                    var ray = new Ray(point + Vector3.up * .4f, Vector3.down);
                    foreach (var surface in sword)
                        if (surface.Raycast(ray, out var hit, 1f)) gap = Mathf.Min(gap, point.y - hit.point.y);
                }
                return gap;
            }

            Vector3 Weighted(Vector3 vertex, int index, float weight) =>
                weight > 0 ? poses[index].MultiplyPoint3x4(vertex) * weight : Vector3.zero;

            readonly struct Sample
            {
                public readonly Vector3 Vertex, BasePoint;
                public readonly BoneWeight Weight;

                public Sample(Vector3 vertex, BoneWeight weight, Vector3 basePoint)
                {
                    Vertex = vertex;
                    Weight = weight;
                    BasePoint = basePoint;
                }
            }
        }
    }
}

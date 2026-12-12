using UnityEngine;

namespace S3
{
    public sealed class S3Feet
    {
        readonly Foot left, right;
        readonly Transform hips;
        readonly S3SwordSoles swordSoles;
        public Vector3 Center => (left.Position + right.Position) * .5f;
        public Vector3 Line => Vector3.ProjectOnPlane(right.Position - left.Position, Vector3.up);
        public float HighestSole => Mathf.Max(left.SoleHeight, right.SoleHeight);

        public S3Feet(Animator body)
        {
            var leftFoot = body.GetBoneTransform(HumanBodyBones.LeftFoot);
            var rightFoot = body.GetBoneTransform(HumanBodyBones.RightFoot);
            var offsets = S0FootGrounding.MeasureSoleOffsets(body.transform, body, leftFoot, rightFoot);
            left = new Foot(body, HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot, offsets.left);
            right = new Foot(body, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot, offsets.right);
            hips = body.GetBoneTransform(HumanBodyBones.Hips);
            swordSoles = new S3SwordSoles(body);
        }

        public void Crouch(float depth)
        {
            if (!hips) return;
            var leftTarget = left.Position;
            var rightTarget = right.Position;
            hips.position -= Vector3.up * depth;
            left.Plant(leftTarget);
            right.Plant(rightTarget);
        }

        public void Place()
        {
            left.Place();
            right.Place();
        }

        public void PlaceOnSword(Transform sword, Collider[] surfaces, float height)
        {
            var (leftGap, rightGap) = swordSoles.Clearances(surfaces);
            if (!float.IsFinite(leftGap) || !float.IsFinite(rightGap))
            {
                left.PlaceOnSword(surfaces, height);
                right.PlaceOnSword(surfaces, height);
                return;
            }

            // 剑面贴住位置较高的鞋底，另一条腿轻抬，避免要求绷直的腿继续向下伸长。
            const float Clearance = .0006f;
            var higherGap = Mathf.Max(leftGap, rightGap);
            left.Plant(left.Position + Vector3.up * Mathf.Min(higherGap - leftGap, .17f));
            right.Plant(right.Position + Vector3.up * Mathf.Min(higherGap - rightGap, .17f));
            sword.position += Vector3.up * (higherGap - Clearance);
        }

        readonly struct Foot
        {
            readonly Transform ankle;
            readonly S0ShoeIk solver;
            readonly float soleOffset;
            public Vector3 Position => ankle ? ankle.position : Vector3.zero;
            public float SoleHeight => Position.y - soleOffset;
            public void Plant(Vector3 target)
            {
                if (ankle) solver.Place(target - ankle.position);
            }

            public Foot(Animator body, HumanBodyBones hip, HumanBodyBones knee, HumanBodyBones foot, float offset)
            {
                ankle = body.GetBoneTransform(foot);
                solver = new S0ShoeIk(body, hip, knee, foot);
                soleOffset = offset;
            }

            public void Place()
            {
                if (!ankle) return;
                if (Physics.Raycast(ankle.position + Vector3.up * .18f, Vector3.down, out var hit, .38f,
                    Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore))
                    Place(hit.point.y, allowLowering: false);
            }

            public void Place(float height, bool allowLowering = true)
            {
                if (!ankle) return;
                var delta = height + soleOffset - ankle.position.y;
                if (delta > 0 || allowLowering)
                    solver.Place(Vector3.up * Mathf.Clamp(delta, -.13f, .17f));
            }

            public void PlaceOnSword(Collider[] surfaces, float fallback)
            {
                if (!ankle) return;
                var ray = new Ray(ankle.position + Vector3.up * .4f, Vector3.down);
                var height = float.NegativeInfinity;
                foreach (var surface in surfaces)
                    if (surface.Raycast(ray, out var hit, 1.2f)) height = Mathf.Max(height, hit.point.y);
                Place(float.IsNegativeInfinity(height) ? fallback : height);
            }
        }
    }
}

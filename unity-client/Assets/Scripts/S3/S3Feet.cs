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

        // 两段动作重定向后踝骨会绕小腿扭转近直角。保留原片的膝、踝轨迹，
        // 用角色初始鞋底坐标和当帧小腿摆角重建足部方向，避免左右鞋互为镜像。
        public void AlignStride(Animator animator, Quaternion facing, Vector3 ground)
        {
            var current = animator.GetCurrentAnimatorStateInfo(0);
            float run = current.IsName("Base Layer.run") ? 1 : 0;
            float swim = current.IsName("Base Layer.swim") ? 1 : 0;
            if (animator.IsInTransition(0))
            {
                var next = animator.GetNextAnimatorStateInfo(0);
                var t = animator.GetAnimatorTransitionInfo(0).normalizedTime;
                run = Mathf.Lerp(run, next.IsName("Base Layer.run") ? 1 : 0, t);
                swim = Mathf.Lerp(swim, next.IsName("Base Layer.swim") ? 1 : 0, t);
            }
            if (run + swim < .001f) return;
            left.Align(facing, ground.y, run, swim);
            right.Align(facing, ground.y, run, swim);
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
            readonly Transform ankle, shin;
            readonly Quaternion resting;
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
                shin = body.GetBoneTransform(knee);
                resting = ankle ? Quaternion.Inverse(body.transform.rotation) * ankle.rotation : Quaternion.identity;
                solver = new S0ShoeIk(body, hip, knee, foot);
                soleOffset = offset;
            }

            public void Align(Quaternion facing, float floor, float run, float swim)
            {
                if (!ankle || !shin) return;
                var leg = Quaternion.Inverse(facing) * (ankle.position - shin.position);
                var swing = Mathf.Atan2(-leg.z, -leg.y) * Mathf.Rad2Deg;
                // 落脚时鞋底回平，后蹬时随小腿提踵。游泳时绷脚向后，允许脚背随打水起伏。
                var lift = Mathf.InverseLerp(.015f, .16f, ankle.position.y - floor - soleOffset);
                var stride = Mathf.Clamp(swing + 14, -9, 92) * lift;
                var kick = Mathf.Clamp(123 + (swing - 90) * .55f, 104, 148);
                var pitch = (stride * run + kick * swim) / (run + swim);
                var target = facing * Quaternion.AngleAxis(pitch, Vector3.right) * resting;
                ankle.rotation = Quaternion.Slerp(ankle.rotation, target, run + swim);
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

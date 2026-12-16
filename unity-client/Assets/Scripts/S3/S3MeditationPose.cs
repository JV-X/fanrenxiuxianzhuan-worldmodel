using UnityEngine;

namespace S3
{
    // 在当前帧的待机动作和衣摆风动之后叠加坐姿，保持角色根节点和物理位置不变。
    sealed class S3MeditationPose
    {
        readonly Transform hips, spine;
        readonly Side left, right;
        float weight;

        public S3MeditationPose(Animator actor, Transform root)
        {
            hips = actor.GetBoneTransform(HumanBodyBones.Hips);
            spine = actor.GetBoneTransform(HumanBodyBones.Spine);
            var bones = root.GetComponentsInChildren<Transform>(true);
            left = new Side(actor, bones, true);
            right = new Side(actor, bones, false);
        }

        public void Reset() => weight = 0;

        public void Apply(bool sitting, Vector3 ground, Quaternion facing, float now)
        {
            weight = Mathf.MoveTowards(weight, sitting ? 1 : 0, Time.deltaTime / (sitting ? .65f : .36f));
            if (weight <= 0 || !hips || !spine) return;
            float blend = Mathf.SmoothStep(0, 1, weight);
            var leftFoot = left.Ankle.position;
            var rightFoot = right.Ankle.position;
            hips.position = Vector3.Lerp(hips.position, ground + Vector3.up * .20f, blend);
            float breath = Mathf.Sin(now * 1.45f);
            spine.rotation = Quaternion.AngleAxis((3f + 1.4f * breath) * blend, facing * Vector3.right) * spine.rotation;
            left.Fold(ground, facing, leftFoot, blend);
            right.Fold(ground, facing, rightFoot, blend);
        }

        sealed class Side
        {
            readonly Transform thigh, knee, upperArm, elbow, wrist, hem, hemTip;
            readonly float sign;
            public readonly Transform Ankle;

            public Side(Animator actor, Transform[] bones, bool left)
            {
                sign = left ? -1 : 1;
                thigh = actor.GetBoneTransform(left ? HumanBodyBones.LeftUpperLeg : HumanBodyBones.RightUpperLeg);
                knee = actor.GetBoneTransform(left ? HumanBodyBones.LeftLowerLeg : HumanBodyBones.RightLowerLeg);
                Ankle = actor.GetBoneTransform(left ? HumanBodyBones.LeftFoot : HumanBodyBones.RightFoot);
                upperArm = actor.GetBoneTransform(left ? HumanBodyBones.LeftUpperArm : HumanBodyBones.RightUpperArm);
                elbow = actor.GetBoneTransform(left ? HumanBodyBones.LeftLowerArm : HumanBodyBones.RightLowerArm);
                wrist = actor.GetBoneTransform(left ? HumanBodyBones.LeftHand : HumanBodyBones.RightHand);
                var prefix = left ? "hem_left_" : "hem_right_";
                hem = System.Array.Find(bones, bone => bone.name == prefix + "01");
                hemTip = System.Array.Find(bones, bone => bone.name == prefix + "03");
            }

            public void Fold(Vector3 ground, Quaternion facing, Vector3 planted, float blend)
            {
                var side = facing * Vector3.right * sign;
                var forward = facing * Vector3.forward;
                // 左右脚一前一后，膝盖打开。收腿时脚踝沿地面滑动，避免先把鞋子压进地里。
                var ankle = ground + forward * (.43f + sign * .055f) + Vector3.up * .115f;
                var sole = Ankle.rotation;
                Reach(thigh, knee, Ankle, Vector3.Lerp(planted, ankle, blend),
                    Vector3.Lerp(forward, side + Vector3.up * .15f, blend));
                Ankle.rotation = Quaternion.AngleAxis(-sign * 76f * blend, Vector3.up) * sole;
                var palm = ground + forward * .31f + side * .205f + Vector3.up * .32f;
                Reach(upperArm, elbow, wrist, Vector3.Lerp(wrist.position, palm, blend),
                    side * .5f - forward - Vector3.up);
                if (hem && hemTip)
                {
                    var drape = forward + side * .47f - Vector3.up * .22f;
                    var lift = Quaternion.FromToRotation(hemTip.position - hem.position, drape);
                    hem.rotation = Quaternion.Slerp(Quaternion.identity, lift, blend) * hem.rotation;
                }
            }

            // 根据实际骨长解两段肢体，目标不可达时只限制伸展，不缩放骨骼。
            static void Reach(Transform start, Transform joint, Transform end, Vector3 target, Vector3 pole)
            {
                var upper = joint.position - start.position;
                var lower = end.position - joint.position;
                var delta = target - start.position;
                float a = upper.magnitude, b = lower.magnitude;
                if (a < .001f || b < .001f || delta.sqrMagnitude < .000001f) return;
                var axis = delta.normalized;
                var bend = Vector3.ProjectOnPlane(pole, axis).normalized;
                if (bend == Vector3.zero) return;
                float reach = Mathf.Clamp(delta.magnitude, Mathf.Abs(a - b) + .0001f, a + b - .0001f);
                float along = (a * a + reach * reach - b * b) / (2 * reach);
                var desired = axis * along + bend * Mathf.Sqrt(Mathf.Max(0, a * a - along * along));
                start.rotation = Quaternion.FromToRotation(upper, desired) * start.rotation;
                joint.rotation = Quaternion.FromToRotation(end.position - joint.position, axis * reach - desired) * joint.rotation;
            }
        }
    }
}

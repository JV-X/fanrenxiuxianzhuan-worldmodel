using UnityEngine;

namespace S3
{
    public sealed class S3Feet
    {
        readonly Foot left, right;

        public S3Feet(Animator body)
        {
            left = new Foot(body, HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot);
            right = new Foot(body, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot);
        }

        public void Place()
        {
            left.Place();
            right.Place();
        }

        public void PlaceOnSword(float height)
        {
            left.Place(height);
            right.Place(height);
        }

        readonly struct Foot
        {
            readonly Transform ankle;
            readonly S0ShoeIk solver;

            public Foot(Animator body, HumanBodyBones hip, HumanBodyBones knee, HumanBodyBones foot)
            {
                ankle = body.GetBoneTransform(foot);
                solver = new S0ShoeIk(body, hip, knee, foot);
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
                const float soleOffset = .069f;
                var delta = height + soleOffset - ankle.position.y;
                if (delta > 0 || allowLowering)
                    solver.Place(Vector3.up * Mathf.Clamp(delta, -.13f, .17f));
            }
        }
    }
}

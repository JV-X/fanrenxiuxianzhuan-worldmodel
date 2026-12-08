using System.Linq;
using UnityEngine;

internal sealed class S4LandmarkHanLiFeet
{
    const int GroundLayers = 1 << 8;
    const float SoleMargin = .016f;

    readonly Transform rig;
    readonly Foot left, right;
    float lift;
    public int PlantedFeet { get; private set; }
    public float PlantAnchorDrift { get; private set; }

    public S4LandmarkHanLiFeet(Transform rig, SkinnedMeshRenderer skin, Animator animator)
    {
        this.rig = rig;
        var weights = skin.sharedMesh.GetAllBoneWeights();
        var counts = skin.sharedMesh.GetBonesPerVertex();
        var points = skin.sharedMesh.vertices;
        var bones = skin.bones;
        var bind = skin.sharedMesh.bindposes;
        var desired = new[] { HumanBodyBones.LeftFoot, HumanBodyBones.LeftToes, HumanBodyBones.RightFoot, HumanBodyBones.RightToes }
            .Select(animator.GetBoneTransform).ToArray();
        var samples = Enumerable.Range(0, desired.Length).Select(index => new System.Collections.Generic.List<Vector3>()).ToArray();
        var cursor = 0;
        for (var vertex = 0; vertex < counts.Length; vertex++)
        {
            for (var influence = 0; influence < counts[vertex]; influence++, cursor++)
            {
                var weight = weights[cursor];
                if (weight.weight < .70f)
                    continue;
                var side = System.Array.IndexOf(desired, bones[weight.boneIndex]);
                if (side >= 0)
                    samples[side].Add(bind[weight.boneIndex].MultiplyPoint3x4(points[vertex]));
            }
        }

        Vector3[] Points(int index) => samples[index].OrderBy(point => desired[index].TransformPoint(point).y).Take(18).ToArray();
        left = new Foot(animator, HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot,
            desired[1], Points(0), Points(1));
        right = new Foot(animator, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot,
            desired[3], Points(2), Points(3));
    }

    public void Restore(bool clearPins)
    {
        rig.localPosition -= Vector3.up * lift;
        lift = 0;
        if (clearPins)
        {
            left.Anchored = right.Anchored = false;
            PlantedFeet = 0;
            PlantAnchorDrift = 0;
        }
    }

    public void Place(float speed)
    {
        var a = left.Clearance();
        var b = right.Clearance();
        lift = Mathf.Clamp(SoleMargin - Mathf.Min(a, b), 0f, .12f);
        rig.localPosition += Vector3.up * lift;

        var pin = speed is > .25f and < 6.5f;
        var leftDrift = left.Place(a + lift, a < .045f && a <= b + .028f, pin);
        var rightDrift = right.Place(b + lift, b < .045f && b <= a + .028f, pin);
        PlantedFeet = (left.Anchored ? 1 : 0) + (right.Anchored ? 1 : 0);
        PlantAnchorDrift = Mathf.Max(leftDrift, rightDrift);
    }

    sealed class Foot
    {
        readonly Transform ankle, toe;
        readonly Vector3[] rear, front;
        readonly S0ShoeIk solver;
        Vector3 anchor;
        public bool Anchored;

        public Foot(Animator animator, HumanBodyBones thigh, HumanBodyBones shin, HumanBodyBones foot,
            Transform toe, Vector3[] rear, Vector3[] front)
        {
            ankle = animator.GetBoneTransform(foot);
            this.toe = toe;
            this.rear = rear;
            this.front = front;
            solver = new S0ShoeIk(animator, thigh, shin, foot);
        }

        public float Clearance()
        {
            if (!Physics.Raycast(ankle.position + Vector3.up * .55f, Vector3.down, out var floor, 1.25f,
                GroundLayers, QueryTriggerInteraction.Ignore))
                return float.PositiveInfinity;
            var min = rear.Length + front.Length == 0 ? ankle.position.y - .075f : float.PositiveInfinity;
            foreach (var point in rear)
                min = Mathf.Min(min, ankle.TransformPoint(point).y);
            foreach (var point in front)
                min = Mathf.Min(min, toe.TransformPoint(point).y);
            return min - floor.point.y;
        }

        public float Place(float clearance, bool support, bool pin)
        {
            var anklePosition = ankle.position;
            var horizontal = Vector3.ProjectOnPlane(anchor - anklePosition, Vector3.up);
            if (!support || !pin)
                Anchored = false;
            else if (!Anchored || horizontal.sqrMagnitude > .18f * .18f)
            {
                Anchored = true;
                anchor = anklePosition;
                horizontal = Vector3.zero;
            }

            var vertical = Mathf.Clamp(SoleMargin - clearance, 0f, .15f);
            solver.Place(Vector3.up * vertical + (Anchored ? horizontal : Vector3.zero));
            return Anchored ? Vector3.ProjectOnPlane(anchor - ankle.position, Vector3.up).magnitude : 0f;
        }
    }
}

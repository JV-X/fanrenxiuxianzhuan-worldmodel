using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public sealed class S0SwordFlight : IDisposable
{
    public const float TurnSeconds = .45f;
    public const float TurnDegrees = 110f;
    static readonly Vector3 Staging = new(1f, 2.3f, -5.8f);

    readonly Transform hero;
    readonly Transform sword;
    readonly Animator animator;
    readonly Transform[] bones;
    readonly (Vector3 position, Quaternion rotation, Vector3 scale)[] bind;
    readonly Vector3 previousHeroPosition, previousSwordPosition;
    readonly Quaternion previousHeroRotation, previousSwordRotation;
    readonly MeshCollider[] surfaces;
    readonly Vector3[] soles;
    readonly Vector3[] edgeProbes;
    readonly Vector3 swordPivotOffset;
    readonly Vector3 riderPosition;
    readonly Quaternion riderRotation;
    Vector3 center = Staging;
    PlayableGraph graph;

    public bool StandPoseSupplied { get; }
    public Vector3 BladeAxis { get; }
    public Vector3 ViewTarget { get; private set; }
    public float PlacementYawAdjustment { get; }
    public Vector3[] NeutralContactLocations => soles.Concat(edgeProbes).Select(point => point - Staging).ToArray();

    public struct Contact
    {
        public bool leftSupport;
        public bool rightSupport;
        public float leftClearance;
        public float rightClearance;
        public int heelAndForefootSupported;
        public float minHeelAndForefootClearance;
        public float maxHeelAndForefootClearance;
    }

    S0SwordFlight(Transform heroModel, Transform swordModel, Animator human, AnimationClip stand)
    {
        hero = heroModel;
        sword = swordModel;
        animator = human;
        previousHeroPosition = hero.position;
        previousHeroRotation = hero.rotation;
        previousSwordPosition = sword.position;
        previousSwordRotation = sword.rotation;
        bones = animator.GetComponentsInChildren<Transform>();
        bind = bones.Select(bone => (bone.localPosition, bone.localRotation, bone.localScale)).ToArray();
        StandPoseSupplied = stand && stand.humanMotion;
        if (StandPoseSupplied)
        {
            animator.Rebind();
            graph = PlayableGraph.Create("御剑站姿取样");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var animation = AnimationClipPlayable.Create(graph, stand);
            var output = AnimationPlayableOutput.Create(graph, stand.name, animator);
            output.SetSourcePlayable(animation);
            graph.Play();
            animation.SetTime(stand.length * .5f);
            graph.Evaluate(0);
        }

        var blade = BoundsOfModel(sword);
        var bladeLongAxis = blade.size.z >= blade.size.x ? Vector3.forward : Vector3.right;
        BladeAxis = bladeLongAxis;
        swordPivotOffset = blade.center - sword.position;
        sword.position = Staging - swordPivotOffset;
        var left = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
        var right = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        var footLine = Vector3.ProjectOnPlane(right.position - left.position, Vector3.up);
        if (footLine.sqrMagnitude > .0001f)
            hero.rotation = Quaternion.AngleAxis(Vector3.SignedAngle(footLine, bladeLongAxis, Vector3.up), Vector3.up) * hero.rotation;
        soles = EstimateSoles(left, right);
        edgeProbes = EstimateShoeContactPoints(left, right, soles);
        var footCentre = (soles[0] + soles[1]) * .5f;
        var shift = new Vector3(Staging.x - footCentre.x, Staging.y - footCentre.y, Staging.z - footCentre.z);
        hero.position += shift;
        for (var i = 0; i < soles.Length; i++)
            soles[i] += shift;
        for (var i = 0; i < edgeProbes.Length; i++)
            edgeProbes[i] += shift;

        var bladeMeshes = sword.GetComponentsInChildren<MeshFilter>().Where(filter => filter.sharedMesh);
        surfaces = bladeMeshes.Select(filter => {
            var collider = filter.gameObject.AddComponent<MeshCollider>();
            collider.sharedMesh = filter.sharedMesh;
            return collider;
        }).ToArray();
        Physics.SyncTransforms();
        var placement = FitSupport(bladeLongAxis);
        PlacementYawAdjustment = placement.yaw;
        var facing = Quaternion.Euler(0, placement.yaw, 0);
        Vector3 SetOnBlade(Vector3 point) => Staging + facing * (point - Staging) + placement.shift;
        hero.SetPositionAndRotation(SetOnBlade(hero.position), facing * hero.rotation);
        for (var i = 0; i < soles.Length; i++)
            soles[i] = SetOnBlade(soles[i]);
        for (var i = 0; i < edgeProbes.Length; i++)
            edgeProbes[i] = SetOnBlade(edgeProbes[i]);
        var contact = ProbeSoles(Quaternion.identity);
        var highestSupport = contact.leftSupport && contact.rightSupport ? Mathf.Min(contact.leftClearance, contact.rightClearance)
            : contact.leftSupport ? contact.leftClearance : contact.rightSupport ? contact.rightClearance : 0f;
        if (contact.heelAndForefootSupported > 0)
            highestSupport = Mathf.Min(highestSupport, contact.minHeelAndForefootClearance);
        hero.position += Vector3.up * (.009f - highestSupport);
        for (var i = 0; i < soles.Length; i++)
            soles[i] += Vector3.up * (.009f - highestSupport);
        for (var i = 0; i < edgeProbes.Length; i++)
            edgeProbes[i] += Vector3.up * (.009f - highestSupport);

        riderPosition = hero.position - Staging;
        riderRotation = hero.rotation;
        var body = BoundsOfModel(hero);
        ViewTarget = new Vector3(Staging.x, (body.max.y + blade.min.y + sword.position.y - previousSwordPosition.y) * .5f,
            Staging.z);
    }

    public static S0SwordFlight Create(Transform hero, Transform sword, Animator animator, AnimationClip stand)
    {
        if (!hero || !sword || !animator || !animator.avatar || !animator.avatar.isValid ||
            !animator.avatar.isHuman || !animator.GetBoneTransform(HumanBodyBones.LeftFoot) ||
            !animator.GetBoneTransform(HumanBodyBones.RightFoot) ||
            !sword.GetComponentsInChildren<MeshFilter>().Any(filter => filter.sharedMesh))
            return null;
        return new S0SwordFlight(hero, sword, animator, stand);
    }

    public void SetHeading(float yaw)
    {
        SetPositionAndHeading(Staging, yaw);
        Physics.SyncTransforms();
    }

    public void SetPositionAndHeading(Vector3 position, float yaw)
    {
        center = position;
        var heading = Quaternion.Euler(0, yaw, 0);
        sword.SetPositionAndRotation(center - heading * swordPivotOffset, heading * previousSwordRotation);
        hero.SetPositionAndRotation(center + heading * riderPosition, heading * riderRotation);
    }

    public Contact Probe(float yaw)
    {
        return ProbeSoles(Quaternion.Euler(0, yaw, 0));
    }

    Contact ProbeSoles(Quaternion heading)
    {
        var (leftSupport, leftClearance) = ProbeFoot(heading, soles[0]);
        var (rightSupport, rightClearance) = ProbeFoot(heading, soles[1]);
        var appendages = edgeProbes.Select(point => ProbeFoot(heading, point)).Where(hit => hit.support)
            .Select(hit => hit.clearance).ToArray();
        return new Contact { leftSupport = leftSupport, leftClearance = leftClearance,
            rightSupport = rightSupport, rightClearance = rightClearance, heelAndForefootSupported = appendages.Length,
            minHeelAndForefootClearance = appendages.Length > 0 ? appendages.Min() : 0f,
            maxHeelAndForefootClearance = appendages.Length > 0 ? appendages.Max() : 0f };
    }

    (Vector3 shift, float yaw) FitSupport(Vector3 bladeAxis)
    {
        var acrossBlade = Vector3.Cross(Vector3.up, bladeAxis);
        var probes = soles.Concat(edgeProbes).ToArray();
        var best = float.NegativeInfinity;
        var placement = (shift: Vector3.zero, yaw: 0f);
        for (var yaw = -40; yaw <= 40; yaw += 4)
        {
            var facing = Quaternion.Euler(0, yaw, 0);
            for (var along = -20; along <= 20; along++)
                for (var across = -8; across <= 8; across++)
                {
                    var shift = bladeAxis * (along * .025f) + acrossBlade * (across * .012f);
                    var count = 0;
                    var lowest = float.PositiveInfinity;
                    var highest = float.NegativeInfinity;
                    foreach (var point in probes)
                    {
                        var contact = ProbeFoot(Quaternion.identity, Staging + facing * (point - Staging) + shift);
                        if (!contact.support)
                            continue;
                        count++;
                        lowest = Mathf.Min(lowest, contact.clearance);
                        highest = Mathf.Max(highest, contact.clearance);
                    }
                    if (count == 0)
                        continue;
                    var score = count * 10f - (highest - lowest) * 10f
                        - shift.sqrMagnitude * .10f - Mathf.Abs(yaw) / 1500f;
                    if (score <= best)
                        continue;
                    best = score;
                    placement = (shift, yaw);
                }
        }
        return placement;
    }

    public bool[] ContactMask(float yaw)
    {
        var heading = Quaternion.Euler(0, yaw, 0);
        return soles.Concat(edgeProbes).Select(point => ProbeFoot(heading, point).support).ToArray();
    }

    (bool support, float clearance) ProbeFoot(Quaternion heading, Vector3 restSole)
    {
        var worldSole = center + heading * (restSole - Staging);
        var ray = new Ray(worldSole + Vector3.up * .55f, Vector3.down);
        var best = float.PositiveInfinity;
        foreach (var surface in surfaces)
            if (surface.Raycast(ray, out var hit, 1.1f))
                best = Mathf.Min(best, hit.distance);
        return float.IsPositiveInfinity(best) ? (false, 0f) : (true, best - .55f);
    }

    Vector3[] EstimateSoles(Transform left, Transform right)
    {
        var skinMeshes = hero.GetComponentsInChildren<SkinnedMeshRenderer>().Where(skin => skin.sharedMesh).ToArray();
        using var scratch = new TemporaryMesh();
        var feet = new[] { left.position, right.position };
        var lowest = feet.Select(foot => new Vector3(foot.x, foot.y, foot.z)).ToArray();
        foreach (var skin in skinMeshes)
        {
            skin.BakeMesh(scratch.mesh);
            var toWorld = skin.localToWorldMatrix;
            foreach (var vertex in scratch.mesh.vertices)
            {
                var point = toWorld.MultiplyPoint3x4(vertex);
                var side = (point - feet[0]).sqrMagnitude < (point - feet[1]).sqrMagnitude ? 0 : 1;
                var horizontal = Vector3.ProjectOnPlane(point - feet[side], Vector3.up);
                if (horizontal.sqrMagnitude > .0361f || point.y >= lowest[side].y)
                    continue;
                lowest[side].y = point.y;
            }
        }
        return lowest;
    }

    Vector3[] EstimateShoeContactPoints(Transform left, Transform right, Vector3[] ankleSoles)
    {
        var feet = new[] { left, right };
        var toeBones = new[] { animator.GetBoneTransform(HumanBodyBones.LeftToes), animator.GetBoneTransform(HumanBodyBones.RightToes) };
        var points = new[] { new List<Vector3>(), new List<Vector3>() };
        using var scratch = new TemporaryMesh();
        foreach (var skin in hero.GetComponentsInChildren<SkinnedMeshRenderer>().Where(mesh => mesh.sharedMesh && mesh.sharedMesh.isReadable))
        {
            skin.BakeMesh(scratch.mesh);
            var vertices = scratch.mesh.vertices;
            var weights = skin.sharedMesh.boneWeights;
            var skinBones = skin.bones;
            var toWorld = skin.localToWorldMatrix;
            for (var vertex = 0; vertex < Mathf.Min(vertices.Length, weights.Length); vertex++)
            {
                var weight = weights[vertex];
                if (weight.weight0 < .35f || weight.boneIndex0 >= skinBones.Length)
                    continue;
                var bone = skinBones[weight.boneIndex0];
                var side = bone == feet[0] || toeBones[0] && bone == toeBones[0] ? 0
                    : bone == feet[1] || toeBones[1] && bone == toeBones[1] ? 1 : -1;
                if (side < 0)
                    continue;
                var point = toWorld.MultiplyPoint3x4(vertices[vertex]);
                if (point.y <= ankleSoles[side].y + .05f)
                    points[side].Add(point);
            }
        }

        var contactPoints = new List<Vector3>();
        for (var side = 0; side < feet.Length; side++)
        {
            if (points[side].Count < 6)
                continue;
            var footForward = toeBones[side] ? toeBones[side].position - feet[side].position : hero.forward;
            footForward = Vector3.ProjectOnPlane(footForward, Vector3.up).normalized;
            if (footForward == Vector3.zero)
                continue;
            var ordered = points[side].OrderBy(point => Vector3.Dot(point - feet[side].position, footForward)).ToArray();
            var width = Math.Max(3, ordered.Length / 4);
            contactPoints.Add(MeanLow(ordered.Take(width)));
            contactPoints.Add(MeanLow(ordered.Skip(ordered.Length - width)));
        }
        return contactPoints.ToArray();

        static Vector3 MeanLow(IEnumerable<Vector3> group)
        {
            var points = group.OrderBy(point => point.y).ToArray();
            var samples = points.Take(Math.Max(1, points.Length / 4)).ToArray();
            return samples.Aggregate(Vector3.zero, (sum, point) => sum + point) / samples.Length;
        }
    }

    static Bounds BoundsOfModel(Transform blade)
    {
        var renderers = blade.GetComponentsInChildren<Renderer>();
        var bounds = renderers[0].bounds;
        foreach (var renderer in renderers.Skip(1))
            bounds.Encapsulate(renderer.bounds);
        return bounds;
    }

    public static float TurnHeading(float seconds)
    {
        var amount = Mathf.Clamp01(seconds / TurnSeconds);
        return TurnDegrees * Mathf.SmoothStep(0f, 1f, amount);
    }

    public void Dispose()
    {
        if (graph.IsValid())
            graph.Destroy();
        hero.SetPositionAndRotation(previousHeroPosition, previousHeroRotation);
        sword.SetPositionAndRotation(previousSwordPosition, previousSwordRotation);
        for (var i = 0; i < bones.Length; i++)
        {
            bones[i].SetLocalPositionAndRotation(bind[i].position, bind[i].rotation);
            bones[i].localScale = bind[i].scale;
        }
        foreach (var collider in surfaces)
        {
            collider.enabled = false;
            if (Application.isPlaying)
                UnityEngine.Object.Destroy(collider);
            else
                UnityEngine.Object.DestroyImmediate(collider);
        }
    }

    sealed class TemporaryMesh : IDisposable
    {
        internal readonly Mesh mesh = new();

        public void Dispose()
        {
            if (Application.isPlaying)
                UnityEngine.Object.Destroy(mesh);
            else
                UnityEngine.Object.DestroyImmediate(mesh);
        }
    }
}

using System;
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
    readonly Vector3 swordPivotOffset;
    readonly Vector3 riderPosition;
    readonly Quaternion riderRotation;
    PlayableGraph graph;

    public bool StandPoseSupplied { get; }
    public Vector3 ViewTarget { get; private set; }

    public struct Contact
    {
        public bool leftSupport;
        public bool rightSupport;
        public float leftClearance;
        public float rightClearance;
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
        swordPivotOffset = blade.center - sword.position;
        sword.position = Staging - swordPivotOffset;
        var left = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
        var right = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        var footLine = Vector3.ProjectOnPlane(right.position - left.position, Vector3.up);
        if (footLine.sqrMagnitude > .0001f)
            hero.rotation = Quaternion.AngleAxis(Vector3.SignedAngle(footLine, bladeLongAxis, Vector3.up), Vector3.up) * hero.rotation;
        soles = EstimateSoles(left, right);
        var footCentre = (soles[0] + soles[1]) * .5f;
        var shift = new Vector3(Staging.x - footCentre.x, Staging.y - footCentre.y, Staging.z - footCentre.z);
        hero.position += shift;
        for (var i = 0; i < soles.Length; i++)
            soles[i] += shift;

        var bladeMeshes = sword.GetComponentsInChildren<MeshFilter>().Where(filter => filter.sharedMesh);
        surfaces = bladeMeshes.Select(filter => {
            var collider = filter.gameObject.AddComponent<MeshCollider>();
            collider.sharedMesh = filter.sharedMesh;
            return collider;
        }).ToArray();
        Physics.SyncTransforms();
        var contact = ProbeSoles(Quaternion.identity);
        var highestSupport = contact.leftSupport && contact.rightSupport ? Mathf.Min(contact.leftClearance, contact.rightClearance)
            : contact.leftSupport ? contact.leftClearance : contact.rightSupport ? contact.rightClearance : 0f;
        hero.position += Vector3.up * (.009f - highestSupport);
        for (var i = 0; i < soles.Length; i++)
            soles[i] += Vector3.up * (.009f - highestSupport);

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
        var heading = Quaternion.Euler(0, yaw, 0);
        sword.SetPositionAndRotation(Staging - heading * swordPivotOffset, heading * previousSwordRotation);
        hero.SetPositionAndRotation(Staging + heading * riderPosition, heading * riderRotation);
        Physics.SyncTransforms();
    }

    public Contact Probe(float yaw)
    {
        return ProbeSoles(Quaternion.Euler(0, yaw, 0));
    }

    Contact ProbeSoles(Quaternion heading)
    {
        var (leftSupport, leftClearance) = ProbeFoot(heading, soles[0]);
        var (rightSupport, rightClearance) = ProbeFoot(heading, soles[1]);
        return new Contact { leftSupport = leftSupport, leftClearance = leftClearance,
            rightSupport = rightSupport, rightClearance = rightClearance };
    }

    (bool support, float clearance) ProbeFoot(Quaternion heading, Vector3 restSole)
    {
        var worldSole = Staging + heading * (restSole - Staging);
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

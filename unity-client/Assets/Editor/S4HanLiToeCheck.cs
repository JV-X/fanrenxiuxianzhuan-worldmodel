using System;
using System.Linq;
using UnityEngine;

internal static class S4HanLiToeCheck
{
    [Serializable]
    internal sealed class Result
    {
        public string bone;
        public int movedSkinVertices;
        public float maxDisplacementMetres;
        public bool passed;
    }

    internal static Result[] Measure(Transform actor, Animator animator)
    {
        var toes = new[] { HumanBodyBones.LeftToes, HumanBodyBones.RightToes };
        var feet = new[] { HumanBodyBones.LeftFoot, HumanBodyBones.RightFoot };
        var toeBones = toes.Select(animator.GetBoneTransform).ToArray();
        if (toeBones.All(bone => !bone))
            return Array.Empty<Result>();
        var skins = actor.GetComponentsInChildren<SkinnedMeshRenderer>().Where(skin => skin.sharedMesh).ToArray();
        return Enumerable.Range(0, toes.Length).Where(side => toeBones[side])
            .Select(side => MeasureSide(toes[side].ToString(), toeBones[side],
                animator.GetBoneTransform(feet[side]), skins)).ToArray();
    }

    static Result MeasureSide(string side, Transform toe, Transform foot, SkinnedMeshRenderer[] skins)
    {
        var result = new Result { bone = side };
        if (!foot || toe.parent != foot)
            return result;
        var flexAxis = Vector3.Cross(Vector3.up, toe.position - foot.position).normalized;
        if (flexAxis.sqrMagnitude < .99f)
            return result;
        var start = toe.rotation;
        var mesh = new Mesh();
        try
        {
            var baseline = new Vector3[skins.Length][];
            for (var i = 0; i < skins.Length; i++)
            {
                skins[i].BakeMesh(mesh);
                baseline[i] = mesh.vertices;
            }
            toe.rotation = Quaternion.AngleAxis(28f, flexAxis) * start;
            for (var i = 0; i < skins.Length; i++)
            {
                var skin = skins[i];
                skin.BakeMesh(mesh);
                var posed = mesh.vertices;
                for (var vertex = 0; vertex < posed.Length; vertex++)
                {
                    var displacement = skin.transform.TransformVector(posed[vertex] - baseline[i][vertex]).magnitude;
                    if (displacement > .0005f)
                        result.movedSkinVertices++;
                    result.maxDisplacementMetres = Mathf.Max(result.maxDisplacementMetres, displacement);
                }
            }
        }
        finally
        {
            toe.rotation = start;
            UnityEngine.Object.DestroyImmediate(mesh);
        }
        result.passed = result.movedSkinVertices >= 50 && result.maxDisplacementMetres >= .015f
            && result.maxDisplacementMetres <= .10f;
        return result;
    }
}

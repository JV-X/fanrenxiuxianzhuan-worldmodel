using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable]
    sealed class HanLiDisplayAudit
    {
        public string sha256, screenshot, ground;
        public bool pass, originalController, onlyFormalSkin, movesWithActor;
        public int triangles, bones, visiblePixels;
        public float actorHeight, actorRadius, displayHeight, groundGap, headingAlignment;
    }

    IEnumerable<YieldInstruction> CheckHanLiDisplay(Report report, string output)
    {
        var presentation = hanLiDisplay.transform;
        var skin = hanLiDisplay.skin;
        var actorRenderers = actor.GetComponentsInChildren<Renderer>()
            .Where(renderer => !spiritPouch || !renderer.transform.IsChildOf(spiritPouch.transform));
        var row = new HanLiDisplayAudit
        {
            sha256 = hanLiDisplay.sha256, bones = skin.bones.Length,
            triangles = Enumerable.Range(0, skin.sharedMesh.subMeshCount).Sum(index => (int)skin.sharedMesh.GetIndexCount(index) / 3),
            actorHeight = actor.height, actorRadius = actor.radius,
            originalController = Mathf.Abs(actor.height - 1.84f) < .0001f && Mathf.Abs(actor.radius - .34f) < .0001f
                && Mathf.Abs(actor.center.y - .92f) < .0001f && Mathf.Abs(actor.stepOffset - .34f) < .0001f
                && Mathf.Abs(actor.skinWidth - .045f) < .0001f && Mathf.Abs(actor.slopeLimit - 50f) < .0001f,
            onlyFormalSkin = actorRenderers.SequenceEqual(new Renderer[] { skin })
                && actor.GetComponentsInChildren<Collider>().SequenceEqual(new Collider[] { actor }),
            movesWithActor = presentation.parent == actor.transform && presentation.localPosition.sqrMagnitude < .0001f,
            headingAlignment = Vector3.Dot(presentation.forward, look.normalized),
        };
        report.hanLiDisplay = row;
        if (!Ground(actor.transform.position, out var ground))
            yield break;
        row.ground = ground.collider.name;
        var mesh = new Mesh();
        try
        {
            skin.BakeMesh(mesh);
            var heights = mesh.vertices.Select(vertex => skin.transform.TransformPoint(vertex).y).ToArray();
            row.displayHeight = heights.Max() - heights.Min();
            row.groundGap = heights.Min() - ground.point.y;
        }
        finally { Destroy(mesh); }

        var point = actor.transform.position + Vector3.up * .86f;
        var eye = point + presentation.forward * 1.45f + presentation.right * 2.35f + Vector3.up * .92f;
        Show(eye, point);
        yield return new WaitForEndOfFrame();
        var shown = ReadCryingSoulFrame(output, "han-li-formal-arrival");
        row.screenshot = "han-li-formal-arrival.png";
        var previous = skin.forceRenderingOff;
        try
        {
            skin.forceRenderingOff = true;
            yield return null;
            yield return new WaitForEndOfFrame();
            var hidden = ReadCryingSoulFrame(output, null);
            row.visiblePixels = shown.Zip(hidden, (a, b) => Math.Abs(a.r - b.r) + Math.Abs(a.g - b.g)
                + Math.Abs(a.b - b.b) > 30).Count(changed => changed);
        }
        finally { skin.forceRenderingOff = previous; }
        var heightPass = hanLiDisplay.HasMotion ? row.displayHeight is > 1.62f and < 1.83f : row.displayHeight is > 1.74f and < 1.78f;
        var footPass = hanLiDisplay.HasMotion ? row.groundGap is > -.028f and < .095f : row.groundGap is > -.004f and < .065f;
        row.pass = row.movesWithActor && row.onlyFormalSkin && row.originalController && row.headingAlignment > .98f
            && heightPass && footPass
            && row.ground.StartsWith("Solid_Arrival", StringComparison.Ordinal) && row.visiblePixels > 6000;
    }
}

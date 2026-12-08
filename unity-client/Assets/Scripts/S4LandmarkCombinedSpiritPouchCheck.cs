using System;
using System.Collections.Generic;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable] sealed class SpiritPouchAudit
    {
        public string[] sha256;
        public int visiblePetPixels, visiblePouchPixels;
        public float mouthError, landingError, travel;
        public bool rejectedBlocked, rejectedRepeat, beltMounted, landedOnSolid, pass;
    }

    IEnumerable<YieldInstruction> CheckSpiritPouch(Report report, string output, Tile market)
    {
        var row = new SpiritPouchAudit { sha256 = spiritPouch.sha256 };
        report.spiritPouch = row;
        Place(market.junction + Vector3.left * 6f);
        var heading = Vector3.right;
        Follow(heading);
        var feet = actor.transform.position;
        var mount = spiritPouch.transform;
        row.beltMounted = mount.parent.name == "Hips" && mount.IsChildOf(hanLiDisplay.transform);

        var blocker = new GameObject("Spirit pouch blocked landing probe");
        blocker.layer = Mathf.RoundToInt(Mathf.Log(spiritPouch.solidLayers.value, 2));
        blocker.AddComponent<BoxCollider>().size = new Vector3(.74f, 1.2f, .74f);
        blocker.transform.position = feet + heading * 1.62f - Vector3.Cross(Vector3.up, heading) * .56f + Vector3.up * .28f;
        Physics.SyncTransforms();
        row.rejectedBlocked = !spiritPouch.TryBegin(feet, heading) && !spiritPouch.Released;
        blocker.SetActive(false);
        Destroy(blocker);
        Physics.SyncTransforms();
        try
        {
            var opening = spiritPouch.opening.position;
            spiritPouch.lodGroup.ForceLOD(0);
            var beltEye = opening - hanLiDisplay.transform.right * 1.16f + hanLiDisplay.transform.forward * .28f
                + Vector3.up * .28f;
            Show(beltEye, opening - Vector3.up * .07f);
            yield return new WaitForEndOfFrame();
            var pouchFrame = CapturePouchFrame(output, "han-li-spirit-pouch");
            mount.gameObject.SetActive(false);
            row.visiblePouchPixels = S4LandmarkTour.PixelDifference(pouchFrame, CapturePouchFrame(output, "han-li-spirit-pouch-hidden"));
            mount.gameObject.SetActive(true);
            if (!spiritPouch.TryBegin(feet, heading))
                yield break;
            row.mouthError = Vector3.Distance(spiritPouch.pet.transform.position, opening);
            for (var frame = 0; frame < 36; frame++)
            {
                spiritPouch.Advance(1f / 60f);
                yield return null;
            }
            var landed = spiritPouch.pet.transform.position;
            row.travel = Vector3.Distance(opening, landed);
            row.landingError = Vector3.Distance(landed, spiritPouch.Destination);
            var solidPet = spiritPouch.shape.enabled;
            spiritPouch.shape.enabled = false;
            row.landedOnSolid = spiritPouch.Landed && solidPet && Ground(landed, out var floor)
                && Mathf.Abs(landed.y - floor.point.y - .025f) < .003f;
            spiritPouch.shape.enabled = solidPet;
            row.rejectedRepeat = !spiritPouch.TryBegin(feet, heading);
            var target = (feet + landed) * .5f + Vector3.up * .68f;
            Show(target + new Vector3(-2.6f, 1.28f, 2.4f), target);
            yield return new WaitForEndOfFrame();
            var petFrame = CapturePouchFrame(output, "han-li-spirit-pouch-release");
            spiritPouch.pet.SetActive(false);
            row.visiblePetPixels = S4LandmarkTour.PixelDifference(petFrame, CapturePouchFrame(output, "han-li-spirit-pouch-release-hidden"));
            row.pass = row.visiblePetPixels > 500 && row.visiblePouchPixels > 500
                && row.rejectedBlocked && row.rejectedRepeat && row.beltMounted && row.landedOnSolid
                && row.travel > 1f && row.landingError < .001f && row.mouthError < .001f;
        }
        finally
        {
            mount.gameObject.SetActive(true);
            spiritPouch.lodGroup.ForceLOD(-1);
            spiritPouch.ResetPocket();
        }
    }

    Color32[] CapturePouchFrame(string output, string name) =>
        S4LandmarkTour.CaptureFrame(cameraView, output, name + ".png", Screen.width, Screen.height);
}

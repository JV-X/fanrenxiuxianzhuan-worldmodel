"""按次级人形的袍脚位置复用慕兰长袍动作试件。"""

from pathlib import Path
import sys


def replace_hooks(path, edits):
    content = path.read_text()
    for before, after in edits.items():
        if content.count(before) != 1:
            raise ValueError(f"慕兰试件挂接点已改变 {before}")
        content = content.replace(before, after)
    path.write_text(content)


def stage(path):
    replace_hooks(path, {
        "hem = biShenShi ? .238f : .137f;": """hem = body.name switch
        {
            "LingYuLing_Body" => .084f,
            "LeShangShi_Body" => .155f,
            _ => throw new InvalidOperationException("次级人形未登记袍脚范围。"),
        };""",
        "rest.Max(point => point.y) < 1.7f": "rest.Max(point => point.y) < 1.49f",
        "point.z - (biShenShi ? -.035f : -.075f)": "point.z - (body.name == \"LingYuLing_Body\" ? .033f : -.008f)",
        "Mathf.Abs(point.x) - (biShenShi ? .247f : .205f)": "Mathf.Abs(point.x) - (body.name == \"LingYuLing_Body\" ? .176f : .150f)",
        "float depth = fall.shapes.Min(shape => shape.bounds.min.y) - floor;": """float depth = fall.shapes.Min(shape => shape.bounds.min.y) - floor;
        float settled = 1f - Smooth(.48f, .85f, hips.position.y - floor);
        for (int index = 0; index < upperArms.Length; index++)
        {
            DampenRaisedArm(upperArms[index], forearms[index], settled);
            DampenRaisedArm(forearms[index], hands[index], settled);
        }""",
        "    public void ApplyFloor(float floor)": """    static void DampenRaisedArm(Transform bone, Transform child, float strength)
    {
        var rigidBody = bone.GetComponent<Rigidbody>();
        if (!rigidBody) return;
        var axis = (child.position - bone.position).normalized;
        float above = Mathf.Max(0f, Vector3.Dot(axis, Vector3.up));
        var turn = Vector3.Cross(axis, Vector3.down) * (strength * Smooth(.15f, .75f, above));
        rigidBody.AddTorque(turn * 29f, ForceMode.Acceleration);
    }

    public void ApplyFloor(float floor)""",
        '        if (bone.name.EndsWith("_LowerLeg", StringComparison.Ordinal))': """        // 宽袖或垂发的外轮廓不能把手臂和胸部的实体碰撞包扩大到布面最外处。
        if (bone.name.EndsWith("_UpperArm", StringComparison.Ordinal)
            || bone.name.EndsWith("_LowerArm", StringComparison.Ordinal))
        {
            bool upper = bone.name.EndsWith("_UpperArm", StringComparison.Ordinal);
            string side = bone.name.Substring(0, bone.name.IndexOf('_'));
            var next = bone.Find(side + (upper ? "_LowerArm" : "_Hand"));
            if (!next) throw new InvalidOperationException("次级角色的手臂骨链不完整。");
            var extent = bone.InverseTransformPoint(next.position);
            var arm = extent.normalized;
            var radiusLimit = upper ? .085f : .068f;
            var limited = originals.Where(point => Vector3.Dot(point, arm) >= -.048f
                && Vector3.Dot(point, arm) <= extent.magnitude + (upper ? .049f : .099f)
                && Vector3.ProjectOnPlane(point, arm).magnitude <= radiusLimit).ToList();
            return limited.Count >= 18 ? limited : originals;
        }
        if (bone.name is "Chest" or "Spine" or "Head")
        {
            float width = bone.name == "Head" ? .113f : .185f;
            var limited = originals.Where(point => Mathf.Abs(point.x) <= width &&
                (bone.name != "Head" || point.y >= -.055f)).ToList();
            return limited.Count >= 18 ? limited : originals;
        }
        if (bone.name.EndsWith("_LowerLeg", StringComparison.Ordinal))""",
    })


def stage_player(path):
    replace_hooks(path, {
        "    bool mulanOffscreen;": """    bool mulanOffscreen;
    bool secondaryHideBoots;
    SecondaryBootClearance secondaryBoots;""",
        "        runThighLimitDegrees = 34f;\n        runKneeLimitDegrees = 60f;": """        // 倒地袍身由铺袍处理，单独的袖手和垂发也必须以地面为界。
        floorCloth = new RagdollClothContact(otherSkins
            .Where(part => part.name.EndsWith("_Arms") || part.name.EndsWith("_Hair")).ToArray());
        if (character == "le-shang-shi")
            secondaryBoots = new SecondaryBootClearance(model,
                otherSkins.Single(part => part.name == "LeShangShi_Body"),
                otherSkins.Single(part => part.name == "LeShangShi_Boots"));
        runThighLimitDegrees = character == "le-shang-shi" ? 24f : 34f;
        runKneeLimitDegrees = character == "le-shang-shi" ? 43f : 60f;""",
        "                    foreach (var leg in legs) leg.Limit(model.up, 33f, 55f, 1f);": """                    // 乐上师前裙的窄开衩给膝靴留下较小空间，轻跳仍使用原片段。
                    foreach (var leg in legs)
                        leg.Limit(model.up, character == "le-shang-shi" ? 23f : 33f,
                            character == "le-shang-shi" ? 39f : 55f, 1f);""",
        "        var groundHeight = floor.bounds.max.y;": """        if (secondaryBoots != null)
        {
            if (ragdoll == null && (display.CurrentMotion == "run" || oneShot == 3)) secondaryBoots.Apply();
            else secondaryBoots.Restore();
        }
        var groundHeight = floor.bounds.max.y;""",
        "                if (mulanMotion.CopyVisible(part, meshPoints)) { }": """                if (secondaryBoots?.ReplaceVisible(part, meshPoints) == true) { }
                else if (mulanMotion.CopyVisible(part, meshPoints)) { }""",
        "        mulanMotion?.Dispose();": """        mulanMotion?.Dispose();
        secondaryBoots?.Dispose();""",
        "        if (ragdoll == null || row == null) ApplyCostume();": """        if (ragdoll == null || row == null) ApplyCostume();
        if (row != null && secondaryBoots != null)
        {
            row.secondaryBootVertices = secondaryBoots.CorrectedVertices;
            row.secondaryBootCorrectionM = secondaryBoots.MaxCorrectionM;
        }""",
        "        public float mulanRawBodyDepth, mulanFloorCorrection;": """        public float mulanRawBodyDepth, mulanFloorCorrection, secondaryBootCorrectionM;
        public int secondaryBootVertices;""",
        '        mulanOffscreen = args.Contains("-mulanOffscreen");': """        mulanOffscreen = args.Contains("-mulanOffscreen");
        secondaryHideBoots = args.Contains("-secondaryHideBoots");""",
        "        public bool captured;": "        public bool captured, diagnosticHideBoots;",
        "            sourceSha256 = sourceSha256, clipNames = ClipNames, clipHashes = clipHashes };": """            sourceSha256 = sourceSha256, clipNames = ClipNames, clipHashes = clipHashes,
            diagnosticHideBoots = secondaryHideBoots };""",
        "        UnityEngine.Rendering.RenderPipeline.SubmitRenderRequest(cameraView, request);": """        var shoes = secondaryHideBoots
            ? otherSkins.Where(part => part.enabled && part.name.EndsWith("_Boots")).ToArray()
            : Array.Empty<SkinnedMeshRenderer>();
        try
        {
            if (secondaryHideBoots) secondaryBoots?.SetDiagnosticVisibility(false);
            foreach (var shoe in shoes) shoe.enabled = false;
            UnityEngine.Rendering.RenderPipeline.SubmitRenderRequest(cameraView, request);
        }
        finally
        {
            if (secondaryHideBoots) secondaryBoots?.SetDiagnosticVisibility(true);
            foreach (var shoe in shoes) shoe.enabled = true;
        }""",
    })


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
    stage_player(Path(sys.argv[2]))

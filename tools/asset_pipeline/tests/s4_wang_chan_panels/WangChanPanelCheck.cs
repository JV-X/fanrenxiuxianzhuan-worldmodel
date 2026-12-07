using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static class WangChanPanelCheck
{
    [Serializable] sealed class RigEvidence { public Replay[] unityReplays; }
    [Serializable] sealed class Replay { public string shape; public Rotation[] bones; }
    [Serializable] sealed class Rotation { public string bone; public float degrees; public Vector3 axis; }
    [Serializable] sealed class Probe { public string name; public int vertices; public float maxDifferenceM; }
    [Serializable] sealed class Report
    {
        public string unity;
        public string inputSha256;
        public string candidateSha256;
        public int sourceSkins;
        public int candidateSkins;
        public string[] robePanels;
        public int sourceMappedBones;
        public int candidateMappedBones;
        public bool candidatePbr;
        public List<Probe> comparisons = new();
    }

    static string Normalize(string name) =>
        new(name.Where(char.IsLetterOrDigit).Select(char.ToLowerInvariant).ToArray());

    static string Fingerprint(string path)
    {
        using var hash=SHA256.Create();
        return string.Concat(hash.ComputeHash(File.ReadAllBytes(path)).Select(value=>value.ToString("x2")));
    }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var destination = Array.IndexOf(args, "-s4WangChanPanelReport");
        if (destination < 0 || destination+1 >= args.Length)
            throw new InvalidOperationException("缺少衣片验收报告路径");
        var output = args[destination+1];
        var evidence = JsonUtility.FromJson<RigEvidence>(File.ReadAllText(Path.Combine(
            Path.GetDirectoryName(output), "reference-rig-report.json")));
        if (evidence.unityReplays?.Length != 4)
            throw new InvalidOperationException("必须使用四个原修正定姿");
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);

        const string beforePath = "Assets/Character/WangChanBaseline.glb";
        const string afterPath = "Assets/Character/WangChanPanels.glb";
        using var before = new Model(beforePath);
        using var after = new Model(afterPath);
        var original = before.Skins["WangChan_00"];
        var panels = after.Skins.Values.Where(skin => skin.name.StartsWith("WangChan_00_",StringComparison.Ordinal))
            .OrderBy(skin => skin.name).ToArray();
        var remaining = before.Skins.Values.Where(skin => skin != original).OrderBy(skin => skin.name).ToArray();
        if (panels.Length != 5 || remaining.Any(skin => !after.Skins.ContainsKey(skin.name)))
            throw new InvalidOperationException("衣内外件、面罩或发束未完整导入");
        var maps = panels.ToDictionary(skin => skin.name, skin => BuildMap(Bake(original), Bake(skin)));
        var report = new Report { unity=Application.unityVersion,
            inputSha256=Fingerprint(beforePath),
            candidateSha256=Fingerprint(afterPath),
            sourceSkins=before.Skins.Count,candidateSkins=after.Skins.Count,robePanels=panels.Select(skin=>skin.name).ToArray(),
            sourceMappedBones=before.MappedBones,candidateMappedBones=after.MappedBones,
            candidatePbr=panels.All(skin=>skin.sharedMaterial.GetTexturePropertyNames()
                .Count(property=>skin.sharedMaterial.GetTexture(property))>=3)};
        Compare("静止");
        foreach (var replay in evidence.unityReplays)
        {
            before.Pose(replay,new[]{original});
            after.Pose(replay,panels);
            Compare(replay.shape);
        }
        File.WriteAllText(output,JsonUtility.ToJson(report,true));
        if (report.sourceSkins!=34 || report.candidateSkins!=38 || report.candidateMappedBones!=21 ||
            !report.candidatePbr || report.comparisons.Any(sample=>sample.maxDifferenceM>.000012f))
            throw new InvalidOperationException("Unity 中的衣片导入或原修正姿态未保持");

        void Compare(string name)
        {
            var reference = Bake(original);
            var row = new Probe { name=name };
            foreach (var panel in panels)
            {
                var points=Bake(panel);
                var indices=maps[panel.name];
                row.vertices+=points.Length;
                for (var i=0; i<points.Length; i++)
                    row.maxDifferenceM=Mathf.Max(row.maxDifferenceM,Vector3.Distance(points[i],reference[indices[i]]));
            }
            foreach (var skin in remaining)
            {
                var oldPoints=Bake(skin);
                var newPoints=Bake(after.Skins[skin.name]);
                if (oldPoints.Length!=newPoints.Length)
                    throw new InvalidOperationException("非外袍构件顶点数量变化 " + skin.name);
                row.vertices+=oldPoints.Length;
                for (var i=0; i<oldPoints.Length; i++)
                    row.maxDifferenceM=Mathf.Max(row.maxDifferenceM,Vector3.Distance(oldPoints[i],newPoints[i]));
            }
            report.comparisons.Add(row);
        }
    }

    static int[] BuildMap(Vector3[] reference, Vector3[] candidate)
    {
        var groups=new Dictionary<Vector3Int,int>();
        for (int i=0;i<reference.Length;i++)
            groups.TryAdd(Vector3Int.RoundToInt(reference[i]*100000),i);
        var result=new int[candidate.Length];
        for (int i=0;i<candidate.Length;i++)
        {
            var key=Vector3Int.RoundToInt(candidate[i]*100000);
            if (!groups.TryGetValue(key,out var donor) || Vector3.Distance(reference[donor],candidate[i])>.000004f)
            {
                donor=-1;
                for (int j=0;j<reference.Length;j++)
                    if (Vector3.SqrMagnitude(reference[j]-candidate[i])<.000004f*.000004f)
                    {
                        donor=j;
                        break;
                    }
                if (donor<0)
                    throw new InvalidOperationException("拆件绑定顶点无法映射到原袍");
            }
            result[i]=donor;
        }
        return result;
    }

    static Vector3[] Bake(SkinnedMeshRenderer skin)
    {
        var mesh=new Mesh();
        try
        {
            skin.BakeMesh(mesh);
            var points=mesh.vertices;
            var transform=skin.localToWorldMatrix;
            for (var i=0;i<points.Length;i++)
                points[i]=transform.MultiplyPoint3x4(points[i]);
            return points;
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(mesh);
        }
    }

    sealed class Model : IDisposable
    {
        readonly GameObject model;
        readonly Avatar avatar;
        readonly Transform[] bones;
        readonly Dictionary<string,Transform> byName;
        readonly (Vector3 position,Quaternion rotation,Vector3 scale)[] rest;
        public Dictionary<string,SkinnedMeshRenderer> Skins { get; }
        public int MappedBones { get; }

        public Model(string path)
        {
            var asset=AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!asset) throw new InvalidOperationException("Unity 未导入文件 " + path);
            model=(GameObject)PrefabUtility.InstantiatePrefab(asset);
            var root=model.GetComponentsInChildren<Transform>().Single(bone=>bone.name=="Hips").parent;
            bones=root.GetComponentsInChildren<Transform>();
            byName=bones.ToDictionary(node=>Normalize(node.name));
            rest=bones.Select(bone=>(bone.localPosition,bone.localRotation,bone.localScale)).ToArray();
            Skins=model.GetComponentsInChildren<SkinnedMeshRenderer>().ToDictionary(skin=>skin.name);
            var mappings=new Dictionary<string,Transform>();
            var human=new List<HumanBone>();
            for (var i=0;i<HumanTrait.BoneCount;i++)
            {
                var label=HumanTrait.BoneName[i];
                if (byName.TryGetValue(Normalize(label),out var node))
                {
                    mappings.Add(label,node);
                    human.Add(new HumanBone { humanName=label,boneName=node.name,
                        limit=new HumanLimit { useDefaultValues=true }});
                }
                else if (HumanTrait.RequiredBone(i))
                    throw new InvalidOperationException("缺必需人形骨 " + label);
            }
            try
            {
                S0HumanoidPose.AlignArms(root,mappings);
                avatar=AvatarBuilder.BuildHumanAvatar(root.gameObject,new HumanDescription {
                    human=human.ToArray(),skeleton=bones.Select(node=>new SkeletonBone {
                        name=node.name,position=node.localPosition,rotation=node.localRotation,scale=node.localScale
                    }).ToArray(),armStretch=.05f,legStretch=.05f,upperArmTwist=.35f,
                    lowerArmTwist=.35f,upperLegTwist=.5f,lowerLegTwist=.5f
                });
            }
            finally
            {
                Restore();
            }
            if (!avatar || !avatar.isValid || !avatar.isHuman)
                throw new InvalidOperationException("人形 Avatar 未构建");
            MappedBones=human.Count;
        }

        public void Pose(Replay replay,SkinnedMeshRenderer[] skins)
        {
            Restore();
            foreach (var rotation in replay.bones)
            {
                var bone=byName[Normalize(rotation.bone)];
                bone.rotation=Quaternion.AngleAxis(rotation.degrees,rotation.axis)*bone.rotation;
            }
            foreach (var skin in skins)
            {
                var mesh=skin.sharedMesh;
                for (int index=0;index<mesh.blendShapeCount;index++)
                    skin.SetBlendShapeWeight(index,0);
                var selected=mesh.GetBlendShapeIndex(replay.shape);
                if (selected<0)
                    throw new InvalidOperationException("衣片缺修正形态 " + replay.shape);
                skin.SetBlendShapeWeight(selected,mesh.GetBlendShapeFrameWeight(selected,0));
            }
        }

        void Restore()
        {
            for (var i=0;i<bones.Length;i++)
            {
                bones[i].SetLocalPositionAndRotation(rest[i].position,rest[i].rotation);
                bones[i].localScale=rest[i].scale;
            }
        }

        public void Dispose()
        {
            UnityEngine.Object.DestroyImmediate(avatar);
            UnityEngine.Object.DestroyImmediate(model);
        }
    }
}

using System;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public sealed partial class S4LandmarkCryingSoul : MonoBehaviour
{
    [Serializable]
    public sealed class Level
    {
        public string sha256;
        public int triangles;
        public GameObject model;
        public SkinnedMeshRenderer skin;
        public Animator animator;
        public AnimationClip clip;
        public Transform hips, hand;
        public SphereCollider palm;
    }

    public const string ClipName = "air-dive-land";
    public const float Duration = 2.5f;
    public LODGroup lodGroup;
    public Shader lodEvidenceShader;
    public Level[] levels;
    public bool Playing { get; private set; }

    PlayableGraph graph;
    AnimationClipPlayable[] motions;
    float elapsed;

    public bool TryBegin(Vector3 visitor, bool hasArrived, bool withHammer = false)
    {
        var offset = visitor - transform.position;
        if (!hasArrived || Playing || Mathf.Abs(offset.y) > .7f || Vector3.ProjectOnPlane(offset, Vector3.up).sqrMagnitude > 2.25f)
            return false;
        ResetPose();
        if (hammerEnabled && withHammer)
            PrepareHammer();
        Playing = true;
        return true;
    }

    public void Advance(float delta)
    {
        if (!Playing)
            return;
        // 暂停在末姿，避免按循环导入的片段在最后一步跳回起点。
        const float end = Duration - .0001f;
        float step = Mathf.Min(delta, end - elapsed);
        if (step <= 0)
            return;
        graph.Evaluate(step);
        elapsed += step;
        if (hammer != null)
            AdvanceHammer(step);
        Playing = elapsed < end;
    }

    public void ResetPose()
    {
        ClearHammer();
        if (!graph.IsValid())
            CreateGraph();
        foreach (var motion in motions)
        {
            motion.SetTime(0);
            motion.SetDone(false);
        }
        graph.Evaluate(0);
        elapsed = 0;
        Playing = false;
    }

    public void SelectAuditLod(int lod)
    {
        lodGroup.ForceLOD(lod);
        // 普通游玩用同步播放的 LOD0 掌骨。逐档验收时只使用被拍摄档的掌骨。
        for (int index = 0; index < levels.Length; index++)
        {
            levels[index].palm.enabled = index == Mathf.Max(lod, 0);
            levels[index].skin.forceRenderingOff = lod >= 0 && index != lod;
        }
    }

    void CreateGraph()
    {
        graph = PlayableGraph.Create("Crying Soul encounter");
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        motions = new AnimationClipPlayable[levels.Length];
        for (int index = 0; index < levels.Length; index++)
        {
            var level = levels[index];
            motions[index] = AnimationClipPlayable.Create(graph, level.clip);
            var output = AnimationPlayableOutput.Create(graph, $"Soul LOD{index}", level.animator);
            output.SetSourcePlayable(motions[index]);
        }
        graph.Play();
    }

    void OnDestroy()
    {
        ClearHammer();
        if (hammerMaterials != null)
            foreach (var material in hammerMaterials)
                Destroy(material);
        if (graph.IsValid())
            graph.Destroy();
    }
}

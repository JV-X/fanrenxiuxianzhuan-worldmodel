using System;
using UnityEngine;

[DisallowMultipleComponent]
public sealed class S4MotherChildBlades : MonoBehaviour
{
    public const int ChildCount = 8;
    [SerializeField] Transform motherGrip;
    [SerializeField, Min(.01f)] float transitionSeconds = .45f;
    readonly Transform[] children = new Transform[ChildCount];
    readonly Vector3[] resting = new Vector3[ChildCount];
    readonly Vector3[] spread = new Vector3[ChildCount];
    float amount;
    float target;

    public void Bind(Transform grip)
    {
        if (!grip)
            throw new ArgumentNullException(nameof(grip));
        if (motherGrip && children[0])
            Sample(0f);
        for (var i = 0; i < ChildCount; i++)
        {
            children[i] = grip.Find($"ChildBlade{i+1:00}");
            if (!children[i])
                throw new InvalidOperationException($"子母刃缺少第 {i+1} 把子刃挂点");
            resting[i] = children[i].localPosition;
        }
        motherGrip = grip;
        for (var i = 0; i < ChildCount; i++)
        {
            // 保持盒内上三下五两排，向两侧展开；尺寸和轨迹属于游戏表现。
            var row = i < 3 ? i / 2f : (i-3) / 4f;
            var side = i < 3 ? -1f : 1f;
            var rowDirection = i < 3 ? resting[2]-resting[0] : resting[7]-resting[3];
            spread[i] = resting[i] + new Vector3(Mathf.Sign(rowDirection.x)*(row-.5f)*.52f,
                .09f, side*(.21f+.09f*Mathf.Sin(row*Mathf.PI)));
        }
        target = amount = 0f;
    }

    public void SetDeployed(bool deployed) => target = deployed ? 1f : 0f;

    public void Sample(float fraction)
    {
        if (!children[0])
            throw new InvalidOperationException("子母刃尚未绑定母柄");
        amount = Mathf.Clamp01(fraction);
        var t = Mathf.SmoothStep(0f, 1f, amount);
        for (var i = 0; i < ChildCount; i++)
            children[i].localPosition = Vector3.LerpUnclamped(resting[i], spread[i], t);
    }

    void Awake()
    {
        if (!motherGrip)
            foreach (var node in GetComponentsInChildren<Transform>(true))
                if (node.name == "MotherGrip")
                {
                    motherGrip = node;
                    break;
                }
        if (motherGrip)
            Bind(motherGrip);
    }

    public void Advance(float deltaTime)
    {
        if (children[0] && amount != target)
            Sample(Mathf.MoveTowards(amount, target, Mathf.Max(0f, deltaTime) / Mathf.Max(.01f, transitionSeconds)));
    }

    void Update() => Advance(Time.deltaTime);
}

using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

/// <summary>Continuous waist-space clearance shared by all layers of Wen Qing's long dress.</summary>
public sealed class WenQingSkirtLift : IDisposable
{
    const int Columns=64, Rows=56;
    const float Bottom=.070f, Top=1.129f;
    const float VerticalStep=(Top-Bottom)/(Rows-1);
    const float Tau=2*Mathf.PI;
    static readonly float[,] Profile =
    {
        {.042f,.158f,.171f,-.005f},{.106f,.151f,.159f,-.016f},
        {.20f,.138f,.149f,-.025f},{.30f,.124f,.121f,-.031f},
        {.40f,.111f,.102f,-.045f},{.50f,.092f,.077f,-.068f},
        {.57f,.082f,.062f,-.077f},{.62f,.071f,.054f,-.082f},
        {.65f,.057f,.047f,-.084f},{.682f,.048f,.042f,-.087f},
    };
    readonly Transform waist;
    readonly Matrix4x4 waistRest;
    readonly Garment[] dress;
    readonly Boot[] boots;
    readonly float[,] raw=new float[Rows,Columns];
    readonly float[,] spread=new float[Rows,Columns];
    readonly float[,] field=new float[Rows,Columns];
    readonly float[] heights=new float[Rows];
    readonly List<Vector3> samples=new(1024);
    readonly List<float> ratios=new(1024);
    bool draping;
    Vector3 previousSectionRight;

    public float RiseM { get; private set; }
    public float MaxDeltaM { get; private set; }
    public float MaxFrameDeltaM { get; private set; }
    public float HighestHemM { get; private set; }
    public float LowestSkirtM { get; private set; }

    sealed class Garment
    {
        public SkinnedMeshRenderer renderer;
        public Mesh original,copy;
        public Vector3[] rest,local,originalVertices;
        public Matrix4x4 fromPattern;
        public Matrix4x4 bind;
    }

    sealed class Boot
    {
        public SkinnedMeshRenderer renderer;
        public Mesh scratch;
        public int[] triangles;
    }

    public WenQingSkirtLift(Transform actor, Transform waist, SkinnedMeshRenderer[] meshes)
    {
        this.waist=waist;
        waistRest=actor.worldToLocalMatrix*waist.localToWorldMatrix;
        dress=meshes.Where(m=>m.name.StartsWith("Skirt_",StringComparison.Ordinal)).Select(m=>
        {
            var original=m.sharedMesh;
            var copy=UnityEngine.Object.Instantiate(original);
            copy.MarkDynamic();
            var rootFromMesh=actor.worldToLocalMatrix*m.localToWorldMatrix;
            var vertices=original.vertices;
            var rest=vertices.Select(v=>ToPattern(rootFromMesh.MultiplyPoint3x4(v))).ToArray();
            var boneIndex=Array.IndexOf(m.bones,waist);
            if(boneIndex<0 || original.boneWeights.Any(weight=>weight.boneIndex0!=boneIndex || weight.weight0<.9999f))
                throw new InvalidOperationException($"裙片 {m.name} 必须由裙腰骨完整驱动");
            m.sharedMesh=copy;
            return new Garment{renderer=m,original=original,copy=copy,rest=rest,
                local=(Vector3[])vertices.Clone(),originalVertices=vertices,fromPattern=rootFromMesh.inverse,
                bind=original.bindposes[boneIndex]};
        }).ToArray();
        boots=meshes.Where(m=>m.name.StartsWith("Boot_",StringComparison.Ordinal)).Select(b=>
            new Boot{renderer=b,scratch=new Mesh(),triangles=b.sharedMesh.triangles}).ToArray();
        if(dress.Length!=7||boots.Length!=2)
            throw new InvalidOperationException("温青上提裙需要七个裙片及两条靴裤");
    }

    static Vector3 ToPattern(Vector3 point) => new(-point.x,-point.z,point.y);
    static Vector3 FromPattern(Vector3 point) => new(-point.x,point.z,-point.y);

    static float Smooth(float lo,float hi,float value) => Mathf.SmoothStep(0f,1f,Mathf.InverseLerp(lo,hi,value));

    static Vector3 Shape(float height)
    {
        height/=1.67f;
        var max=Profile.GetLength(0)-1;
        var i=0;
        while(i<max-1&&height>Profile[i+1,0]) i++;
        var t=Mathf.InverseLerp(Profile[i,0],Profile[i+1,0],height);
        return 1.67f*new Vector3(Mathf.Lerp(Profile[i,1],Profile[i+1,1],t),
            Mathf.Lerp(Profile[i,2],Profile[i+1,2],t),Mathf.Lerp(Profile[i,3],Profile[i+1,3],t));
    }

    static (float radius,float angle) Polar(Vector3 point,Vector3 profile)
    {
        var a=point.x/profile.x;
        var b=-(point.y-profile.z)/profile.y;
        return (Mathf.Sqrt(a*a+b*b),Mathf.Atan2(a,b));
    }

    float OldZ(float newZ)
    {
        var low=0;
        var high=Rows-1;
        while(high-low>1)
        {
            var middle=(low+high)/2;
            if(newZ>heights[middle]) low=middle;
            else high=middle;
        }
        return Bottom+(low+Mathf.InverseLerp(heights[low],heights[high],newZ))*VerticalStep;
    }

    public void Apply()
    {
        samples.Clear();
        ratios.Clear();
        var removePose=waistRest*waist.worldToLocalMatrix;
        foreach(var boot in boots)
        {
            boot.renderer.BakeMesh(boot.scratch);
            var toRest=removePose*boot.renderer.localToWorldMatrix;
            var verts=boot.scratch.vertices;
            for(var i=0;i<verts.Length;i++) verts[i]=ToPattern(toRest.MultiplyPoint3x4(verts[i]));
            samples.AddRange(verts);
            for(var i=0;i<boot.triangles.Length;i+=3)
            {
                var a=verts[boot.triangles[i]];
                var b=verts[boot.triangles[i+1]];
                var c=verts[boot.triangles[i+2]];
                samples.Add((a+b+c)/3);
            }
        }
        foreach(var p in samples)
            if(p.z>Bottom&&p.z<1.092f) ratios.Add(Mathf.Max(0,Polar(p,Shape(p.z)).radius-1f));
        ratios.Sort();
        var pressure=ratios.Count==0?0:ratios[Mathf.FloorToInt((ratios.Count-1)*.94f)];
        RiseM=Mathf.Min(.18f,.27f*pressure);
        for(var i=0;i<Rows;i++)
        {
            var z=Bottom+i*VerticalStep;
            heights[i]=z+RiseM*(1-Smooth(.068f,1.057f,z));
        }
        Array.Clear(raw,0,raw.Length);
        foreach(var sample in samples)
        {
            if(sample.z<heights[0]-.006f||sample.z>1.081f) continue;
            var z=OldZ(sample.z);
            var shape=Shape(z);
            var (r,theta)=Polar(sample,shape);
            var target=Mathf.Max(0,r-1f+.018f/Mathf.Min(shape.x,shape.y));
            var col=Mathf.RoundToInt(Mathf.Repeat(theta/Tau,1f)*Columns)%Columns;
            var row=Mathf.Clamp(Mathf.RoundToInt((z-Bottom)/VerticalStep),0,Rows-1);
            raw[row,col]=Mathf.Max(raw[row,col],target);
        }
        Array.Clear(spread,0,spread.Length);
        Array.Clear(field,0,field.Length);
        for(var z=0;z<Rows;z++)
        for(var a=0;a<Columns;a++)
        {
            if(raw[z,a]<=0) continue;
            for(var t=-11;t<=11;t++)
            {
                var k=(a+t+Columns)%Columns;
                spread[z,k]=Mathf.Max(spread[z,k],raw[z,a]*Mathf.Exp(-.5f*t*t/(5.8f*5.8f)));
            }
        }
        for(var z=0;z<Rows;z++)
        for(var a=0;a<Columns;a++)
        {
            if(spread[z,a]<=0) continue;
            for(var r=Mathf.Max(0,z-8);r<=Mathf.Min(Rows-1,z+8);r++)
            {
                var weight=(1-Smooth(1.015f,1.125f,Bottom+r*VerticalStep))*
                    Mathf.Exp(-.5f*(r-z)*(r-z)/(3.6f*3.6f));
                field[r,a]=Mathf.Max(field[r,a],spread[z,a]*weight);
            }
        }
        MaxDeltaM=0;
        foreach(var part in dress)
        {
            for(var i=0;i<part.rest.Length;i++)
            {
                var p=part.rest[i];
                var shape=Shape(p.z);
                var (radial,theta)=Polar(p,shape);
                var azimuth=Mathf.Repeat(theta/Tau,1f)*Columns;
                var row=Mathf.Clamp((p.z-Bottom)/VerticalStep,0,Rows-1.0001f);
                var a=Mathf.FloorToInt(azimuth)%Columns;
                var b=(a+1)%Columns;
                var low=Mathf.FloorToInt(row);
                var frac=azimuth-Mathf.Floor(azimuth);
                var amount=Mathf.Lerp(Mathf.Lerp(field[low,a],field[low,b],frac),
                    Mathf.Lerp(field[low+1,a],field[low+1,b],frac),row-low);
                var weight=amount/Mathf.Max(.65f,radial);
                var raised=p.z+RiseM*(1-Smooth(.068f,1.057f,p.z));
                var changed=new Vector3(p.x*(1+weight),shape.z+(p.y-shape.z)*(1+weight),raised);
                MaxDeltaM=Mathf.Max(MaxDeltaM,Vector3.Distance(p,changed));
                part.local[i]=part.fromPattern.MultiplyPoint3x4(FromPattern(changed));
            }
            part.copy.vertices=part.local;
            part.copy.RecalculateBounds();
        }
    }

    public void ApplyFall(Transform hip, Vector3 leftKnee, Vector3 rightKnee, Vector3 leftHeel,
        Vector3 rightHeel, float floorY, float elapsed)
    {
        const float maximumChange = .073f;
        var weight = Smooth(.09f, .43f, elapsed);
        var knees = (leftKnee + rightKnee) * .5f;
        var heels = (leftHeel + rightHeel) * .5f;
        var down = (heels - waist.position).normalized;
        var right = Vector3.ProjectOnPlane(hip.right, down).normalized;
        var horizontal = 1f - Mathf.Abs(Vector3.Dot(down, Vector3.up));
        var flatten = Smooth(.26f, .75f, horizontal);
        if (draping && flatten > 0f)
        {
            var lastRight = Vector3.ProjectOnPlane(previousSectionRight, down).normalized;
            var groundRight = Vector3.Cross(Vector3.up, down).normalized;
            if (Vector3.Dot(groundRight, lastRight) < 0f)
                groundRight = -groundRight;
            var targetRight = Vector3.Slerp(right, groundRight, flatten);
            right = Vector3.RotateTowards(lastRight, targetRight, 14f * Mathf.Deg2Rad, 0f).normalized;
            if (right == Vector3.zero)
                right = groundRight;
        }
        previousSectionRight = right;
        var sectionForward = Vector3.Cross(down, right);
        var collapse = Mathf.Lerp(1f, .34f, flatten);
        var pelvis = waist.position + down * .10f;
        var floorClearance = floorY + .007f;
        RiseM = 0f;
        MaxDeltaM = 0f;
        MaxFrameDeltaM = 0f;
        HighestHemM = float.NegativeInfinity;
        LowestSkirtM = float.PositiveInfinity;
        foreach (var part in dress)
        {
            var toWorld = waist.localToWorldMatrix * part.bind;
            var toMesh = toWorld.inverse;
            for (var index = 0; index < part.rest.Length; index++)
            {
                var rest = part.rest[index];
                var phase = Mathf.InverseLerp(1.095f, .10f, rest.z);
                var free = Smooth(0f, .16f, phase);
                var center = phase < .51f
                    ? Vector3.Lerp(pelvis, knees, phase / .51f)
                    : Vector3.Lerp(knees, heels + down * .065f, (phase - .51f) / .49f);
                var limbCenterY = center.y;
                center.y = Mathf.Max(center.y - (.085f * free * horizontal), floorClearance + .045f);
                var profile = Shape(rest.z);
                var raw = part.originalVertices[index];
                var posed = toWorld.MultiplyPoint3x4(raw);
                var previous = part.local[index];
                var separation = phase < .51f
                    ? Vector3.Lerp(right * .15f, rightKnee - leftKnee, phase / .51f)
                    : Vector3.Lerp(rightKnee - leftKnee, rightHeel - leftHeel, (phase - .51f) / .49f);
                var lateralSeparation = Mathf.Abs(Vector3.Dot(right, separation)) * .5f;
                var depthSeparation = Mathf.Abs(Vector3.Dot(sectionForward, separation)) * .5f;
                // 椭圆的斜向轮廓更窄，双腿斜向错开时在两个维度同时留余量。
                var diagonality = 1f + .38f * Smooth(.024f, .092f, Mathf.Min(lateralSeparation, depthSeparation));
                var sides = Mathf.Max(profile.x, (lateralSeparation + .113f) * diagonality)
                    * Mathf.Lerp(1f, 1.26f, free * flatten);
                var depth = Mathf.Max(profile.y * collapse, (depthSeparation + .103f) * diagonality);
                // 后仰时小腿与裙腰方向不再平行，半腰重力下垂前保留更多侧面净空。
                var upright = 1f - flatten;
                var shinClearance = Mathf.Sin(Mathf.PI * Mathf.InverseLerp(.35f, .90f, phase));
                sides += .090f * upright * shinClearance * weight;
                depth += .056f * upright * shinClearance * weight;
                var side = -rest.x * sides / profile.x;
                var around = (profile.z - rest.y) * depth / profile.y;
                var settled = center + right * side + sectionForward * around;
                var facingUp = Mathf.Clamp01(around * sectionForward.y / Mathf.Max(.001f, depth));
                var limbTop = limbCenterY + Mathf.Abs(separation.y) * .5f + Mathf.Lerp(.098f, .052f, phase);
                var cover = Smooth(.01f, .66f, facingUp) * flatten * free;
                settled.y = Mathf.Lerp(settled.y, Mathf.Max(settled.y, limbTop), cover);
                settled.y = Mathf.Max(settled.y, floorClearance);
                var desired = toMesh.MultiplyPoint3x4(Vector3.Lerp(posed, settled, weight * free));
                var previousWorld = toWorld.MultiplyPoint3x4(previous);
                var desiredWorld = toWorld.MultiplyPoint3x4(desired);
                if (draping)
                    desiredWorld.y = Mathf.Max(desiredWorld.y, floorClearance);
                var candidate = Vector3.MoveTowards(previousWorld, desiredWorld, maximumChange);
                if (draping && candidate.y < floorClearance)
                {
                    const float maximumContactChange = .117f;
                    var rise = Mathf.Clamp(floorClearance - previousWorld.y, 0, maximumContactChange);
                    var verticalBudget = Mathf.Sqrt(Mathf.Max(0, maximumContactChange * maximumContactChange - rise * rise));
                    var lateral = Vector3.ClampMagnitude(Vector3.ProjectOnPlane(candidate - previousWorld, Vector3.up), verticalBudget);
                    candidate = previousWorld + lateral + Vector3.up * rise;
                }
                var current = toMesh.MultiplyPoint3x4(candidate);
                var world = toWorld.MultiplyPoint3x4(current);
                part.local[index] = current;
                MaxDeltaM = Mathf.Max(MaxDeltaM, Vector3.Distance(current, raw));
                MaxFrameDeltaM = Mathf.Max(MaxFrameDeltaM, Vector3.Distance(current, previous));
                LowestSkirtM = Mathf.Min(LowestSkirtM, world.y - floorY);
                if (rest.z < .15f)
                    HighestHemM = Mathf.Max(HighestHemM, world.y - floorY);
            }
            part.copy.vertices = part.local;
            part.copy.RecalculateBounds();
            part.copy.RecalculateNormals();
        }
        draping = true;
    }

    public void Dispose()
    {
        foreach(var part in dress)
        {
            if(part.renderer) part.renderer.sharedMesh=part.original;
            UnityEngine.Object.DestroyImmediate(part.copy);
        }
        foreach(var boot in boots) UnityEngine.Object.DestroyImmediate(boot.scratch);
    }
}

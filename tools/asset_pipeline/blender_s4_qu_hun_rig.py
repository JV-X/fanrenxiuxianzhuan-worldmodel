"""给曲魂已验的分件白模绑定人形骨架并测量关键姿态。"""

import argparse
import heapq
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_rig import (
    MAX_DISTORTED_EDGE_FRACTION, add_chains, add_deformer, import_asset,
    intersection_overlaps, measure_deformation, mesh_snapshot, new_armature,
    overlap_summary, reset_pose, rotate_bone, seam_pairs, select_active,
)

SIDES = ("Left", "Right")
RIGID_PARTS = {
    "QuHun_Hat": "Hat",
    "QuHun_BackDrape": "HatBack",
    "QuHun_HatCurtain_Left": "Left_HatCurtain",
    "QuHun_HatCurtain_Right": "Right_HatCurtain",
    "QuHun_RearTie_Left": "Left_RearTie",
    "QuHun_RearTie_Right": "Right_RearTie",
    "QuHun_Eyes": "Head",
}
GARMENT_PARTS = {"QuHun_InnerSkirt", "QuHun_OuterApron"}


def build_rig():
    joints = [
        ("Hips", None, (0, .010, .982), (0, -.018, 1.076)),
        ("Spine", "Hips", (0, -.018, 1.076), (0, -.012, 1.245)),
        ("Chest", "Spine", (0, -.012, 1.245), (0, .007, 1.445)),
        ("Neck", "Chest", (0, .007, 1.445), (0, .015, 1.537)),
        ("Head", "Neck", (0, .015, 1.537), (0, .018, 1.71)),
        ("Hat", "Head", (0, .025, 1.713), (0, .025, 1.875)),
        ("HatBack", "Hat", (0, .113, 1.72), (0, .153, 1.49)),
    ]
    for side, sign in zip(SIDES, (1, -1), strict=True):
        def chain(parent, points):
            parent_name = parent
            for (name, head), (_, tail) in zip(points[:-1], points[1:], strict=True):
                bone = f"{side}_{name}"
                joints.append((bone, parent_name, (sign*head[0], *head[1:]), (sign*tail[0], *tail[1:])))
                parent_name = bone

        chain("Chest", (
            ("Shoulder", (.079, .006, 1.438)), ("UpperArm", (.180, .021, 1.417)),
            ("LowerArm", (.246, .019, 1.163)), ("Hand", (.330, .009, .906)),
            ("FingerEnd", (.353, .009, .824)),
        ))
        chain("Hips", (
            ("UpperLeg", (.126, .006, .972)), ("LowerLeg", (.149, -.029, .518)),
            ("Foot", (.157, .025, .095)), ("Toes", (.164, -.073, .027)),
            ("ToeEnd", (.171, -.147, .025)),
        ))
        chain(f"{side}_LowerArm", (
            ("Sleeve", (.283, .006, 1.02)), ("SleeveEnd", (.284, .006, .897)),
        ))
        chain("Hat", (
            ("HatCurtain", (.084, -.049, 1.729)), ("HatCurtainEnd", (.093, -.128, 1.421)),
        ))
        chain("Hat", (
            ("RearTie", (.147, .173, 1.708)), ("RearTieEnd", (.178, .134, 1.431)),
        ))
    rig = new_armature("QuHun_Rig")
    add_chains(rig, joints)
    return rig


def smooth(low, high, values):
    value = np.clip((values-low)/(high-low), 0, 1)
    return value*value*(3-2*value)


def components_below(points, neighbors, height):
    lower=set(np.flatnonzero(points[:,2]<height))
    components=[]
    while lower:
        origin=lower.pop()
        piece=[origin]
        queue=[origin]
        while queue:
            for adjacent,_ in neighbors[queue.pop()]:
                if adjacent in lower:
                    lower.remove(adjacent)
                    piece.append(adjacent)
                    queue.append(adjacent)
        components.append(piece)
    return components


def geodesic_mask(neighbors, focus, other):
    def distance_from(seeds):
        best=np.full(len(neighbors),np.inf)
        best[seeds]=0
        queue=[(0., index) for index in seeds]
        heapq.heapify(queue)
        while queue:
            distance, vertex=heapq.heappop(queue)
            if distance!=best[vertex]:
                continue
            for neighbor, length in neighbors[vertex]:
                candidate=distance+length
                if candidate<best[neighbor]:
                    best[neighbor]=candidate
                    heapq.heappush(queue,(candidate,neighbor))
        if not np.isfinite(best).all():
            raise ValueError("曲魂人身含有未连接网格")
        return best

    part=distance_from(focus)
    base=distance_from(other)
    return base/(part+base)


def limb_masks(points, edges):
    neighbors=[[] for _ in points]
    for (a,b), distance in zip(edges, np.linalg.norm(points[edges[:,0]]-points[edges[:,1]],axis=1), strict=True):
        neighbors[a].append((b,distance))
        neighbors[b].append((a,distance))
    components=components_below(points,neighbors,1.12)
    sleeve=[piece for piece in components if len(piece)>600 and
            (np.min(points[piece,0])>.135 or np.max(points[piece,0])<-.135)]
    if len(sleeve)!=2:
        raise ValueError("曲魂袖衣在腋下截线的连通关系变化")
    sleeves=np.concatenate(sleeve)
    body=np.setdiff1d(np.flatnonzero((points[:,2]<1.12)|(abs(points[:,0])<.100)),sleeves)

    arm = smooth(.08,.92,geodesic_mask(neighbors,sleeves,body))*(1-smooth(1.424,1.50,points[:,2]))
    lower = components_below(points,neighbors,.70)
    boots = [piece for piece in lower if len(piece)>800 and points[piece,2].min()<.015]
    shell = [piece for piece in lower if len(piece)>2000 and points[piece,2].min()>.14]
    if len(boots)!=2 or len(shell)!=1:
        raise ValueError("曲魂衣摆、左右裤管的连通关系变化")
    core = np.union1d(shell[0],np.flatnonzero(points[:,2]>.945))
    legs = smooth(.13,.93,geodesic_mask(neighbors,np.concatenate(boots),core))
    return arm,legs


def body_fields(rig, points, part, edges):
    x, y, z = points.T
    width = abs(x)
    names = [bone.name for bone in rig.data.bones]
    columns = {name: index for index, name in enumerate(names)}
    weights = np.zeros((len(points),len(names)))

    def put(name, amount):
        weights[:,columns[name]] += amount

    if part in GARMENT_PARTS:
        coat_weights(put, x, z, np.ones_like(x))
        return names, weights

    if part == "QuHun_BackMantle":
        spine = 1-smooth(1.183,1.364,z)
        put("Chest", 1-spine)
        put("Spine", spine)
        return names, weights

    if part == "QuHun_ChestCollar":
        neck = .59*smooth(1.36,1.462,z)*(1-smooth(.039,.11,width))
        put("Chest", 1-neck)
        put("Neck", neck)
        return names, weights

    if part.startswith("QuHun_Shoulder_"):
        side = part.removeprefix("QuHun_Shoulder_")
        shoulder = smooth(.114,.212,width)
        put("Chest", 1-shoulder)
        put(f"{side}_Shoulder", shoulder)
        return names, weights

    if part != "QuHun_Body":
        raise ValueError(f"未定义曲魂部件权重 {part}")
    arm, boots = limb_masks(points, edges)
    elbow = 1-smooth(1.074,1.238,z+.27*(.244-width))
    wrist = (1-smooth(.871,.944,z))*smooth(.287,.334,width)
    sleeve = .47*(1-smooth(.949,1.106,z))*(1-smooth(.286,.323,width))
    shoulder = smooth(1.34,1.433,z)*(1-smooth(.154,.195,width))
    for side, present in zip(SIDES,(x>=0,x<0),strict=True):
        mask = arm*present
        put(f"{side}_Hand", mask*wrist)
        put(f"{side}_Sleeve", mask*(1-wrist)*elbow*sleeve)
        put(f"{side}_LowerArm", mask*(1-wrist)*elbow*(1-sleeve))
        put(f"{side}_UpperArm", mask*(1-wrist)*(1-elbow)*(1-shoulder))
        put(f"{side}_Shoulder", mask*(1-wrist)*(1-elbow)*shoulder)
    torso = smooth(.928,1.083,z)
    spine = smooth(1.049,1.173,z)
    chest = smooth(1.176,1.326,z)
    neck = smooth(1.42,1.528,z)
    head = smooth(1.481,1.56,z)
    core = (1-arm)*torso
    put("Hips",core*(1-spine))
    put("Spine",core*spine*(1-chest))
    put("Chest",core*spine*chest*(1-neck))
    put("Neck",core*spine*chest*neck*(1-head))
    put("Head",core*spine*chest*neck*head)
    lower = (1-arm)*(1-torso)
    coat_weights(put,x,z,lower*(1-boots))
    leg_weights(put,x,y,z,lower*boots)
    return names,weights


def coat_weights(put, x, z, factor):
    left = smooth(-.247,.247,x)
    hanging = .41+.45*smooth(.068,.265,abs(x))
    influence = .53*hanging*(1-smooth(.737,1.066,z))*factor
    put("Hips", factor-influence)
    put("Left_UpperLeg",influence*left)
    put("Right_UpperLeg",influence*(1-left))


def leg_weights(put, x, y, z, factor):
    foot = 1-smooth(.069,.163,z)
    toes = (1-smooth(-.116,-.073,y))*(1-smooth(.037,.069,z))
    knee = 1-smooth(.416,.618,z)
    for side, affected in zip(SIDES,(x>=0,x<0),strict=True):
        active=factor*affected
        put(f"{side}_Toes",active*foot*toes)
        put(f"{side}_Foot",active*foot*(1-toes))
        put(f"{side}_LowerLeg",active*(1-foot)*knee)
        put(f"{side}_UpperLeg",active*(1-foot)*(1-knee))


def apply_weights(mesh, rig, snapshot):
    if mesh.name in RIGID_PARTS:
        bone = RIGID_PARTS[mesh.name]
        mesh.vertex_groups.new(name=bone).add(list(range(len(snapshot.points))),1,"REPLACE")
        add_deformer(mesh,rig)
        return {bone: len(snapshot.points)}
    _, representatives, lookup = np.unique(np.round(snapshot.points*1e6).astype(np.int64),axis=0,
                                           return_index=True,return_inverse=True)
    points = snapshot.points[representatives]
    edges = np.unique(np.sort(lookup[snapshot.edges],axis=1),axis=0)
    names, weights = body_fields(rig,points,mesh.name,edges)
    first, second = edges.T
    degree = np.bincount(np.r_[first,second],minlength=len(points))
    for _ in range(5):
        sums = np.zeros_like(weights)
        np.add.at(sums, first, weights[second])
        np.add.at(sums, second, weights[first])
        weights = .65*weights + .35*sums/np.maximum(degree,1)[:,None]
    if not np.allclose(weights.sum(1),1,atol=1e-6):
        raise ValueError(f"{mesh.name} 存在未覆盖的蒙皮顶点")
    chosen = np.argsort(-weights,axis=1,kind="stable")[:,:4]
    amount = np.take_along_axis(weights,chosen,axis=1)
    amount[amount<1e-5] = 0
    amount /= amount.sum(1)[:,None]
    group_ids = sorted(set(chosen[amount>0]))
    groups = {index: mesh.vertex_groups.new(name=names[index]) for index in group_ids}
    for vertex, source in enumerate(lookup):
        for index, value in zip(chosen[source],amount[source],strict=True):
            if value:
                groups[index].add([vertex],value,"REPLACE")
    add_deformer(mesh,rig)
    return {names[index]:int(np.count_nonzero((chosen==index)&(amount>0))) for index in group_ids}


def pose_specs():
    return {
        "toe-flex":[("Left_Toes",(1,0,0),28),("Right_Toes",(1,0,0),28)],
        "sleeve-open":[("Left_UpperArm",(0,1,0),-46),("Right_UpperArm",(0,1,0),46),
                       ("Left_LowerArm",(-1,0,0),23),("Right_LowerArm",(-1,0,0),23)],
        "run-stride":[("Left_UpperLeg",(-1,0,0),36),("Left_LowerLeg",(1,0,0),49),
                      ("Right_UpperLeg",(1,0,0),22),("Right_LowerLeg",(1,0,0),31),
                      ("Left_UpperArm",(1,0,0),24),("Right_UpperArm",(-1,0,0),30)],
        "jump-tuck":[("Left_UpperLeg",(-1,0,0),57),("Right_UpperLeg",(-1,0,0),46),
                     ("Left_LowerLeg",(1,0,0),76),("Right_LowerLeg",(1,0,0),65)],
        "hat-turn":[("Head",(0,0,1),38),("Left_HatCurtain",(0,1,0),12),
                    ("Right_HatCurtain",(0,1,0),-11),("HatBack",(1,0,0),9)],
    }


def audit(meshes, rig, reference):
    seam = {name:seam_pairs(item,1e-6) for name,item in reference.items()}
    contacts=intersection_overlaps(reference,seam,reference)
    evaluations={}
    for label,joints in pose_specs().items():
        reset_pose(rig)
        for bone,axis,degrees in joints:
            rotate_bone(rig,bone,axis,degrees)
        posed={mesh.name:mesh_snapshot(mesh) for mesh in meshes}
        probes={name:measure_deformation(rest,posed[name],seam[name]) for name,rest in reference.items()}
        for probe in probes.values():
            limit=probe["measured_edges"]*MAX_DISTORTED_EDGE_FRACTION
            probe["pass"]=(max(probe["edge_stretch_over_1_5"],probe["edge_compression_under_0_5"])<=limit
                           and probe["split_seam_vertices"]==0)
        evaluations[label]={"meshes":probes,
                            "edge_pass":all(probe["pass"] for probe in probes.values()),
                            "contacts":overlap_summary(contacts,intersection_overlaps(posed,seam,reference))}
    reset_pose(rig)
    return evaluations


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    meshes, previous=import_asset(args.source.resolve())
    eye_meshes = sum(mesh.name == "QuHun_Eyes" for mesh in meshes)
    if previous or len(meshes) != 13 + eye_meshes:
        raise ValueError("曲魂绑骨需要完整的 13 个基础分件，近景可另带眼球分件")
    snapshots={mesh.name:mesh_snapshot(mesh) for mesh in meshes}
    rig=build_rig()
    groups={mesh.name:apply_weights(mesh,rig,snapshots[mesh.name]) for mesh in meshes}
    for mesh in meshes:
        if not np.allclose(snapshots[mesh.name].points,mesh_snapshot(mesh).points,atol=1e-7):
            raise ValueError(f"{mesh.name} 蒙皮改变了静止几何")
    args.output.mkdir(parents=True,exist_ok=True)
    select_active(rig)
    for mesh in meshes:
        mesh.select_set(True)
    result=args.output/"QuHun-rigged.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str((args.output/"QuHun-rigged.blend").resolve()))
    bpy.ops.export_scene.gltf(filepath=str(result.resolve()),export_format="GLB",use_selection=True,
                              export_animations=False,export_all_influences=False)
    report={"source_sha256":file_sha256(args.source),"output_sha256":file_sha256(result),
            "mesh_count":len(meshes),"bone_count":len(rig.data.bones),"max_weights":4,
            "vertex_groups":groups,"poses":audit(meshes,rig,snapshots)}
    (args.output/"rig-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    for label, row in report["poses"].items():
        print(label,row["edge_pass"],[part for part, probe in row["meshes"].items() if not probe["pass"]])


if __name__=="__main__":
    main()

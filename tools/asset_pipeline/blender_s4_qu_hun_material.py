"""以原片色区和本地生成正面参考制作曲魂可回读的 PBR 图集。"""

import argparse
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_rig import import_asset
from blender_s4_fracture import image_texture

SIZE = 1536


def smart_uv(meshes):
    bpy.ops.object.select_all(action="DESELECT")
    for mesh in meshes:
        mesh.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(64),island_margin=.0038,
                                 area_weight=.25,correct_aspect=False,scale_to_bounds=True)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")


def raster_triangle(uv):
    lower=np.maximum(0,np.floor(uv.min(0)).astype(int))
    upper=np.minimum(SIZE-1,np.ceil(uv.max(0)).astype(int))
    p,q=uv[1]-uv[0],uv[2]-uv[0]
    determinant=p[0]*q[1]-p[1]*q[0]
    if abs(determinant)<1e-12:
        return None
    x,y=np.meshgrid(np.arange(lower[0],upper[0]+1),np.arange(lower[1],upper[1]+1))
    u,v=x-uv[0,0],y-uv[0,1]
    second=(u*q[1]-v*q[0])/determinant
    third=(p[0]*v-p[1]*u)/determinant
    first=1-second-third
    inside=(first>=-1e-6)&(second>=-1e-6)&(third>=-1e-6)
    return y[inside],x[inside],np.stack((first[inside],second[inside],third[inside]),axis=1)


def raster_atlas(meshes):
    position=np.zeros((SIZE,SIZE,3),dtype=np.float32)
    normal=np.zeros_like(position)
    ids=np.zeros((SIZE,SIZE),dtype=np.int8)
    collisions=0
    for index,obj in enumerate(meshes,1):
        geometry=obj.data
        geometry.calc_loop_triangles()
        matrix=obj.matrix_world
        coordinates=np.array([tuple(matrix@v.co) for v in geometry.vertices])
        normals=np.array([tuple(matrix.to_3x3()@v.normal) for v in geometry.vertices])
        uv=np.array([tuple(loop.uv) for loop in geometry.uv_layers.active.data])*(SIZE-1)
        for triangle in geometry.loop_triangles:
            raster=raster_triangle(uv[list(triangle.loops)])
            if raster is None:
                continue
            row,column,weight=raster
            hits=ids[row,column]
            collisions+=int(np.count_nonzero((hits!=0)&(hits!=index)))
            vertices=list(triangle.vertices)
            position[row,column]=weight@coordinates[vertices]
            normal[row,column]=weight@normals[vertices]
            ids[row,column]=index
    if collisions > 8:
        raise ValueError(f"不同部件 UV 重叠 {collisions} 个像素，检查合批展开")
    return position,normal,ids


def smooth(low,high,value):
    t=np.clip((value-low)/(high-low),0,1)
    return t*t*(3-2*t)


def read_reference(path):
    image=bpy.data.images.load(str(path),check_existing=False)
    width,height=image.size
    pixels=np.empty(width*height*4,dtype=np.float32)
    image.pixels.foreach_get(pixels)
    bpy.data.images.remove(image)
    return pixels.reshape(height,width,4)[::-1,:,:3].copy()


def sample_face(reference,x,z):
    scale=reference.shape[1]/832
    u=np.clip((416+x*556)*scale,0,reference.shape[1]-1.001)
    v=np.clip(np.interp(z,(1.50,1.528,1.579,1.620,1.655,1.693),(205,184,153,126,112,92))*scale,
              0,reference.shape[0]-1.001)
    a,b=u.astype(int),v.astype(int)
    dx,dy=(u-a)[:,None],(v-b)[:,None]
    return ((1-dy)*((1-dx)*reference[b,a]+dx*reference[b,a+1])+
            dy*((1-dx)*reference[b+1,a]+dx*reference[b+1,a+1]))


def channels(part,points,normals,reference):
    x,y,z=points.T
    normals/=np.maximum(np.linalg.norm(normals,axis=1),1e-6)[:,None]
    cloth=np.array((.081,.091,.109))
    leather=np.array((.076,.081,.092))
    ink=np.array((.071,.081,.098))
    silver=np.array((.27,.29,.31))
    brass=np.array((.39,.32,.22))
    fabric=.52*np.sin(228*x+46*y+.30*np.sin(63*z))*np.cos(305*z+140*y)
    folds=.10*np.sin(28*x+20*z+9*y)+.13*np.sin(67*x-31*y)+.05*np.cos(118*x+14*z)
    surface=np.full(len(x),.72)
    metallic=np.full(len(x),.025)
    color=np.tile(cloth,(len(x),1))*(1+folds[:,None])
    relief=.00045*fabric
    if part=="QuHun_Hat":
        radius=np.hypot(x,(y-.025)/.94)
        angle=np.arctan2(x,-(y-.025)/.94)
        band=smooth(.227,.245,radius)
        weave=np.sin(345*radius+.92*np.sin(55*angle))*np.cos(115*angle+37*radius)
        vertical=(.52+.48*np.cos(60*angle+2*np.cos(559*z)))
        horizontal=.5+.5*np.sin(1100*z)
        alternating=(.55+.45*np.cos(60*angle+np.pi*np.round(z*630/np.pi)))
        embroidered=band*np.clip(.43*vertical+.62*horizontal*alternating-.20,0,1)
        color=ink*(1+.34*weave[:,None]+.17*folds[:,None])
        color+=embroidered[:,None]*np.array((.069,.064,.062))
        surface=.77-.19*embroidered
        metallic+=.10*embroidered
        relief=.00075*weave+.0012*embroidered
    elif part.startswith(("QuHun_HatCurtain","QuHun_RearTie","QuHun_BackDrape")):
        border=.22+.78*smooth(.54,.95,np.abs(np.sin(111*x+34*y+.32*np.sin(18*z))))
        twill=np.cos(308*x+177*y)*np.cos(431*z-63*y)
        color=ink*(1+.31*folds[:,None]+.17*border[:,None])
        surface=.82-.09*border
        relief=.00039*twill
    elif part.startswith("QuHun_Shoulder"):
        shoulder=smooth(.141,.195,abs(x))
        arc=smooth(.65,.97,.5+.5*np.cos(200*z+60*abs(x)))
        silveriness=arc*(.65+.35*shoulder)
        color=leather*(1-silveriness[:,None])+.82*silveriness[:,None]*silver
        metallic+=.59*silveriness
        surface=.78-.23*silveriness
        relief+=.0010*arc
    elif part=="QuHun_ChestCollar":
        arc=smooth(.66,.98,.5+.5*np.cos(310*z-1230*x*x))
        color=leather+arc[:,None]*np.array((.035,.038,.042))
        surface=.80-.11*arc
        metallic+=.17*arc
        relief+=.0008*arc
    elif part=="QuHun_OuterApron":
        low=.465+.08*(abs(x)/.16)**2+.10*x
        seam=smooth(.005,.018,z-low)*(1-smooth(.021,.029,z-low))
        motif=.45+.55*np.cos(83*x+3*np.sin(52*z))*np.cos(84*z+.3*np.cos(22*x))
        trim=.32*seam+.09*motif
        color=leather+trim[:,None]*np.array((.088,.095,.12))
        surface=.78-.15*trim
        relief+=.0006*trim
    elif part=="QuHun_InnerSkirt":
        vertical=.28+.72*(.5+.5*np.cos(103*x+5*np.sin(3*z)))
        color=cloth*(.83+.24*vertical[:,None]+.24*folds[:,None])
        relief+=.00035*vertical
        surface[:]=.79
    elif part=="QuHun_Body":
        span=np.interp(z,(.82,.94,1.07,1.23,1.39),(.32,.286,.236,.209,.195))
        arm=smooth(span-.024,span+.038,abs(x))*smooth(.805,.923,z)*(1-smooth(1.363,1.47,z))
        bands=arm*smooth(.58,.975,.5+.5*np.cos(122*z+32*y-17*np.abs(x)))
        boot=1-smooth(.075,.170,z)
        glove=smooth(.294,.351,abs(x))*(1-smooth(.874,.943,z))*smooth(.76,.81,z)
        belt=smooth(1.025,1.053,z)*(1-smooth(1.113,1.133,z))*(1-smooth(.153,.177,abs(x)))
        rings=smooth(.70,.99,.5+.5*np.sin(118*x+5*y))*belt
        color+=.063*bands[:,None]
        color=color*(1-(.68*boot+.60*glove)[:,None])+leather*(.68*boot+.60*glove)[:,None]
        color+=.48*rings[:,None]*brass
        surface-=.15*boot+.10*glove+.17*rings
        metallic+=.42*rings
        relief+=.0010*bands+.0007*rings
        skin_edge=np.interp(z,(1.495,1.53,1.609,1.674,1.706),(.029,.044,.064,.065,.047))
        face=(1-smooth(skin_edge-.010,skin_edge+.004,abs(x)))*smooth(1.479,1.523,z)
        face *= (1-smooth(-.006,.023,y))*(1-smooth(1.675,1.715,z))
        color*=1-face[:,None]
        sample=sample_face(reference,x,z) if reference is not None else np.tile((.61,.46,.37),(len(x),1))
        front=smooth(.18,.74,-normals[:,1])*.86
        neutral=np.array((.58,.44,.36))
        flesh=front[:,None]*sample+(1-front[:,None])*neutral
        color+=face[:,None]*flesh
        fingertip = glove*(1-smooth(.822,.854,z))*smooth(.326,.344,abs(x))
        color = color*(1-fingertip[:,None])+fingertip[:,None]*neutral*.82
        surface=surface*(1-face)+.68*face
        relief*=1-.85*face
    return np.clip(color,0,1),np.clip(surface,.21,.93),metallic,relief


def bleed(mask,frame,n=6):
    for _ in range(n):
        updated=mask.copy()
        for axis in (0,1):
            for shift in (-1,1):
                adjacent=np.roll(mask,shift,axis=axis)
                fill=adjacent&~updated
                frame[fill]=np.roll(frame,shift,axis=axis)[fill]
                updated[fill]=True
        mask=updated
    return frame


def save_image(output,name,channels,linear):
    rgba=np.dstack((channels,np.ones(channels.shape[:2],dtype=np.float32)))
    texture=image_texture(name,rgba,linear=linear)
    texture.filepath_raw=str(output/(name+".png"))
    texture.file_format="PNG"
    texture.save()
    texture.pack()
    return texture


def make_material(base,normal,mr):
    material=bpy.data.materials.new("QuHun_BlackTravelRobe")
    material.use_nodes=True
    tree=material.node_tree
    shader=next(node for node in tree.nodes if node.type=="BSDF_PRINCIPLED")
    base_node,normal_node,mr_node=(tree.nodes.new("ShaderNodeTexImage") for _ in range(3))
    base_node.image,normal_node.image,mr_node.image=base,normal,mr
    tree.links.new(base_node.outputs["Color"],shader.inputs["Base Color"])
    tangent=tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(normal_node.outputs["Color"],tangent.inputs["Color"])
    tree.links.new(tangent.outputs["Normal"],shader.inputs["Normal"])
    split=tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(mr_node.outputs["Color"],split.inputs["Color"])
    tree.links.new(split.outputs["Green"],shader.inputs["Roughness"])
    tree.links.new(split.outputs["Blue"],shader.inputs["Metallic"])
    return material


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("whitebox",type=Path)
    parser.add_argument("generated_face_reference",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    meshes,rig=import_asset(args.whitebox.resolve())
    if rig or len(meshes)!=13:
        raise ValueError("材料图集需要曲魂未绑骨的 13 部件白模")
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    image=read_reference(args.generated_face_reference.resolve())
    meshes.sort(key=lambda obj:obj.name)
    smart_uv(meshes)
    position,normal,ids=raster_atlas(meshes)
    base=np.zeros_like(position)
    mr=np.zeros_like(position)
    relief=np.zeros(ids.shape,dtype=np.float32)
    counts={}
    for index,mesh in enumerate(meshes,1):
        select=ids==index
        color,roughness,metal,heights=channels(mesh.name,position[select],normal[select],image)
        base[select]=color
        mr[select]=np.stack((np.ones_like(roughness),roughness,metal),axis=1)
        relief[select]=heights
        counts[mesh.name]=int(np.count_nonzero(select))
    if min(counts.values())<20:
        raise ValueError(f"部件图集分配异常 {counts}")
    mask=ids>0
    dy,dx=np.gradient(bleed(mask,relief))
    tangents=np.stack((-110*dx,-110*dy,np.ones_like(dx)),axis=2)
    tangents=.5+.5*tangents/np.linalg.norm(tangents,axis=2)[:,:,None]
    material=make_material(save_image(out,"basecolor",bleed(mask,base),False),
                           save_image(out,"normal",tangents,True),
                           save_image(out,"metallic-roughness",bleed(mask,mr),True))
    for mesh in meshes:
        mesh.data.materials.clear()
        mesh.data.materials.append(material)
        for face in mesh.data.polygons:
            face.material_index=0
    glb=out/"QuHun-local-pbr.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(out/"QuHun-local-pbr.blend"))
    bpy.ops.export_scene.gltf(filepath=str(glb),export_format="GLB",use_selection=True,export_animations=False)
    report={"whitebox_sha256":file_sha256(args.whitebox),"output_sha256":file_sha256(glb),
            "generated_reference_sha256":file_sha256(args.generated_face_reference),
            "atlas_size":SIZE,"covered_texels_per_mesh":counts,"paid_points":0,
            "reference_notes":"色服分区来自第078与089集设定板。脸部使用已生成正面图局部，帽檐、金属边、布纹及微表面依分件和几何坐标手工设定。",
            "heldout":"第078集 00:12:05.713、第089集 00:03:04.713 保留作图像复核。"}
    (out/"bake-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(report)


if __name__=="__main__":
    main()

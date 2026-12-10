"""以原片色区和本地生成正面参考制作曲魂可回读的 PBR 图集。"""

import argparse
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0,str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_rig import import_asset, mesh_snapshot
from blender_s4_fracture import image_texture
from blender_s4_qu_hun_rig import limb_masks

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


def eye_shape(points):
    x, _, z = points.T
    across = (abs(x) - .032) / .016
    center = 1.643 + .0030 * across
    return across, z - center


def refine_profile(mesh, body_surface):
    snapshot = mesh_snapshot(mesh)
    points = snapshot.points
    x, y, z = points.T
    if mesh.name == "QuHun_Body":
        _, source, lookup = np.unique(np.round(points * 1e6).astype(np.int64), axis=0,
                                      return_index=True, return_inverse=True)
        edges = np.unique(np.sort(lookup[snapshot.edges], axis=1), axis=0)
        arm, _ = limb_masks(points[source], edges)
        hand = smooth(.310, .362, abs(x)) * (1 - smooth(.868, .934, z))
        taper = .40 * arm[lookup] * (1 - hand) * smooth(.797, .896, z) * (1 - smooth(1.101, 1.275, z))
        arm_axis = np.interp(z, (.84, .906, 1.163, 1.417), (.352, .331, .246, .180))
        cuffs = taper * (1 - smooth(.887, .987, z))
        points[:, 0] = np.sign(x) * (abs(x) + (arm_axis - abs(x)) * taper)
        points[:, 1] += (.013 - y) * taper
        points[:, 2] += cuffs * .112
        eye, eye_height = eye_shape(points)
        eye_region = np.exp(-.65 * eye ** 4) * (1 - smooth(-.058, -.025, y))
        socket = np.exp(-(eye_height / .0105) ** 2)
        upper_lid = np.exp(-((eye_height - .007) / .0061) ** 2)
        lower_lid = np.exp(-((eye_height + .007) / .0068) ** 2)
        brow = np.exp(-((eye_height - .017) / .0068) ** 2)
        points[:, 1] += eye_region * (.0040 * socket - .0023 * upper_lid - .0013 * lower_lid - .0017 * brow)
    elif mesh.name.startswith("QuHun_Shoulder_") or mesh.name == "QuHun_ChestCollar":
        collar = mesh.name == "QuHun_ChestCollar"
        old_y = y.copy()
        if collar:
            points[:, 2] += .019 * (1 - smooth(1.287, 1.395, z))
        else:
            shoulder = smooth(.114, .203, abs(x))
            # 收合外端角，使肩片沿肩线倾斜。
            lower_edge = 1 - smooth(1.320, 1.406, z)
            points[:, 0] -= np.sign(x) * shoulder * (.006 + .017 * lower_edge)
            points[:, 2] += .012 + .008 * (1 - shoulder) + .010 * lower_edge
        for index, (px, _, pz) in enumerate(points):
            body, _, _, _ = body_surface.ray_cast(Vector((px, -1, pz)), Vector((0, 1, 0)))
            if body is None:
                continue
            clearance = body.y - old_y[index]
            margin, thickness = (.0040, .57) if collar else (.0017, .52)
            points[index, 1] = body.y - margin - clearance * thickness
    elif mesh.name == "QuHun_Hat":
        radius = np.hypot(x, (y - .025) / .94)
        angle = np.arctan2(x, -((y - .025) / .94))
        level = z - .018 - .015 * np.cos(angle) * radius / .25
        brim = smooth(.206, .246, radius)
        points[:, 2] += .43 * brim * (level - 1.696)
        edge = smooth(.223, .246, radius) * (1 - smooth(1.704, 1.716, level))
        points[:, 0] *= 1 + .011 * edge
        points[:, 1] += .011 * edge * (y - .025)
    else:
        return
    inverse = mesh.matrix_world.inverted()
    for vertex, point in zip(mesh.data.vertices, points, strict=True):
        vertex.co = inverse @ Vector(point)
    mesh.data.update()


def waist_cord_x(height):
    return .077 + .034 * np.sin(height * np.pi * .70) - .026 * height


def add_waist_trim(mesh):
    snapshot = mesh_snapshot(mesh)
    surface = BVHTree.FromPolygons(snapshot.points, snapshot.triangles.tolist(), all_triangles=True)
    inverse = mesh.matrix_world.inverted()
    geometry = bmesh.new()
    geometry.from_mesh(mesh.data)
    rings = []
    try:
        # 两股绳沿前襟右侧垂落，末梢收至同一粒暗铜坠。
        for strand in (0, 1):
            rings.clear()
            for index, fraction in enumerate(np.linspace(0, 1, 24)):
                x = waist_cord_x(fraction) + .008 * strand * np.sin(fraction * np.pi)
                z = 1.077 - .251 * fraction
                point, _, _, _ = surface.ray_cast(Vector((x, -1, z)), Vector((0, 1, 0)))
                if point is None:
                    raise ValueError("曲魂腰绳失去前襟底面")
                y = point.y - .004 - .006 * np.sin(fraction * np.pi)
                radius = .0023 if strand == 0 else .0017
                if index >= 20 and strand == 0:
                    radius += .006 * np.sin((index - 19) * np.pi / 5)
                rings.append([
                    geometry.verts.new(inverse @ Vector((x + radius * np.cos(angle),
                                                         y + radius * np.sin(angle), z)))
                    for angle in np.arange(8) * np.pi / 4
                ])
            geometry.faces.new(tuple(reversed(rings[0])))
            for upper, lower in zip(rings, rings[1:]):
                for index in range(8):
                    after = (index + 1) % 8
                    side = geometry.faces.new((upper[index], upper[after], lower[after], lower[index]))
                    side.smooth = True
            geometry.faces.new(rings[-1])
        bmesh.ops.recalc_face_normals(geometry, faces=list(geometry.faces))
        geometry.to_mesh(mesh.data)
    finally:
        geometry.free()


def add_eyes(body_surface):
    geometry = bmesh.new()
    segments = 32
    try:
        for sign in (-1, 1):
            def eye_point(radius, angle, depth):
                x = sign * (.032 + radius * .0148 * np.cos(angle))
                base_z = 1.643 + .003 * (abs(x) - .032) / .016
                z = base_z + radius * .0055 * np.sin(angle)
                hit, _, _, _ = body_surface.ray_cast(Vector((x, -1, z)), Vector((0, 1, 0)))
                if hit is None:
                    raise ValueError("曲魂眼球缺少眼窝表面")
                return geometry.verts.new((x, hit.y + depth, z))

            rings = []
            for radius, depth in ((.28, -.0025), (.53, -.0021), (.72, -.0016), (.89, -.0011), (1, -.0005), (1, .0008)):
                rings.append([eye_point(radius, index * 2 * np.pi / segments, depth) for index in range(segments)])
            center = eye_point(0, 0, -.0027)
            for segment in range(segments):
                after = (segment + 1) % segments
                geometry.faces.new((center, rings[0][segment], rings[0][after])).smooth = True
                for inner, outer in zip(rings, rings[1:]):
                    geometry.faces.new((inner[segment], outer[segment], outer[after], inner[after])).smooth = True
            geometry.faces.new(rings[-1])
        bmesh.ops.recalc_face_normals(geometry, faces=list(geometry.faces))
        mesh = bpy.data.meshes.new("QuHun_Eyes")
        geometry.to_mesh(mesh)
    finally:
        geometry.free()
    eyes = bpy.data.objects.new("QuHun_Eyes", mesh)
    bpy.context.scene.collection.objects.link(eyes)
    return eyes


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


def close_up_channels(part, points, normals, reference):
    color, roughness, metal, relief = channels(part, points, normals, reference)
    x, y, z = points.T
    if part == "QuHun_Hat":
        radius = np.hypot(x, (y - .025) / .94)
        angle = np.arctan2(x, -((y - .025) / .94))
        level = z - .018 - .015 * np.cos(angle) * radius / .25
        band = smooth(.230, .246, radius) * smooth(1.675, 1.684, level) * (1 - smooth(1.713, 1.730, level))
        stitch = (level - 1.681) / .010
        rails = smooth(.72, .91, abs(np.cos(stitch * np.pi)))
        row = np.floor(stitch)
        warp = smooth(.36, .73, np.cos(55 * angle + np.pi * row))
        weave = smooth(.26, .88, np.sin(540 * radius + 1.25 * np.cos(63 * angle)))
        tiles = band * np.clip(.73 * rails + .91 * warp * (1 - .72 * rails), 0, 1)
        color *= (.37 + .10 * weave[:, None]) * (1 - .65 * band[:, None])
        color += tiles[:, None] * np.array((.053, .067, .081))
        relief = .00019 * weave + .00175 * tiles
        roughness = np.clip(.87 - .21 * tiles, .2, .9)
    elif part == "QuHun_Eyes":
        eye, height = eye_shape(points)
        iris = 1 - smooth(.0046, .0059, np.hypot(abs(x) - .032, height))
        pupil = 1 - smooth(.0022, .0030, np.hypot(abs(x) - .032, height))
        edge = smooth(.56, 1, np.hypot(eye / .925, height / .0055))
        clear = np.array((.203, .193, .184))
        brown = np.array((.059, .041, .034))
        color = (clear + iris[:, None] * (brown - clear)) * (1 - .83 * pupil[:, None])
        color *= 1 - .46 * edge[:, None]
        roughness = .67 - .16 * iris
        metal[:] = 0
        relief[:] = 0
    elif part.startswith("QuHun_Shoulder_"):
        width = abs(x)
        strip = smooth(.80, .96, np.cos(208 * z + 73 * width))
        pin = smooth(.971, .997, np.cos(220 * width - 40 * z)) * strip
        color = np.array((.029, .033, .042)) + strip[:, None] * np.array((.065, .079, .094))
        color += pin[:, None] * np.array((.104, .121, .138))
        roughness = .76 - .17 * strip
        metal = .025 + .52 * pin + .22 * strip
        relief = .0010 * strip + .0005 * pin
    elif part == "QuHun_ChestCollar":
        cord = smooth(.67, .97, np.cos(364 * (z - 4.4 * x * x)))
        color = color * .52 + cord[:, None] * np.array((.036, .044, .051))
        relief += .00112 * cord
    elif part == "QuHun_OuterApron":
        height = np.clip((1.077 - z) / .251, 0, 1)
        cord_x = waist_cord_x(height)
        cord = (1 - smooth(.004, .011, abs(x - cord_x))) * smooth(.825, .836, z) * (1 - smooth(1.072, 1.079, z))
        pendant = 1 - smooth(.54, 1.0, np.hypot((x - waist_cord_x(.95)) / .010, (z - .837) / .015))
        color = color * .70 + cord[:, None] * np.array((.037, .030, .023))
        color += pendant[:, None] * np.array((.119, .088, .049))
        metal += pendant * .38
        relief += .0003 * cord + .0007 * pendant
    elif part == "QuHun_Body":
        width = abs(x)
        span = np.interp(z, (.84, .94, 1.08, 1.22, 1.40), (.30, .275, .222, .207, .195))
        arm = smooth(span - .031, span + .009, width) * smooth(.852, .913, z) * (1 - smooth(1.357, 1.452, z))
        turn = 290 * (z + .24 * width) + 19 * y
        wraps = arm * smooth(.56, .94, np.cos(turn))
        edge = arm * smooth(.86, .987, np.cos(turn + .51))
        stitches = edge * smooth(.75, .98, np.cos(680 * y + 124 * width))
        chest = (1 - smooth(.078, .151, width)) * (1 - smooth(-.087, -.049, y))
        closure = (1 - smooth(.001, .0045, abs(x - (.022 + 1.00 * (1.22 - z))))) * chest
        closure *= smooth(1.072, 1.091, z) * (1 - smooth(1.339, 1.362, z))
        face_edge = np.interp(z, (1.49, 1.54, 1.61, 1.67, 1.703), (.025, .049, .068, .063, .043))
        face = (1 - smooth(face_edge - .008, face_edge + .001, width)) * smooth(1.480, 1.526, z)
        face *= (1 - smooth(-.005, .024, y)) * (1 - smooth(1.680, 1.708, z))
        # 把原正面参考的眼线对准几何眼窝，补偿帽檐阴影下被低通的眼眉。
        eye_shift = .011 * smooth(1.601, 1.637, z) * (1 - smooth(1.652, 1.684, z))
        sample = sample_face(reference, x * 1.08, z + eye_shift)
        local_average = (sample_face(reference, x - .0038, z + eye_shift) +
                         sample_face(reference, x + .0038, z + eye_shift)) * .5
        sample = np.clip(sample + .52 * (sample - local_average), 0, 1)
        eye, lid_height = eye_shape(points)
        lid_arch = np.maximum(0, 1 - eye ** 2)
        lid_edge = np.exp(-((lid_height - .0040 * lid_arch) / .0018) ** 2)
        lid_edge *= (1 - smooth(.82, 1.08, abs(eye)))
        eyebrow = np.exp(-((lid_height - .014 - .0041 * lid_arch) / .0029) ** 2)
        eyebrow *= (1 - smooth(.75, 1.20, abs(eye)))
        sample *= 1 - (.38 * lid_edge + .43 * eyebrow)[:, None]
        shade = 1 - .22 * smooth(1.645, 1.688, z)
        projection = face * (.65 + .35 * smooth(-.06, .51, -normals[:, 1]))
        cloth = color * (.73 + .27 * face[:, None])
        cloth += (wraps * .023 + edge * .025 + stitches * .041 + closure * .029)[:, None]
        color = cloth * (1 - projection[:, None]) + (projection * shade)[:, None] * sample
        relief += .0018 * wraps + .0012 * edge + .0006 * stitches + .0010 * closure
    return np.clip(color, 0, 1), roughness, np.clip(metal, 0, 1), relief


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
    parser.add_argument("--close-up", action="store_true", help="细化斗笠、面部、肩袖及腰部近景")
    args=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    meshes,rig=import_asset(args.whitebox.resolve())
    if rig or len(meshes)!=13:
        raise ValueError("材料图集需要曲魂未绑骨的 13 部件白模")
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    image=read_reference(args.generated_face_reference.resolve())
    meshes.sort(key=lambda obj:obj.name)
    if args.close_up:
        body = next(mesh for mesh in meshes if mesh.name == "QuHun_Body")
        refine_profile(body, None)
        snapshot = mesh_snapshot(body)
        body_surface = BVHTree.FromPolygons(snapshot.points, snapshot.triangles.tolist(), all_triangles=True)
        for mesh in meshes:
            if mesh != body:
                refine_profile(mesh, body_surface)
        add_waist_trim(next(mesh for mesh in meshes if mesh.name == "QuHun_OuterApron"))
        meshes.append(add_eyes(body_surface))
    smart_uv(meshes)
    position,normal,ids=raster_atlas(meshes)
    base=np.zeros_like(position)
    mr=np.zeros_like(position)
    relief=np.zeros(ids.shape,dtype=np.float32)
    counts={}
    shade = close_up_channels if args.close_up else channels
    for index,mesh in enumerate(meshes,1):
        select=ids==index
        color,roughness,metal,heights=shade(mesh.name,position[select],normal[select],image)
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
            "atlas_size":SIZE,"covered_texels_per_mesh":counts,"paid_points":0,"close_up":args.close_up,
            "reference_notes":"色服分区来自第078与089集设定板。脸部使用已生成正面图局部，帽檐、金属边、布纹及微表面依分件和几何坐标手工设定。",
            "heldout":"第078集 00:12:05.713、第089集 00:03:04.713 保留作图像复核。"}
    (out/"bake-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(report)


if __name__=="__main__":
    main()

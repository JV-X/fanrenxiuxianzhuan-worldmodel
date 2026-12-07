"""在蒙皮后按原衣片分区，让外袍表层和内衬一起避开身体。"""

import numpy as np
from mathutils.bvhtree import BVHTree

from blender_s4_wang_chan_rig import RobePoseCorrection

CONTACT_REGIONS = {
    "01": ("FrontFlap", "Skirt", "Torso"),
    "06": ("Torso", "LeftSleeve"),
    "07": ("Torso", "RightSleeve"),
}
SAMPLES = np.array(((1/3, 1/3, 1/3), (.6, .4, 0), (0, .6, .4), (.4, 0, .6),
                    (.74, .13, .13), (.13, .74, .13), (.13, .13, .74)))


class PanelClearance:
    """使用已蒙皮几何，独立于动作名、帧号与人形骨骼角度。"""

    def __init__(self, robe, colliders, regions):
        self.folds = RobePoseCorrection(robe, colliders["01"])
        self.half = self.folds.outer_count
        self.faces = robe.triangles
        self.full_faces = self.faces.tolist()
        self.collision_faces = {key: mesh.triangles.tolist() for key, mesh in colliders.items()}
        self.outside_faces = {
            key: mesh.triangles[np.all(mesh.triangles < len(mesh.points) // 2, axis=1)].tolist()
            for key, mesh in colliders.items()
        }
        self.allowed_faces = {key: np.isin(regions, allowed) for key, allowed in CONTACT_REGIONS.items()}

        # 两层的对角线不同，顶点成对取并集可同时保住面料和内衬的长度。
        edges = np.unique(np.sort(robe.edges % self.half, axis=1), axis=0)
        self.first, self.second = edges[edges[:, 0] != edges[:, 1]].T
        self.degree = np.maximum(1, np.bincount(self.first, minlength=self.half) +
                                 np.bincount(self.second, minlength=self.half))[:, None]
        middle = (robe.points[:self.half] + robe.points[self.half:]) * .5
        self.neutral = np.linalg.norm(middle[self.first] - middle[self.second], axis=1)

    def correct(self, earlier, posed):
        half = self.half
        points = (earlier[:half] + earlier[half:]) * .5
        thickness = (earlier[half:] - earlier[:half]) * .5
        bodies = self.trees(posed, self.collision_faces)
        exterior = self.trees(posed, self.outside_faces)
        for _ in range(25):
            surface = np.concatenate((points - thickness, points + thickness))
            movement, weight = self.push_contacts(surface, bodies, exterior)
            hit = weight > 0
            if not hit.any():
                break
            force = movement / np.maximum(weight, 1e-8)[:, None]
            for _ in range(6):
                ambient = self.neighbor_average(force)
                force = np.where(hit[:, None], .6 * force + .4 * ambient, .81 * ambient)
            points += .95 * force
            for _ in range(3):
                self.relax_edges(points)

        # 调整位置后再松开被挤到一起的衣褶，内外层保持原间距。
        points -= thickness
        self.folds.relax_folds(points, exterior["01"], hem_only=False, steps=30, strength=.20, spread=1)
        points += thickness
        return np.concatenate((points - thickness, points + thickness))

    @staticmethod
    def trees(points, faces):
        return {key: BVHTree.FromPolygons(points[key], triangles, all_triangles=True)
                for key, triangles in faces.items()}

    @staticmethod
    def outward_push(point, exterior, search_distance):
        nearest, normal, _, _ = exterior.find_nearest(point, search_distance)
        if nearest is None:
            return None
        normal = np.asarray(normal)
        deviation = (point - np.asarray(nearest)) @ normal
        if deviation > .010:
            return None
        return min(.010 - deviation, .045) * normal

    def push_contacts(self, surface, bodies, exterior):
        cloth = BVHTree.FromPolygons(surface, self.full_faces, all_triangles=True)
        movement = np.zeros((self.half, 3))
        weight = np.zeros(self.half)
        for key, body in bodies.items():
            # 完整双层和接缝找相交，推开方向由身体外壁决定。
            hits = sorted({face for face, _ in cloth.overlap(body) if self.allowed_faces[key][face]})
            faces = self.faces[hits]
            for vertices in faces:
                anchors = vertices % self.half
                for sample in SAMPLES:
                    point = sample @ surface[vertices]
                    push = self.outward_push(point, exterior[key], .10)
                    if push is not None:
                        np.add.at(movement, anchors, sample[:, None] * push)
                        np.add.at(weight, anchors, sample)
            for vertex in np.unique(faces):
                push = self.outward_push(surface[vertex], exterior[key], .11)
                if push is not None:
                    movement[vertex % self.half] += push * 1.8
                    weight[vertex % self.half] += 1.8
        return movement, weight

    def neighbor_average(self, values):
        first, second = self.first, self.second
        return np.column_stack([
            np.bincount(first, values[second, axis], minlength=self.half) +
            np.bincount(second, values[first, axis], minlength=self.half) for axis in range(3)
        ]) / self.degree

    def relax_edges(self, points):
        first, second = self.first, self.second
        vectors = points[first] - points[second]
        length = np.maximum(np.linalg.norm(vectors, axis=1), 1e-9)
        allowed = np.clip(length, self.neutral * .63, self.neutral * 1.4)
        impulse = vectors * (1 - allowed / length)[:, None]
        points += .55 * np.column_stack([
            np.bincount(second, impulse[:, axis], minlength=self.half) -
            np.bincount(first, impulse[:, axis], minlength=self.half) for axis in range(3)
        ]) / self.degree

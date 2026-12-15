"""Generate and audit the inward-wall chassis prototype."""
import json
import math
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch
from itertools import combinations
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import manifold3d as m
import numpy as np
from scipy.spatial import ConvexHull
from shapely import affinity
from shapely.geometry import Polygon, MultiPoint, LineString, Point, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
import trimesh

HERE = Path(__file__).resolve().parent
H, FLOOR, LAYER = 6.4, 1.6, .2
RIB_H = 2.0
ARM_H = 1.8
TILT = math.asin(4.2 / 37.6)
C, T = math.cos(TILT), math.tan(TILT)
GABLE_FOLD_Y, CORNER_Y = 15.8, 18.5
GABLE_RETURN_X, GABLE_ROOT_X = 11.05, 13.0
CLUTCH_R, CLUTCH_D, CLEARANCE = 5.75, 10., .5
GABLE_HW = ((3.7, 6.9, 9.5), (3.7, 38.6, 41.1))
SIDE_HW = ((2.3, 8.2, 8.7), (2.3, 26.9, 27.5))
NAME = "chassis_80x90_v3"
def mesh(vertices, faces):
    tm = trimesh.Trimesh(vertices, faces, process=False)
    if tm.volume < 0:
        tm.invert()
    solid = m.Manifold(m.Mesh64(tm.vertices, tm.faces.astype(np.uint64)))
    assert solid.status() == m.Error.NoError, solid.status()
    return solid


def loft(rings):
    n = len(rings[0])
    end = (len(rings) - 1) * n
    faces = [(0, i + 1, i) for i in range(1, n - 1)]
    faces += [(end, end + i, end + i + 1) for i in range(1, n - 1)]
    for j in range(0, end, n):
        for i in range(n):
            a, b = j+i, j+(i+1) % n
            faces.extend(((a, b, b+n), (a, b+n, a+n)))
    return mesh(np.concatenate(rings), faces)


def cross(shape):
    if shape.geom_type == "MultiPolygon":
        return m.CrossSection.batch_boolean([cross(p) for p in shape.geoms], m.OpType.Add)
    return m.CrossSection([np.asarray(orient(shape).exterior.coords)[:-1]]
                          + [np.asarray(r.coords)[:-1] for r in orient(shape).interiors])


def slab(shape, z0=0, z1=H):
    return cross(shape).extrude(z1-z0).translate((0, 0, z0))


def chamfered_outline(shape, bevel=.4, height=H):
    # The outline is nonconvex. Cap each polygon using constrained triangulation.
    from shapely import constrained_delaunay_triangles

    xy = np.asarray(orient(shape).exterior.coords)[:-1]
    edges = np.roll(xy, -1, axis=0)-xy
    normals = np.c_[-edges[:, 1], edges[:, 0]] / np.linalg.norm(edges, axis=1)[:, None]
    prev = np.roll(normals, 1, axis=0)
    inset = xy + bevel*(normals+prev)/(1+np.sum(normals*prev, axis=1))[:, None]
    vertices = np.concatenate([np.c_[r, np.full(len(r), z)]
                               for r, z in ((inset, 0), (xy, bevel), (xy, height))])
    n = len(xy)
    faces = []
    for r, start, reverse in ((inset, 0, True), (xy, 2*n, False)):
        lookup = {tuple(p): start+i for i, p in enumerate(r)}
        for tri in constrained_delaunay_triangles(Polygon(r)).geoms:
            face = [lookup[p] for p in list(orient(tri).exterior.coords)[:3]]
            faces.append(face[::-1] if reverse else face)
    for start in (0, n):
        for i in range(n):
            a, b = start+i, start+(i+1) % n
            faces.extend(((a,b,b+n), (a,b+n,a+n)))
    return mesh(vertices, faces)


def union(items):
    return m.Manifold.batch_boolean(list(items), m.OpType.Add)


class Wall:
    def __init__(self, name, gable, sign):
        self.name, self.gable, self.sign = name, gable, sign
        self.datum = 21.2 if gable else 16.2
        self.half, self.slope = (24.1, 5.9/30.8) if gable else (20.8, 4.2/37.6)
        self.relief, self.root = (10. if gable else 9.), CORNER_Y

    def point(self, u, v, z):
        n = self.datum + (z-FLOOR)*T + v
        return (u, self.sign*n, z) if self.gable else (self.sign*n, u, z)

    def rects(self, rows):
        return loft([[self.point(u,v,z) for u,v in
                      ((a,b),(c,b),(c,d),(a,d))] for z,a,c,b,d in rows])

    def slot(self, z0, half, inner, z1=H+.02):
        levels = [z0, 6., z1]
        return self.rects([(z, -half-self.slope*max(0,z-FLOOR),
                            half+self.slope*max(0,z-FLOOR), inner,
                            2/C+max(0,z-6.)) for z in levels])

    def spring(self, sign, throat):
        face = -.30/C
        if self.gable:
            def arm(x, y0, y1):
                return leg(x-.5,x+.5,y0,y1)

            def leg(x0, x1, y0, y1):
                a,b = sorted((sign*x0, sign*x1))
                return self.rects([(z,a,b,y0(z),y1(z)) for z in (0,H)])

            def inner(y):
                return lambda z: y-self.datum-(z-FLOOR)*T

            beam = union([
                arm(GABLE_ROOT_X,inner(GABLE_FOLD_Y-.5),inner(19.15)),
                leg(GABLE_RETURN_X-.5,GABLE_ROOT_X+.5,
                    inner(GABLE_FOLD_Y-.5),inner(GABLE_FOLD_Y+.5)),
                arm(GABLE_RETURN_X,inner(GABLE_FOLD_Y-.5),lambda z: face),
                leg(13.2,14.55,inner(CORNER_Y),inner(19.15)),
                # Widen only the contact tip to back the rounded boss.
                leg(10.05,12.05,lambda z: face-.45,lambda z: face),
            ])
        else:
            a,b = sorted((sign*self.relief, sign*(self.root+.15)))
            beam = self.rects([(z,a,b,face-1.2,face) for z in (0,H)])
        reach = (2.30-throat)/C
        top = 5.8 + reach
        tip = self.relief + 1.05
        uvs = [(sign*(tip+1.0*math.cos(angle)), math.sin(angle))
               for angle in np.linspace(0, math.pi, 25)]
        boss = loft([[self.point(u,face-.04+(depth+.04)*v,z) for u,v in uvs]
                     for z,depth in ((FLOOR-(2.30-throat),0),(FLOOR,reach),
                                     (5.8,reach),(top,0))])
        lead = loft([[self.point(u,face+.02-(depth+.02)*v,z) for u,v in uvs]
                     for z,depth in ((top,0),(H+.02,H+.02-top))])
        return (beam + boss)-lead, boss

    def pin(self):
        poly = ([(-24.1,0),(24.1,0),(30,30.8),(0,60),(-30,30.8)]
                if self.gable else [(-20.8,0),(20.8,0),(25,37.6),(-25,37.6)])
        return loft([[self.point(u,v,FLOOR+h) for u,h in poly] for v in (0,2/C)])

    def clutches(self):
        for u, lo, hi in (GABLE_HW if self.gable else SIDE_HW):
            r = (CLUTCH_R+CLEARANCE)/math.cos(math.pi/64)
            angles = np.arange(64)*math.tau/64
            env = MultiPoint([(a+r*math.cos(k), b+r*math.sin(k))
                              for a in (-u,u) for b in (lo,hi) for k in angles])
            outline = list(env.convex_hull.exterior.coords)[:-1]
            rings = [[self.point(x,-d/C,FLOOR+y) for x,y in outline]
                     for d in (0,CLUTCH_D+CLEARANCE)]
            vertices = np.concatenate((np.concatenate(rings),
                                       np.concatenate(rings)+[0,0,70]))
            hull = ConvexHull(vertices)
            faces = hull.simplices.copy()
            a,b,c = vertices[faces].transpose(1,0,2)
            flip = np.sum(np.cross(b-a,c-a)*hull.equations[:,:3],axis=1)<0
            faces[flip] = faces[flip,::-1]
            visible = [(r*.92*math.cos(k), (lo+hi)/2+r*.92*math.sin(k)) for k in angles]
            yield loft(rings), mesh(vertices,faces), loft([
                [self.point(x,-d/C,FLOOR+y) for x,y in visible] for d in (0,CLUTCH_D)])


WALLS = [Wall(n,g,s) for n,g,s in (("1",True,-1),("6",True,1),
                                  ("3",False,1),("9",False,-1))]


POSTS = [[(-34.5,34.5),(-28.5,12)],[(-9.5,34.5),(9.5,34.5)],
         [(34.5,34.5),(28.5,12)],[(-34.5,-44.5),(-28.5,-12)],
         [(-9.5,-34.5),(9.5,-34.5)],[(34.5,-44.5),(28.5,-12)]]
center = [(0, 7.5), (0, -7.5)]
points = sum(POSTS,[])


def turned(pt, rows):
    return loft([[(pt[0]+r*math.cos(a),pt[1]+r*math.sin(a),z)
                  for a in np.arange(64)*math.tau/64] for z,r in rows])


def chassis():
    rounded = box(-38,-48,38,38).buffer(2,quad_segs=16)
    outer_rim = rounded.buffer(1).difference(rounded.buffer(-2.2))
    pedestals = unary_union([Point(p).buffer(2.9) for p in points])
    struts = []
    for s in (-1, 1):
        paths = [
            [(s*24.5, 25), (s*34.5, 34.5), (s*38.9, 38.9)],
            [(s*24.5, -25), (s*34.5, -44.5), (s*38.9, -48.9)],
            [(s*19.5, 12), (s*28.5, 12), (s*38.9, 12)],
            [(s*19.5, -12), (s*28.5, -12), (s*38.9, -12)],
            [(s*9.5, 24.5), (s*9.5, 34.5), (s*9.5, 38.9)],
            [(s*9.5, -24.5), (s*9.5, -34.5), (s*9.5, -48.9)],
        ]
        struts.extend(LineString(path).buffer(1.1, cap_style=2) for path in paths)
    assert len(struts) == len(points) == 12
    wall_masks = unary_union([
        box(-25.8, 23.6, 25.8, 25.6), box(-25.8, -25.6, 25.8, -23.6),
        box(-20.5, -20.5, -18.6, 20.5), box(18.6, -20.5, 20.5, 20.5),
    ])
    filleted = (unary_union([outer_rim, pedestals, *struts, wall_masks])
                .buffer(2.0, join_style=1).buffer(-2.0, join_style=1)
                .simplify(0.03, preserve_topology=True).buffer(0))
    slot_clear = unary_union([
        box(-18.5, -23.5, 18.5, 23.5),
        box(-24.4, 20.6, 24.4, 23.5),
        box(-24.4, -23.5, 24.4, -20.6),
    ])
    rib_shape = filleted.intersection(rounded).difference(slot_clear)
    for w in WALLS:
        if w.gable:
            continue
        span = w.half+1.7
        backing = w.rects([(z,-span,span,.5/C,4.4/C) for z in (0,H)])
        section = slice_shape(backing, RIB_H/2)
        start = 0 if w.sign < 0 else 6
        for y, strut in zip((12, -12), struts[start+2:start+4]):
            overlap = strut.intersection(rib_shape).intersection(section).area
            assert overlap > 2.0, ("side strut/backing overlap", w.name, y, overlap)
            print(f"Wall {w.name}, side strut Y={y:+d}: backing overlap {overlap:.3f} mm^2")
    contacts = []
    for p in points:
        overlap = Point(p).buffer(2.9).intersection(rib_shape).area
        assert overlap > 3.0, ("outer pedestal frame overlap", p, overlap)
        contacts.append(overlap)
    print(f"12 outer pedestals: minimum rib overlap {min(contacts):.3f} mm^2")
    rib_solid = union([slab(g, 0, RIB_H) for g in getattr(rib_shape, 'geoms', [rib_shape])])
    valid(as_mesh(rib_solid), "Outer rib frame")
    truss = chamfered_outline(rounded) ^ union([
        slab(outer_rim), slab(pedestals), rib_solid
    ])
    rigid_parts, cuts, springs, bosses = [], [], [], []
    slots = []
    for w in WALLS:
        span = w.half+1.7
        backing = w.rects([(z,-span,span,.5/C,4.4/C) for z in (0,H)])
        rigid_parts.append(backing)
        slots.append(w.slot(FLOOR,w.half+.15,-.30/C))
        cuts.append(slots[-1])
        r = w.relief
        cuts.append(w.rects([(z,-r,r,-2.,.5/C+.001) for z in (0,FLOOR+.02)]))
        for s in (-1,1):
            spring,boss = w.spring(s,1.95)
            springs.append(spring)
            bosses.append(boss)
            if w.gable:
                a,b = sorted((s*19.4,s*24.4))
                rigid_parts.append(w.rects([(z,a,b,-2,1.1) for z in (0,FLOOR)]))
                rigid_parts.append(w.rects([(z,a,b,-2,-.30/C) for z in (0,H)]))
            else:
                a,b = sorted((s*w.root,s*(w.root+2.6)))
                rigid_parts.append(w.rects([(z,a,b,-2.8,1.1) for z in (0,FLOOR)]))
                rigid_parts.append(w.rects([(z,a,b,-2.8,-.30/C) for z in (0,H)]))
    for sx in (-1,1):
        for sy in (-1,1):
            x0,x1 = sorted((sx*14.3,sx*15.8))
            y0,y1 = sorted((sy*18.5,sy*20.9))
            rigid_parts.append(slab(box(x0,y0,x1,y1)))
    cutouts = union(cuts)
    pin_slots = union(slots)
    collision('outer ribs/pin slots', rib_solid, pin_slots)
    rigid = union([truss,*rigid_parts])-cutouts
    hub=unary_union([Point(p).buffer(2.8) for p in center])
    roof = LineString([(-13.6, 0.8), (0.0, 14.0), (13.6, 0.8)]).buffer(
        1.1, cap_style=2, join_style=2)
    cx, cy, R = 0.0, -1.2, 9.6
    arc_left = [(cx + R*math.cos(a), cy + R*math.sin(a))
                for a in np.linspace(math.pi, math.radians(295), 48)]
    tail_tip = [(9.8, -11.0)]
    arc_right = [(cx + R*math.cos(a), cy + R*math.sin(a))
                 for a in np.linspace(math.radians(330), math.tau, 24)]
    body_pts = [(-R, 4.7), (-R, cy)] + arc_left + tail_tip + arc_right + [(R, cy), (R, 4.7)]
    body = LineString(body_pts).buffer(1.1, cap_style=2, join_style=2)
    cardinal_ties = [
        LineString([(0, 7.5), (0, 22.5)]).buffer(0.9, cap_style=2),
        LineString([(0, -7.5), (0, -22.5)]).buffer(0.9, cap_style=2),
        LineString([(-17.5, 0.8), (-13.0, 0.8)]).buffer(0.9, cap_style=2),
        LineString([(13.0, 0.8), (17.5, 0.8)]).buffer(0.9, cap_style=2),
    ]
    emblem_shape = (unary_union([roof, body, *cardinal_ties, hub])
                    .buffer(0.7, join_style=1).buffer(-0.7, join_style=1)
                    .simplify(0.03, preserve_topology=True).buffer(0))
    assert not emblem_shape.intersects(LineString([(0, -4.5), (0, 4.5)]))
    arms = union([slab(g, 0, ARM_H) for g in getattr(emblem_shape, 'geoms', [emblem_shape])])
    collision('emblem/springs', arms, union(springs))
    # Keep nine layers under each lower capsule, with at least 0.40 mm clearance.
    for wall in WALLS:
        env,_,_=next(wall.clutches())
        low=env.bounding_box()[2]
        print(wall.name,'minimum Z',low)
        if low<4.15:
            assert low - ARM_H >= 0.40
    rigid+=slab(hub)+arms
    rigid-=pin_slots
    def post(p):
        return turned(p,[(H,2.2),(6.8,1.8),(7.8,1.8),(8.2,1.4)])
    rigid+=union(map(post,points+center))
    bezel_slots = unary_union([
        box(14.2, -50.1, 17.8, -47.7),
        box(26.2, -50.1, 29.8, -47.7),
        box(37.7, -39.8, 40.1, -36.2),
        box(37.7, -26.8, 40.1, -23.2),
    ])
    rigid -= slab(bezel_slots, 2.0, H + .02)
    return rigid+union(springs), rigid, springs, bosses




def as_mesh(solid):
    assert solid.status() == m.Error.NoError, solid.status()
    data = solid.to_mesh64()
    return trimesh.Trimesh(data.vert_properties[:,:3], data.tri_verts, process=False)


def valid(tm, name):
    face_groups = trimesh.graph.connected_components(tm.face_adjacency,
                                                     nodes=np.arange(len(tm.faces)))
    assert tm.is_watertight and tm.is_winding_consistent and tm.is_volume, name
    assert len(face_groups) == 1, (name, len(face_groups))
    print(f"{name}: watertight, consistent winding, one connected volume")


def collision(name, a, b):
    v = (a ^ b).volume()
    print(f"{name}: {v:.3f} mm^3")
    assert abs(v) < 1e-6, (name,v)


def cs_to_poly(cs):
    result = Polygon()
    for contour in cs.to_polygons():
        result = result.symmetric_difference(Polygon(contour).buffer(0))
    return result


def slice_shape(solid,z):
    return cs_to_poly(solid.slice(z))


def layers(solid, name, step_limit=0.225):
    areas, prev, prev_z, corner_pockets = [], None, None, 0
    unsupported_layers = {}
    top = solid.bounding_box()[5]
    layer_count = math.ceil(round(top / LAYER, 5))
    for i in range(layer_count):
        z = (i*LAYER + min((i+1)*LAYER, top))/2
        shape = slice_shape(solid,z)
        assert shape.area > 0
        areas.append(shape.area)
        if prev is not None:
            for p in getattr(shape,"geoms",(shape,)):
                assert p.intersection(prev).area > .01, (name,"floating",z,p.bounds)
            # The default keeps at least 43.75% overlap with the preceding 0.4 mm bead.
            prev_cs = solid.slice(prev_z)
            prev_buf = cs_to_poly(prev_cs.offset(step_limit))
            unsupported = shape.difference(prev_buf)
            for p in getattr(unsupported,"geoms",(unsupported,)):
                if p.area < .001:
                    continue
                # Miters can grow faster along the bisector than along either
                # printable flank. Only sub-nozzle local tips get this allowance.
                if p.length < .85 and p.difference(cs_to_poly(prev_cs.offset(.4))).area < 1e-5:
                    corner_pockets += 1
                else:
                    unsupported_layers[z] = unsupported_layers.get(z, 0) + p.area
        prev, prev_z = shape, z
    bed = slice_shape(solid,1e-5).area
    if unsupported_layers:
        spans = ', '.join(f'Z={z:.2f}: {area:.2f} mm^2' for z,area in unsupported_layers.items())
        raise AssertionError(f'{name}: {layer_count} layers, 0 floating islands; unsupported spans at {spans}')
    print(f"{name}: {layer_count} layers, 0 floating islands, no bridges required, "
          f"overhang check passed; bed contact {bed:.2f} mm^2, "
          f"minimum sampled layer {min(areas):.2f} mm^2; "
          f"{corner_pockets} sub-nozzle miter tips")


def audit(solid, rigid, springs, bosses):
    pins = [w.pin() for w in WALLS]
    z = FLOOR + 37.6
    side_x = max(abs(as_mesh(pin).vertices[:,0]).max() for pin in pins[2:])
    roof_x = min(slice_shape(pin,z).bounds[2] for pin in pins[:2])
    tuck = roof_x-side_x
    assert side_x <= 22.45 and abs(roof_x-23.014) < .001 and tuck >= .55
    print(f"Top view at h=37.6 mm: side X={side_x:.3f}, "
          f"roof X={roof_x:.3f}, inward tuck={tuck:.3f} mm")
    gable_tip_y = WALLS[1].point(0,-.30/C,0)[1]
    fold_length = (CORNER_Y-GABLE_FOLD_Y + GABLE_ROOT_X-GABLE_RETURN_X
                   + gable_tip_y-GABLE_FOLD_Y)
    lateral_gap = WALLS[2].point(0,-.30/C-1.2,0)[0] - (GABLE_ROOT_X+.5)
    assert fold_length >= 8 and lateral_gap >= 1.
    print(f"Gable fold: {fold_length:.3f} mm minimum free centerline length, "
          f"{lateral_gap:.3f} mm X clearance to the side leaf along the free leg")
    hardware, envelopes = [], []
    for i,(wall,pin) in enumerate(zip(WALLS,pins)):
        collision(f"Pin {wall.name} vs rigid chassis", rigid,pin)
        localized = union(bosses[2*i:2*i+2])
        collision(f"Pin {wall.name} overlap outside its bosses",solid-localized,pin)
        for j,boss in enumerate(bosses[2*i:2*i+2],1):
            spring = springs[2*i+j-1]
            flank = (-1,1)[j-1]
            u = flank*(wall.relief+1.05)
            if wall.gable:
                xs = as_mesh(spring).vertices[:,0]
                assert min(flank*xs) >= 10.
            axis = 1 if wall.gable else 0

            def radial_gap(z):
                probe = LineString([wall.point(u,v,z)[:2] for v in (-10,8)])
                leaf = slice_shape(spring,z).intersection(probe)
                rail = slice_shape(rigid,z).intersection(probe)
                leaf_edge = leaf.bounds[axis if wall.sign < 0 else axis+2]
                segments = getattr(rail,"geoms",(rail,))
                gaps = [wall.sign*(p.bounds[axis if wall.sign > 0 else axis+2]-leaf_edge)
                        for p in segments if not p.is_empty]
                return min(gap for gap in gaps if gap > 0)

            throat = C*radial_gap(3.)
            bed_gap = radial_gap(1e-5)
            assert abs(throat-1.95) < 1e-6 and bed_gap >= .80, (wall.name,throat,bed_gap)
            overlap = pin ^ boss
            assert overlap.volume() > .01
            points = overlap.to_mesh64().vert_properties[:,:3]
            radial = wall.sign*points[:,1 if wall.gable else 0]
            depth = C*max(radial-wall.datum-(points[:,2]-FLOOR)*T)
            assert .0499 <= depth <= .10, depth
            print(f"Pin {wall.name} boss {j}: {overlap.volume():.3f} mm^3, "
                  f"{depth:.3f} mm penetration; {throat:.2f} mm throat, "
                  f"{bed_gap:.3f} mm bed gap")
        for j,(env,sweep,visible) in enumerate(wall.clutches(),1):
            collision(f"Pin {wall.name} clutch {j}",solid,env)
            collision(f"Pin {wall.name} clutch {j} vertical sweep",solid,sweep)
            hardware.append(visible)
            envelopes.append((f"{wall.name}/{j}",env))
    for (a,first),(b,second) in combinations(envelopes,2):
        collision(f"Clutch {a} vs {b}",first,second)
    for i,j in combinations(range(4),2):
        collision(f"Pin {WALLS[i].name} vs {WALLS[j].name}",pins[i],pins[j])
    for shift in ((80,0,0),(0,90,0)):
        collision(f"Adjacent chassis {shift}",solid,solid.translate(shift))
    return pins,hardware,tuck





import sys, re
from zipfile import ZIP_DEFLATED
M = m.Manifold
window = unary_union([box(-19.65,-22,19.65,22),box(-26.15,-24.65,26.15,-20.5),
                      box(-26.15,20.5,26.15,24.65)])
rim = box(-38,-48,38,38).buffer(2)
blank = chamfered_outline(rim,.3,2.6)-slab(window)
(HERE/'stls').mkdir(exist_ok=True)
meshes = {}


def save(name, solid, count=1):
    tm = as_mesh(solid.simplify(.0002))
    file = HERE/'stls'/f'{name}.stl'
    tm.vertices=tm.vertices.round(5).astype(np.float32)
    tm.merge_vertices()
    tm.update_faces(tm.nondegenerate_faces(height=1e-10))
    tm.export(file)
    tm = trimesh.load_mesh(file)
    print(name,tm.volume,tm.body_count,tm.is_volume,flush=True)
    assert tm.is_volume and tm.body_count==count
    meshes[name]=tm
    return mesh(tm.vertices,tm.faces)


def parts(name):
    t = trimesh.load_mesh(HERE/'raw_stls'/f'xmas_{name}.stl')
    t.vertices[np.abs(t.vertices[:,2])<1e-5,2]=0
    if name=='snowman':
        groups=np.split(np.arange(len(t.faces)),np.cumsum([144,120,96,72,144,72,72,72,96,72]))
        return [mesh(t.vertices,t.faces[g]) for g in groups]
    return [mesh(p.vertices,p.faces) for p in t.split(only_watertight=False,repair=False)]


def tile_socket(p,snug=True):
    r=1.92 if snug else 2.05
    return turned(p,[(-.1,r+.6),(.5,r),(2.,r),(2.2,.8)])


def socket(p,snug=True):
    r=1.92 if snug else 2.05
    # Step inward by less than 0.45 per layer after the post tip.
    # Where there is no snow above the deck this leaves a small vent.
    rows=[(-.1,r+.6),(.5,r),(1.81,r)]
    for i in range(5):
        rows.extend([(1.88+i*.2,r-.44*i),(1.89+i*.2,max(.01,r-.44*(i+1)))])
    return turned(p,rows)


def trim_tips(solid):
    # Flatten only isolated sub-nozzle peaks just below their last layer.
    for i in range(13,math.ceil(solid.bounding_box()[5]/LAYER)):
        z=(i+.5)*LAYER
        section=slice_shape(solid,z)
        for p in getattr(section,'geoms',[section]):
            if 0<p.area<=.011:
                solid-=slab(p.buffer(.035),z-.015,16)
    return solid


def tiles(base):
    result=[]
    for i,pair in enumerate(POSTS):
        x=[-40,-13.333,13.333,40]
        j=i%3
        a,b=(.15,40) if i<3 else (-50,-.15)
        tile=(blank ^ slab(box(x[j]+(.15 if j else 0),a,x[j+1]-(.15 if j<2 else 0),b)))-union(map(tile_socket,pair))
        valid(as_mesh(tile),str(i))
        for k in range(13):
            section=slice_shape(tile,.1+k*.2)
            for piece in getattr(section,'geoms',[section]):
                assert not k or piece.intersection(prev).area>.01
            prev=section
        result.append(tile)
    for i,t in enumerate(result):
        collision(str(i),t.translate((0,0,H)),base)
        # Footprint is invariant throughout vertical travel; sockets widen downward.
        sweep=slab(slice_shape(t,2.5),0,32.6)
        for j,u in enumerate(result):
            if i!=j:
                collision(f'lift {i}/{j}',sweep,u)
                if i<j: collision('seam',t,u)
    save('test_6tile_blanks_80x90_v3',union(result),6)


def house_envelope():
    levels=[H-.1,H+16]
    core=[]
    wings=[]
    for z in levels:
        d=(z-FLOOR)*T+2/C+.35
        core.append([(sx*(16.2+d),sy*(21.2+d),z) for sx,sy in
                     [(-1,-1),(1,-1),(1,1),(-1,1)]])
    for w in WALLS[:2]:
        for sign in [-1,1]:
            rows=[]
            for z in levels:
                edge=sign*(24.45+(z-FLOOR)*w.slope)
                rows.append((z,min(0,edge),max(0,edge),-.35/C,2/C+.35))
            wings.append(w.rects(rows))
    return union([loft(core),*wings]).translate((0,0,-H))


def raw_parts(name):
    counts=json.loads((HERE/'raw_stls/counts.json').read_text())[name]
    tm=trimesh.load_mesh(HERE/'raw_stls'/f'xmas_{name}.stl',process=False)
    assert sum(counts)==len(tm.faces)
    for faces in np.split(tm.faces,np.cumsum(counts)[:-1]):
        p=trimesh.Trimesh(tm.vertices,faces)
        yield mesh(p.vertices,p.faces)


def scenery(base,pins):
    batches={}
    for name,count in [('tree',3),('gift',4),('gold',5),('snowman',1),('stand',1)]:
        batches[name]=save('xmas_'+name+'_v3',union(parts(name)),count)
    # makeRoof() already includes the panel slopes, hinge and all clutch pieces.
    roof=union(raw_parts('roof')).translate((0,0,FLOOR-H))
    assert roof.status()==m.Error.NoError
    seats=list(raw_parts('snow_seats'))
    meta=json.loads((HERE/'raw_stls/props_meta.json').read_text())
    assert len(seats)==len(meta)==8
    clip=slab(rim.intersection(box(-40,-40,40,40)),0,16)
    terrain=union(raw_parts('snow_drifts')).translate((0,0,2.60-7.00))
    scene=[]
    web_offsets=[]
    pockets=[]
    for data,seat in zip(meta,seats):
        x,y,seed=data['x'],data['y_stl'],data['seed']
        kind=data['kind'].lower()
        yaw=math.degrees(data['yaw_rad'])
        def prop(batch,angle,tilt=0,dz=0):
            part=min(batches[batch].decompose(),key=lambda p:np.linalg.norm(as_mesh(p).bounds.mean(axis=0)[:2]-[x,y]))
            return part.translate((-x,-y,dz)).rotate((tilt,0,angle)).translate((x,y,0))
        foot=prop(kind,yaw)
        pieces=[(kind,foot)]
        if kind=='gift':
            pieces.append(('gold',prop('gold',yaw).translate((0,0,foot.bounding_box()[5]))))
        elif seed==901:
            pieces.append(('gold',prop('gold',math.degrees(.54),90,-.625).translate((0,0,25.276))))
        top=2.6+data['seat_top_local']
        if seed==901:
            print('901 original minimum gap',min(roof.min_gap(p.translate((0,0,top-.5)),80)
                                                  for _,p in pieces))
        while min(roof.min_gap(p.translate((0,0,top-.5)),5) for _,p in pieces)<1.801:
            assert seed==901 and top>3.6
            top-=.05
        print(seed,'seat height',round(top-2.6,3))
        for label,p in pieces:
            placed=p.translate((0,0,top-.5))
            print(seed,label,'Roof 12 gap',roof.min_gap(placed,80))
            collision(f'{seed} {label}/roof',placed,roof)
            scene.append((label,placed))
            web_offsets.append(10.9-(top-.5))
        terrain+=seat.translate((0,0,top-10.9))
        outline=slice_shape(foot,.00001).buffer(.25)
        mouth=slice_shape(foot,.5).buffer(.25)
        # Trim spanning triangles as well as vertices under the foot.
        terrain-=slab(mouth.union(slice_shape(foot,1.9).buffer(.4)).convex_hull,top,16)
        pockets.append(M.hull_points(np.array([(a,b,z) for ring,z in [(outline,top-.5),(mouth,top)]
                                               for a,b in ring.exterior.coords])))
    cover=(chamfered_outline(rim,.3,2.6)+(terrain ^ clip))-house_envelope()
    cover-=union(pockets)
    cover-=union(socket(p,abs(p[0])==34.5) for p in points)
    components=sorted(cover.decompose(),key=lambda p:p.volume(),reverse=True)
    print('discarded volumes',[p.volume() for p in components[1:]][:10])
    assert all(abs(p.volume())<=2 for p in components[1:])
    cover=save('xmas_cover_snow_v3',trim_tips(components[0]))
    world=cover.translate((0,0,H))
    collision('cover posts',base,world)
    collision('cover/roof',cover,roof)
    gap=cover.min_gap(roof,80)
    print('cover/Roof 12 gap',gap)
    assert gap>=1.8
    for kind,p in scene: collision(kind,p,cover)
    for w,p in zip(WALLS,pins):
        collision('wall '+w.name,p,world)
        # Convex pin + a segment: endpoint hull is the entire continuous sweep.
        v=as_mesh(p).vertices
        d=65*C*np.array([0,w.sign*T,1] if w.gable else [w.sign*T,0,1])
        collision('sweep '+w.name,M.hull_points(np.vstack([v,v+d])),world)
    layers(cover,'xmas_cover_snow_v3',step_limit=.45)
    return cover,scene,web_offsets


def insert_test(base,pins):
    shape=box(-3.0,-10.3,3.0,10.3)
    # Flare the underside without opening either socket through the edge.
    holes=union(turned(p,[(-.1,2.21),(0,2.21),(.5,1.92),(1.81,1.92)]) for p in center)
    insert=save('test_center_insert_v3',slab(shape,0,2)-holes)
    for z,r in ((.001,2.21+(.001/.5)*(1.92-2.21)),(.5,1.92),(1.8,1.92)):
        section=slice_shape(insert,z)
        assert len(section.interiors)==2
        for p in center:
            expected=slice_shape(turned(p,[(0,r),(2,r)]),z)
            actual=min((Polygon(ring) for ring in section.interiors),
                       key=lambda hole: hole.centroid.distance(Point(p)))
            assert actual.symmetric_difference(expected).area < .0002, (p,z)
    print('Center insert: two closed full-round Ø3.84 mm socket bores')
    seated=insert.translate((0,0,H))
    collision('insert/chassis',seated,base)
    for wall,pin in zip(WALLS,pins):
        collision('insert/pin',seated,pin)
        for env,sweep,_ in wall.clutches():
            collision('insert/clutch',seated,env)
            collision('insert/sweep',seated,sweep)


def nameplates(base, cover):
    from matplotlib.textpath import TextPath
    from matplotlib.font_manager import FontProperties

    def engraving(text, font_path, height, w_max, pad, center_x):
        path = TextPath((0, 0), text, size=100, prop=FontProperties(fname=font_path))
        shape = Polygon()
        for contour in path.to_polygons():
            shape = shape.symmetric_difference(Polygon(contour).buffer(0))
        x0, y0, x1, y1 = shape.bounds
        scale = min(height / (y1-y0), (w_max-2*pad) / (x1-x0))
        shape = affinity.scale(shape, scale, scale, origin=(0, 0)).buffer(pad, join_style=1)
        x0, y0, x1, y1 = shape.bounds
        shape = affinity.translate(shape, -(x0+x1)/2, -(y0+y1)/2)
        mirrored = affinity.scale(shape, xfact=-1, origin=(0, 0))
        mirrored = affinity.translate(mirrored, xoff=center_x)
        layers_cut = []
        for z0, z1, inset in ((-.02, .20, 0.0), (.20, .40, -.18), (.40, .60, -.36)):
            cut = mirrored if inset == 0 else mirrored.buffer(inset, join_style=1).buffer(0)
            if not cut.is_empty:
                layers_cut.extend(slab(g, z0, z1) for g in getattr(cut, 'geoms', [cut]) if g.area > 1e-4)
        return union(layers_cut)

    def peg(x):
        return loft([[(x+a, b, z) for a, b in
                      [(-half, low), (half, low), (half, high), (-half, high)]]
                     for z, half, low, high in
                     [(1.78, 1.68, -1.05, 3.05), (3.60, 1.68, -1.05, 3.05),
                      (3.90, 1.38, -.75, 2.75)]])

    def corner_arc(start, end):
        return [(39.80 + 2.0*math.cos(a), -49.80 + 2.0*math.sin(a))
                for a in np.linspace(math.radians(start), math.radians(end), 24)]

    def plate(name, profile, to_bed, text, font, height, w_max, pad, center_x, pegs):
        profile_xz = affinity.affine_transform(profile, to_bed)
        body = slab(profile_xz, -H/2, H/2).transform(
            [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0]])
        solid = (body + union(map(peg, pegs))) - engraving(
            text, '/System/Library/Fonts/'+font, height, w_max, pad, center_x)
        solid = save(name, solid)
        valid(meshes[name], name)
        return solid

    front_profile = Polygon([(9.50, -51.80)] + corner_arc(270, 315)
                            + [(39.92, -50.00), (9.50, -50.00)])
    front_profile = front_profile.intersection(
        Polygon([(-100, -120), (100, -120), (100, -110.08), (-100, 89.92)]))
    side_profile = Polygon([(41.80, -12.00)] + corner_arc(360, 310)
                           + [(40.00, -49.80), (40.00, -12.00)])
    side_profile = side_profile.intersection(
        Polygon([(100, 100), (-100, 100), (-100, 90.08), (100, -109.92)]))
    front = plate('nameplate_front_v3', front_profile, [-1, 0, 0, 1, 25.60, 51.80],
                  'congrats 琳小轩', 'STHeiti Medium.ttc', 3.8, 27.5, .06, .5, (9.60, -2.40))
    side = plate('nameplate_side_v3', side_profile, [0, -1, -1, 0, -31.86, 41.80],
                 'GCR leader summit', 'Supplemental/DIN Alternate Bold.ttf',
                 3.6, 34.5, .04, -.5, (6.14, -6.86))
    mounted_front = front.transform([[-1, 0, 0, 25.60], [0, 0, 1, -51.8], [0, 1, 0, 3.2]])
    mounted_side = side.transform([[0, 0, -1, 41.8], [-1, 0, 0, -31.86], [0, 1, 0, 3.2]])
    seated_cover = cover.translate((0, 0, H))
    for label, mounted in [('Front', mounted_front), ('Side', mounted_side)]:
        assert np.allclose(np.array(mounted.bounding_box())[[2, 5]], [0, H], atol=1e-6)
        axis, expected, tolerance = ((0, (9.50, 41.22), (.01, .1)) if label == 'Front'
                                     else (1, (-51.22, -12.00), (.1, .01)))
        lo, hi = np.array(mounted.bounding_box())[[axis, axis+3]]
        print(f"Mounted {label} span {'XY'[axis]}: [{lo:.2f}, {hi:.2f}] mm, Z: [0.00, {H:.2f}] mm")
        assert np.allclose([lo, hi], expected, atol=tolerance, rtol=0), (label, lo, hi)
        collision(f'{label} nameplate/chassis', mounted, base)
        collision(f'{label} nameplate/cover', mounted, seated_cover)
    collision('Side nameplate/front nameplate', mounted_side, mounted_front)
    return front, side, mounted_front, mounted_side


base,rigid,springs,bosses=chassis()
save(NAME,base)
valid(meshes[NAME],NAME)
print(f"{NAME}: {len(meshes[NAME].faces)} triangles")
assert np.allclose(meshes[NAME].bounds,[[-40,-50,0],[40,40,8.2]])
post_section=slice_shape(base,7.2)
assert len(post_section.geoms)==14
for p in points+center:
    expected=slice_shape(turned(p,[(H,1.8),(8.2,1.8)]),7.2)
    actual=min(post_section.geoms,key=lambda post: post.centroid.distance(Point(p)))
    assert actual.symmetric_difference(expected).area < 1e-6, p
print('Chassis: 14 full-round Ø3.60 mm post sections')
pins,hardware,tuck=audit(base,rigid,springs,bosses)
insert_test(base,pins)
layer_failure = None
try:
    layers(base,NAME)
except AssertionError as exc:
    # Collect slicer diagnostics without treating a failed layer audit as a pass.
    layer_failure = exc
    print(f'Layer audit failed: {exc}', flush=True)
tiles(base)
cover,scene,web_offsets=scenery(base,pins)
front,side,mounted_front,mounted_side=nameplates(base,cover)
for label, solid in [('nameplate_front_v3', front), ('nameplate_side_v3', side)]:
    try:
        layers(solid, label, step_limit=0.45)
    except AssertionError as exc:
        layer_failure = layer_failure or exc
        print(f'Layer audit failed: {exc}', flush=True)

sys.path.insert(0,str(HERE.parent/'test-pins'))
pack=runpy.run_path(str(HERE.parent/'test-pins/pack_a1mini_plates.py'))
settings=pack['profiles'](pack['STUDIO'])
settings.update(wall_loops="2",sparse_infill_density="15%",sparse_infill_pattern="gyroid",enable_support="0")
titles=['结构底座 · 深灰','白色 · 雪地盖板 + 立牌','白色 · 雪人','绿色 · 圣诞树 ×3','红色 · 礼盒 ×4','橙金 · 树顶星与蝴蝶结 ×5',
        '铭牌 · congrats 琳小轩 + GCR leader summit']
colors=['#42464A','#FAFAFA','#FAFAFA','#087047','#DF2034','#FFA01C','#FFA01C']
names=[NAME]+['xmas_'+k+'_v3' for k in ['cover_snow','snowman','stand','tree','gift','gold']]
names+=['nameplate_front_v3','nameplate_side_v3']
groups=[[0],[1,3],[2],[4],[5],[6],[7,8]]
items=[meshes[n] for n in names]


def layout(i):
    footprints=[]
    for j in groups[i]:
        x,y={1:(63,90),3:(136,90),7:(90,102),8:(90,78)}.get(j,(90,90))
        offset=np.array([x,y,0])-np.r_[items[j].bounds.mean(axis=0)[:2],0]
        lo,hi=items[j].bounds+offset
        assert min(lo[:2])>15 and max(hi[:2])<165 and lo[2]==0
        footprint=box(lo[0],lo[1],hi[0],hi[1])
        assert not any(footprint.intersects(other) for other in footprints)
        footprints.append(footprint)
        yield j,offset


export=pack['export']
export.__globals__.update(HERE=HERE,PLATES=[(t,None,None,10) for t in titles],
                          PINS=[(n,) for n in names],layout=layout)
complete='a1mini_christmas_complete_v3.3mf'
for file,ids in [(complete,range(7)),('a1mini_plate1_chassis_80x90_v3.3mf',[0]),
                 ('a1mini_plate2_xmas_snow_cover_v3.3mf',[1]),
                 ('a1mini_plate3_xmas_snowman_v3.3mf',[2]),
                 ('a1mini_plate7_nameplates_v3.3mf',[6])]:
    settings.update(filament_colour=[colors[ids[0]]])
    export(file,ids,items,settings)
    with ZipFile(HERE/file) as z:
        files={k:z.read(k) for k in z.namelist()}
    cfg='Metadata/model_settings.config'
    root=ET.fromstring(files[cfg])
    model='3D/3dmodel.model'
    for p,i in enumerate(ids):
        key=f'Metadata/plate_{p+1}.json'
        files[key]=files[key].replace(b'#70B5A5',colors[i].encode())
        for j,xy in layout(i):
            obj=root.find(f"object[@id='{j+2}']")
            if i in (2,3,4,5): pack['metadata'](obj,brim_type='outer_only',brim_width=4)
            old=xy+[216*p,0,0]
            new=xy+[216*(p%3),-216*(p//3),0]
            def fmt(v): return ' '.join(f'{a:.8f}' for a in v)
            files[model]=files[model].replace(fmt(old).encode(),fmt(new).encode())
            root.find(f"assemble/assemble_item[@object_id='{j+2}']").set('transform',pack['IDENTITY']+' '+fmt(new))
    files[cfg]=pack['xml'](root)
    with ZipFile(HERE/file,'w',ZIP_DEFLATED) as z:
        for k,v in files.items():z.writestr(k,v)

out=HERE/'slicedata'
out.mkdir(exist_ok=True)
with (HERE/'studio.log').open('w') as log:
    subprocess.run([pack['STUDIO']/'Contents/MacOS/BambuStudio','--datadir','/tmp/bs-xmas-v3',
                    '--slice','0','--export-slicedata',out,'--outputdir',out,HERE/complete],
                   stdout=log,stderr=subprocess.STDOUT,cwd=HERE,check=True)

report=json.loads((out/'result.json').read_text())
assert report['return_code']==0 and len(report['sliced_plates'])==7
rows=[]
for i,p in enumerate(report['sliced_plates']):
    assert p['id']==i+1
    assert {o['name'] for o in p['objects']}=={names[j] for j in groups[i]}
    assert ('Brim' in p['feature_type_times'])==(i in (2,3,4,5))
    g=(out/f'plate_{i+1}.gcode').read_text()
    assert '; CHANGE_LAYER' in g
    time=re.search('total estimated time: (.*)',g)[1]
    grams=float(re.search(r'total filament weight \[g\] : (.*)',g)[1])
    print(f"Plate {i+1}: {grams:.2f} g, {time}; warnings: {p['warning_message'] or 'none'}", flush=True)
    assert grams>0 and (i or grams<=24)
    rows.append((time,grams,sum(items[j].body_count for j in groups[i])))
print(rows,flush=True)
assert not any(p['warning_message'] for p in report['sliced_plates']), "slicer warnings"


def render(objects,yaw=None):
    # Orthographic triangle rasterization with a depth buffer for the open house.
    from matplotlib.colors import to_rgb
    from scipy.spatial.transform import Rotation
    rot=Rotation.from_euler('zx',[-24,-38] if yaw is None else [yaw,-52],degrees=True).as_matrix()
    pixels=np.full((1080,1300,3),[235.,241.,241.])
    depth=np.full(pixels.shape[:2],-np.inf)
    for solid,color in objects:
        tm=as_mesh(solid)
        center,scale=([0,-5,4],9) if yaw is None else ([0,-5,15],8.3)
        pts=(tm.vertices-center)@rot.T*scale+[650,515,0]
        for face,n in zip(tm.faces,tm.face_normals@rot.T):
            if n[2]<=1e-7:continue
            tri=pts[face]
            x0,y0=np.maximum(np.ceil(tri.min(0)[:2]).astype(int),0)
            x1,y1=np.minimum(np.floor(tri.max(0)[:2]).astype(int)+1,[1300,1080])
            if x1<=x0 or y1<=y0:continue
            a,b,c=tri
            u,v=b-a,c-a
            det=u[0]*v[1]-u[1]*v[0]
            if abs(det)<1e-10:continue
            y,x=np.ogrid[y0:y1,x0:x1]
            s=((x-a[0])*v[1]-(y-a[1])*v[0])/det
            t=((y-a[1])*u[0]-(x-a[0])*u[1])/det
            z=a[2]+s*u[2]+t*v[2]
            d=depth[y0:y1,x0:x1]
            mask=(s>=0)&(t>=0)&(s+t<=1)&(z>d)
            d[mask]=z[mask]
            pixels[y0:y1,x0:x1][mask]=np.array(to_rgb(color))*255*(.64+.39*max(0,n@[-.43,.68,.58]))
    return pixels[::-1].clip(0,255).astype('uint8')


def snow_comparison(plt,draw,ink):
    import shapely
    from matplotlib.colors import LinearSegmentedColormap
    web=trimesh.load_mesh(HERE.parent/'christmas-audit/stls/xmas_snow.stl')
    raw=[mesh(p.vertices,p.faces) for p in web.split(only_watertight=False,repair=False)]
    walls=trimesh.load_mesh(HERE/'raw_stls/xmas_web_walls.stl')
    web_walls=mesh(walls.vertices,walls.faces).translate((0,0,3.5))
    snow='#f9fcff'
    gold='#ffae32'
    metal='#508587'
    palette=dict(tree='#087047',gold=gold,gift='#df2034',snowman=snow)
    reference=[(p,snow) for p in raw]+[(web_walls,metal)]
    assembled=[(base,'#42464a'),(mounted_front,gold),(mounted_side,gold),
               (cover.translate((0,0,H)),snow)]+[(p,metal) for p in pins]
    for (kind,p),web_z in zip(scene,web_offsets,strict=True):
        reference.append((p.translate((0,0,web_z)),palette[kind]))
        assembled.append((p.translate((0,0,H)),palette[kind]))
    stand=meshes['xmas_stand_v3']
    assembled.append((mesh(stand.vertices,stand.faces).translate((0,0,9)),snow))

    def sample(shape,x,y):
        shapely.prepare(shape)
        return shapely.contains_xy(shape,x,y)

    section=slice_shape(cover,2.7)
    for w in WALLS:
        u=np.linspace(-18,18,361)
        start=w.datum+(H+2.7-FLOOR)*T+2/C+.35
        r=np.arange(start+.02,w.datum+7.81,.05)[:,None]*w.sign
        mask=sample(section,u,r) if w.gable else sample(section,r,u)
        print(f'Wall {w.name} at +0.1 mm: {mask[0].sum()}/{len(u)} along face, '
              f'{100*mask.mean():.2f}% strip coverage')
        assert mask.all(), w.name
    xx,yy=np.meshgrid(np.arange(-39.9,40,.2),np.arange(-39.9,40,.2))
    ref=unary_union([slice_shape(o,7.1) for o in raw])
    for name,shape in [('web',ref),('v3',section)]:
        mask=sample(shape,xx,yy)
        print(f'{name} snow +0.1 mm / 80 x 80: {mask.sum()*.04:.2f} mm2 ({mask.mean():.2%})')
    height=np.full_like(xx,np.nan)
    for h in np.arange(.05,11.61,.1):
        height[sample(slice_shape(cover,2.6+h),xx,yy)]=h

    fig,axes=plt.subplots(2,2,figsize=(16,13))
    fig.subplots_adjust(left=.035,right=.97,bottom=.035,top=.95,wspace=.08,hspace=.16)
    for ax,title in zip(axes.flat,['01    Web reference','02    v3   /   Front right',
                                   '03    v3   /   Back left','04    Snow above deck   /   mm']):
        ax.set_title(title,loc='left',pad=10,color=ink,weight='bold',fontsize=16)
        ax.axis('off')
    a,b,c,d=axes.flat
    for ax,objects,yaw in [(a,reference,-32),(b,assembled,-32),(c,assembled,148)]:
        ax.imshow(render(objects,yaw))
    plan=d.inset_axes([0,.36,1,.63])
    cmap=LinearSegmentedColormap.from_list('snow',['#def3f3','#67b9be','#186d82','#143946'])
    im=plan.imshow(height,origin='lower',extent=(-40,40,-40,40),vmin=0,vmax=12,cmap=cmap)
    plan.set_facecolor('#f4f6f6')
    plan.axhline(0,color='#df8352',lw=1,ls='--')
    plan.axvline(0,color='#df8352',lw=1,ls='--')
    fig.colorbar(im,cax=d.inset_axes([.8,.37,.018,.56]),ticks=[0,3,6,9,12])
    for i,(title,rot,limit) in enumerate([('XZ   /   9 + 3',(-90,0,0),40),
                                         ('YZ   /   1 + 6',None,40)]):
        ax=d.inset_axes([.03+.51*i,.055,.44,.18])
        def cut(o):
            return slice_shape(o.rotate(rot) if rot else o.transform(
                [[0,1,0,0],[0,0,1,0],[1,0,0,0]]),0)
        draw(ax,cut(cover.translate((0,0,H))),'#399ba6')
        for pin in pins:draw(ax,cut(pin),ink)
        ax.axhline(9,color='#df8352',lw=1,ls='--')
        ax.set(xlim=(-limit,limit),ylim=(6,19),yticks=[9,15])
        ax.set_title(title+'    /    0.35 mm',fontsize=11,color=ink)
        ax.spines[['top','right']].set_visible(False)
    fig.savefig(HERE/'preview_snow_comparison_v3.png',dpi=190)
    plt.close(fig)


def preview():
    import matplotlib
    matplotlib.use('Agg')
    check=subprocess.check_output
    def fonts(cmd,*args,**kw):
        if cmd[0]=='fc-list':return b''
        if cmd[0]=='system_profiler':return b"<plist version='1.0'><array><dict><key>_items</key><array/></dict></array></plist>"
        return check(cmd,*args,**kw)
    with patch.object(subprocess,'check_output',fonts):
        import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,2,figsize=(15,12))
    fig.subplots_adjust(left=.04,right=.97,bottom=.035,top=.92,hspace=.21,wspace=.11)
    A,B,D,E=axes.flat
    ink='#183837'
    fig.text(.04,.965,'CHRISTMAS   /   03      +      80 × 90 mm',color=ink,fontsize=21,weight='bold')
    for ax,title in zip(axes.flat,['01    Integral chassis   /   XY','02    Offset section   /   YZ',
                                   '03    Chassis   /   isometric','04    A1 mini   /   0.20 mm PLA']):
        ax.set_title(title,loc='left',fontsize=15,color=ink,weight='bold',pad=10)
        ax.axis('off')
    def draw(ax,shape,c):
        from matplotlib.path import Path as PlotPath
        from matplotlib.patches import PathPatch
        for p in getattr(shape,'geoms',[shape]):
            if p.is_empty:continue
            p=orient(p)
            path=PlotPath.make_compound_path(*(PlotPath(np.array(r.coords),closed=True)
                                             for r in [p.exterior,*p.interiors]))
            ax.add_patch(PathPatch(path,fc=c,lw=0))
        ax.autoscale_view()
    A.set_aspect('equal')
    draw(A,slice_shape(base,.6),'#afc4c4')
    draw(A,slice_shape(base,6.39),ink)
    for s in springs:draw(A,slice_shape(s,6.39),'#009b81')
    draw(A,slice_shape(base,7),'#ef9421')
    for x in [-13.333,13.333]:A.plot([x,x],[-50,40],'--',color='#d05846',lw=.9)
    A.plot([-40,40],[0,0],'--',color='#d05846',lw=.9)
    for x,y,w in [(0,-15,'1'),(0,15,'6'),(11,0,'3'),(-11,0,'9')]:
        A.text(x,y,w,ha='center',va='center',bbox=dict(facecolor='white',edgecolor='none',pad=1))
    B.set_aspect('equal')
    def section(s,x):
        return slice_shape(s.transform([[0,1,0,0],[0,0,1,0],[1,0,0,0]]),x)
    for solid,c in [(base,ink),(cover.translate((0,0,H)),'#9ecade'),(pins[0],'#a03734'),(next(WALLS[0].clutches())[0],'#eea632')]:
        draw(B,section(solid,-9.5).intersection(box(-40,-1,-28,18)),c)
        draw(B,section(solid,0).intersection(box(-28,-1,-3,18)),c)
    B.plot([-28,-28],[0,18],':',color='#718786')
    B.set(xlim=(-41,-2),ylim=(-3,21))
    for text,xy,pos in [('Ø3.60 × 1.80',(-34.5,7.7),(-39,15)),('Post socket',(-36.5,7),(-40,11)),
                        ('Wall 1',(-24,15),(-27,19)),('Clutch',(-16,10),(-15,17))]:
        B.annotate(text,xy,pos,arrowprops=dict(arrowstyle='-',color=ink),color=ink,fontsize=11)
    B.text(-39,-2,'X = -9.5 mm',color=ink)
    B.text(-26,-2,'X = 0 mm',color=ink)
    B.annotate('Center post',(-7.5,8),(-10,13),arrowprops=dict(arrowstyle='-',color=ink),color=ink)
    B.text(-40,-5,'Rib 2.00 / Center arm 1.80 / clutch Z min 2.24 mm',color=ink)
    B.annotate('',(-16,2.242),(-16,1.8),arrowprops=dict(arrowstyle='<->',color='#b04235'))
    B.set_ylim(-6,21)
    D.imshow(render([(base,'#388b84'),(mounted_front,colors[5]),(mounted_side,colors[5])]))
    E.set(xlim=(0,1),ylim=(0,1))
    def line(y,values,bold=False):
        for x,t in zip([.06,.42,.63,.79,.93],values):
            E.text(x,y,t,ha='left' if x==.06 else 'center',fontsize=11,color=ink,weight='bold' if bold else 'normal')
    line(.87,['Plate','Time','PLA (g)','Solids','Warnings'],True)
    for i,(time,g,n) in enumerate(rows):
        y=.76-.091*i
        E.axhline(y+.075,color='#dde6e5',lw=1)
        E.scatter(.023,y+.011,s=130,color=colors[i],edgecolor='#b4c0bf')
        line(y,[['Chassis','Snow + stand','Snowman','Trees','Gifts','Star + bows','Nameplates'][i],time,f'{g:.2f}',n,0])
    seconds=sum(int(p['total_predication']) for p in report['sliced_plates'])
    line(.095,['Total',f'{seconds//60}m {seconds%60}s',f'{sum(r[1] for r in rows):.2f}',sum(r[2] for r in rows),0],True)
    fig.savefig(HERE/'preview_christmas_v3.png',dpi=170)
    plt.close(fig)
    snow_comparison(plt,draw,ink)


preview()
if layer_failure is not None:
    raise layer_failure

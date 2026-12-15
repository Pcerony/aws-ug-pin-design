"""Build, audit, slice, and compare the minimal and original v3 chassis."""

import json
import math
import runpy
import subprocess
import sys
from itertools import combinations
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import manifold3d as m
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import to_rgb
from matplotlib.patches import Patch, PathPatch
from matplotlib.path import Path as PlotPath
import numpy as np
from PIL import Image
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
import trimesh


ROOT = Path(__file__).resolve().parent
MINIMAL = "chassis_80x90_minimal_v3"
BASELINE = "chassis_80x90_v3"
MINIMAL_SLICE = ROOT / "slicedata_minimal"
PAPER = "#f7f9f8"
INK = "#1d3635"
RULE = "#d6e1df"
LEVELS = ((1.5, "#9bb0af"), (6.2, INK), (7.4, "#e88b00"))
TITLES = ("v3 \u00b7 Minimal Skeleton", "v3 \u00b7 Perspective + House Emblem")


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


def layers(solid, name):
    areas, prev, prev_z, corner_pockets = [], None, None, 0
    for i in range(41):
        z = (i+.5)*LAYER
        shape = slice_shape(solid,z)
        assert shape.area > 0
        areas.append(shape.area)
        if prev is not None:
            for p in getattr(shape,"geoms",(shape,)):
                assert p.intersection(prev).area > .01, (name,"floating",z,p.bounds)
            # A bead keeps at least 43.75% overlap with the preceding 0.4 mm bead.
            prev_cs = solid.slice(prev_z)
            prev_buf = cs_to_poly(prev_cs.offset(.225))
            unsupported = shape.difference(prev_buf)
            for p in getattr(unsupported,"geoms",(unsupported,)):
                if p.area < .001:
                    continue
                # Miters can grow faster along the bisector than along either
                # printable flank. Only sub-nozzle local tips get this allowance.
                assert p.length < .85 and p.difference(cs_to_poly(prev_cs.offset(.4))).area < 1e-5, (
                    name,"unsupported span",z,p.area,p.bounds)
                corner_pockets += 1
        prev, prev_z = shape, z
    bed = slice_shape(solid,1e-5).area
    print(f"{name}: 41 layers, 0 floating islands, no bridges required, "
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
    return pins, hardware, tuck


def build_minimal():
    rounded = box(-38, -48, 38, 38).buffer(2, quad_segs=16)
    outer_rim = rounded.buffer(1).difference(rounded.buffer(-2.2))
    pedestals = unary_union([Point(p).buffer(2.9) for p in points])
    paths = []
    for s in (-1, 1):
        paths.extend([
            [(s*24.5, 25), (s*34.5, 34.5), (s*38.9, 38.9)],
            [(s*24.5, -25), (s*34.5, -44.5), (s*38.9, -48.9)],
            [(s*9.5, 24.5), (s*9.5, 34.5), (s*9.5, 38.9)],
            [(s*9.5, -24.5), (s*9.5, -34.5), (s*9.5, -48.9)],
        ])
        paths.extend([(s*19.5, y), (s*28.5, y), (s*38.9, y)] for y in (-12, 12))
    paths.extend([[(0, 24.5), (0, 38.9)], [(0, -24.5), (0, -48.9)]])
    ribs = unary_union([LineString(path).buffer(1, cap_style=2) for path in paths])
    for p in points:
        assert Point(p).buffer(2.9).intersection(ribs).area > 3, p
    truss = chamfered_outline(rounded) ^ union([
        slab(outer_rim), slab(pedestals), slab(ribs, 0, RIB_H),
    ])

    rigid_parts, cuts, springs, bosses, slots = [], [], [], [], []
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
    spring_solid = union(springs)
    hub = unary_union([Point(p).buffer(2.8) for p in center])
    arms = slab(box(-17.5, -1.1, 17.5, 1.1), 0, ARM_H) + slab(
        box(-1.1, -22.5, 1.1, 22.5), 0, ARM_H)
    collision("Center arms vs springs", arms, spring_solid)
    for wall in WALLS:
        lower, _, _ = next(wall.clutches())
        clearance = lower.bounding_box()[2] - ARM_H
        print(f"Pin {wall.name} lower clutch above arms: {clearance:.3f} mm")
        assert clearance >= .40
    post_solid = union(turned(p, [(H, 1.8), (H + 1.8, 1.8)]) for p in points + center)
    rigid = ((union([truss, *rigid_parts]) - union(cuts)) + slab(hub) + arms
             - union(slots)) + post_solid
    return rigid + spring_solid, rigid, springs, bosses, post_solid


def build_and_audit_stl():
    solid, rigid, springs, bosses, posts = build_minimal()
    audit(solid, rigid, springs, bosses)
    cover = trimesh.load_mesh(ROOT / "stls/xmas_cover_snow_v3.stl")
    collision("Snow cover at Z=6.4", solid,
              mesh(cover.vertices, cover.faces).translate((0, 0, H)))
    layers(solid, MINIMAL)

    tm = as_mesh(solid.simplify(.0002))
    tm.vertices = tm.vertices.round(5).astype(np.float32)
    tm.merge_vertices()
    tm.update_faces(tm.nondegenerate_faces(height=1e-10))
    filename = ROOT / "stls" / f"{MINIMAL}.stl"
    tm.export(filename)
    tm = trimesh.load_mesh(filename)
    valid(tm, MINIMAL)
    exported = mesh(tm.vertices, tm.faces)
    assert np.allclose(tm.extents, (80, 90, 8.2), atol=1e-5)
    section = slice_shape(exported, 7.2)
    assert len(section.geoms) == 14
    assert section.symmetric_difference(slice_shape(posts, 7.2)).area < .001
    print("Z=7.2 mm: 14 unclipped round posts, diameter 3.60 mm, height 1.80 mm")
    print(f"STL volume: {tm.volume:.3f} mm^3; {len(tm.faces):,} triangles")
    return tm


def export_and_slice(tm):
    packer = ROOT.parent / "test-pins"
    with patch.object(sys, "path", [str(packer), *sys.path]):
        pack = runpy.run_path(str(packer / "pack_a1mini_plates.py"))
    settings = pack["profiles"](pack["STUDIO"])
    color = "#42464A"
    settings.update(wall_loops="2", sparse_infill_density="15%",
                    sparse_infill_pattern="gyroid", enable_support="0",
                    filament_colour=[color])
    filename = "a1mini_plate1_chassis_minimal_v3.3mf"
    offset = np.r_[90 - tm.bounds.mean(axis=0)[:2], 0]
    export = pack["export"]
    export.__globals__.update(HERE=ROOT, PLATES=[("Minimal Skeleton", None, None, 10)],
                              PINS=[(MINIMAL,)], layout=lambda _: [(0, offset)])
    export(filename, [0], [tm], settings)
    project = ROOT / filename
    with ZipFile(project) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    key = "Metadata/plate_1.json"
    preview = json.loads(members[key])
    preview["filament_colors"] = [color]
    members[key] = json.dumps(preview)
    with ZipFile(project, "w", ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)

    MINIMAL_SLICE.mkdir(exist_ok=True)
    with (MINIMAL_SLICE / "studio.log").open("w") as log:
        subprocess.run([pack["STUDIO"] / "Contents/MacOS/BambuStudio",
                        "--datadir", "/tmp/bs-xmas-min", "--slice", "0",
                        "--export-slicedata", MINIMAL_SLICE, "--outputdir",
                        MINIMAL_SLICE, project], cwd=MINIMAL_SLICE,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    result = json.loads((MINIMAL_SLICE / "result.json").read_text())
    assert result["return_code"] == 0, result
    plate, = result["sliced_plates"]
    assert not plate["warning_message"], plate["warning_message"]
    print(f"Slicer return_code=0, zero warnings; "
          f"bridge time {plate['feature_type_times'].get('Bridge', 0):.3f} s")
    return result



def load_inputs(name, result):
    tm = trimesh.load_mesh(ROOT / "stls" / f"{name}.stl")
    solid = mesh(tm.vertices, tm.faces)
    plate, = (p for p in result["sliced_plates"] if
              {obj["name"] for obj in p["objects"]} == {name})
    grams = sum(filament["total_used_g"] for filament in plate["filaments"])
    minutes, seconds = divmod(round(plate["total_predication"]), 60)
    hours, minutes = divmod(minutes, 60)
    duration = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"
    return tm, solid, (f"{grams:.2f}", duration, f'{plate["triangle_count"]:,}')


def blueprint(ax, solid):
    ax.set(xlim=(-46, 46), ylim=(-54, 46), aspect="equal")
    ax.set_xticks(np.arange(-40, 41, 10))
    ax.set_yticks(np.arange(-50, 41, 10))
    ax.tick_params(length=0, pad=4, labelsize=7, colors="#506865")
    ax.grid(color=RULE, linewidth=0.5)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_color(RULE)
    for height, color in LEVELS:
        contours = []
        for polygon in solid.slice(height).to_polygons():
            closed = np.vstack((polygon, polygon[0]))
            contours.append(PlotPath(closed, closed=True))
        if contours:
            ax.add_patch(PathPatch(PlotPath.make_compound_path(*contours),
                                   facecolor=color, edgecolor="none"))


def render(mesh, vertices, low, high):
    # A shared orthographic viewport and depth range preserve scale in both views.
    size = np.ceil((high[:2] - low[:2]) * 21).astype(int)
    width, height = size
    scale = min(size / (high[:2] - low[:2]))
    points = (vertices - (low + high) / 2) * scale
    points[:, :2] *= (1, -1)
    points[:, :2] += size / 2
    depth = np.full((height, width), -np.inf, dtype=np.float32)
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    pixels[:] = np.round(np.array(to_rgb(PAPER)) * 255)

    direction = np.array([-0.35, 0.50, 0.79])
    direction /= np.linalg.norm(direction)
    brightness = 0.54 + 0.51 * np.maximum(0, CAMERA.apply(mesh.face_normals) @ direction)
    colors = np.round(255 * np.clip(brightness[:, None] * to_rgb("#388b84"), 0, 1)).astype(np.uint8)

    # Sample each triangle at pixel centers and retain the nearest fragment.
    for triangle, color in zip(points[mesh.faces], colors):
        a, b, c = triangle
        u, v = b - a, c - a
        area = u[0] * v[1] - u[1] * v[0]
        if abs(area) < 1e-10:
            continue
        x0, y0 = np.maximum(0, np.floor(triangle[:, :2].min(axis=0)).astype(int))
        x1, y1 = np.minimum(size, np.ceil(triangle[:, :2].max(axis=0)).astype(int))
        x = np.arange(x0, x1)[None, :] + 0.5 - a[0]
        y = np.arange(y0, y1)[:, None] + 0.5 - a[1]
        s = (x * v[1] - y * v[0]) / area
        t = (u[0] * y - u[1] * x) / area
        z = a[2] + s * u[2] + t * v[2]
        region = depth[y0:y1, x0:x1]
        visible = (s >= -1e-9) & (t >= -1e-9) & (s + t <= 1 + 1e-9) & (z > region)
        region[visible] = z[visible]
        pixels[y0:y1, x0:x1][visible] = color
    return Image.fromarray(pixels).resize((width // 2, height // 2), Image.Resampling.LANCZOS)


CAMERA = Rotation.from_euler("zx", [-24, -38], degrees=True)


def main():
    minimal = export_and_slice(build_and_audit_stl())
    baseline = json.loads((ROOT / "slicedata/result.json").read_text())
    inputs = (
        load_inputs(MINIMAL, minimal),
        load_inputs(BASELINE, baseline),
    )
    for title, (_, _, (grams, duration, triangles)) in zip(TITLES, inputs):
        print(f"{title}: {grams} g, {duration}, {triangles} triangles")
    rotated = [CAMERA.apply(mesh.vertices) for mesh, _, _ in inputs]
    combined = np.concatenate(rotated)
    low, high = combined.min(axis=0) - (3, 3, 0), combined.max(axis=0) + (3, 3, 0)
    plt.rcParams.update({"font.family": "DejaVu Sans", "text.color": INK,
                         "axes.facecolor": PAPER})
    fig = plt.figure(figsize=(12, 9.25), dpi=200, facecolor=PAPER)
    for x, title, (mesh, solid, _), vertices in zip((0.275, 0.725), TITLES, inputs, rotated):
        fig.text(x, 0.965, title, ha="center", va="center", fontsize=15, weight="bold")
        ax = fig.add_axes((x - 0.21, 0.535, 0.42, 0.365))
        blueprint(ax, solid)
        ax = fig.add_axes((x - 0.21, 0.235, 0.42, 0.27))
        ax.imshow(render(mesh, vertices, low, high))
        ax.set_axis_off()

    fig.legend(handles=[Patch(facecolor=color, label=f"{height:.1f} mm")
                        for height, color in LEVELS],
               loc="center", bbox_to_anchor=(0.5, 0.923), ncol=3,
               frameon=False, fontsize=8)
    metrics = list(zip(("PLA (g)", "Print Time", "Triangles"), inputs[0][2], inputs[1][2]))
    metrics += [
        ("Outline", "80\u00d790 Clean rectangle", "80\u00d790 Clean rectangle"),
        ("Locating posts", "14 (12 outer + 2 center)", "14 (12 outer + 2 center)"),
        ("Rib / Center height", "2.0 mm / 1.8 mm", "2.0 mm / 1.8 mm"),
        ("Pattern", "Straight struts + '+' cross", "Perspective slogans + House emblem"),
    ]
    table = fig.add_axes((0.075, 0.033, 0.85, 0.187))
    table.set(xlim=(0, 1), ylim=(0, len(metrics)))
    table.set_axis_off()
    for row, (label, baseline, final) in enumerate(metrics):
        y = len(metrics) - row - 0.5
        table.axhline(y + 0.5, color=RULE, linewidth=0.65)
        table.text(0.012, y, label, va="center", fontsize=8, weight="bold")
        table.text(0.2353, y, baseline, ha="center", va="center", fontsize=8)
        table.text(0.7647, y, final, ha="center", va="center", fontsize=8)

    fig.savefig(ROOT / "compare_minimal_vs_v3.png")
    plt.close(fig)


if __name__ == "__main__":
    main()

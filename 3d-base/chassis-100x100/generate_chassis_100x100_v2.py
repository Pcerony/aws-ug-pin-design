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
from shapely.geometry import Polygon, MultiPoint, LineString, Point, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
import trimesh

HERE = Path(__file__).resolve().parent
H, FLOOR, LAYER = 6.6, 1.6, .2
TILT = math.asin(4.2 / 37.6)
C, T = math.cos(TILT), math.tan(TILT)
GABLE_FOLD_Y, CORNER_Y = 15.8, 18.5
GABLE_RETURN_X, GABLE_ROOT_X = 11.05, 13.0
CLUTCH_R, CLUTCH_D, CLEARANCE = 5.75, 10., .5
GABLE_HW = ((3.7, 6.9, 9.5), (3.7, 38.6, 41.1))
SIDE_HW = ((2.3, 8.2, 8.7), (2.3, 26.9, 27.5))
NAME = "chassis_100x100_v2"
MALE = [(-5, 0), (5, 0), (7.5, 5), (6.5, 6), (-6.5, 6), (-7.5, 5)]
FEMALE = [(-5.25, -.01), (5.25, -.01), (5.25, 0), (7.78, 5),
          (6.65, 6.25), (-6.65, 6.25), (-7.78, 5), (-5.25, 0)]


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
    return m.CrossSection([np.asarray(orient(shape).exterior.coords)[:-1]]
                          + [np.asarray(r.coords)[:-1] for r in orient(shape).interiors])


def slab(shape, z0=0, z1=H):
    return cross(shape).extrude(z1-z0).translate((0, 0, z0))


def chamfered_outline(shape):
    # The outline is nonconvex. Cap each polygon using constrained triangulation.
    from shapely import constrained_delaunay_triangles

    xy = np.asarray(orient(shape).exterior.coords)[:-1]
    edges = np.roll(xy, -1, axis=0)-xy
    normals = np.c_[-edges[:, 1], edges[:, 0]] / np.linalg.norm(edges, axis=1)[:, None]
    prev = np.roll(normals, 1, axis=0)
    inset = xy + .4*(normals+prev)/(1+np.sum(normals*prev, axis=1))[:, None]
    vertices = np.concatenate([np.c_[r, np.full(len(r), z)]
                               for r, z in ((inset, 0), (xy, .4), (xy, H))])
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


def digits(label, x, y, scale):
    segments = {"1":"bc", "0":"abcdef", "5":"afgcd", "8":"abcdefg", "9":"abfgcd"}
    lines = dict(a=((0,2),(1,2)), b=((1,2),(1,1)), c=((1,1),(1,0)),
                 d=((1,0),(0,0)), e=((0,0),(0,1)), f=((0,1),(0,2)), g=((0,1),(1,1)))
    return union(slab(unary_union([LineString([
        (x+(a+i*1.5)*scale,y+b*scale) for a,b in lines[k]]).buffer(.19)
        for k in segments[ch]]), 6.2, H+.02) for i,ch in enumerate(label))


def chassis():
    rounded = box(-48,-48,48,48).buffer(2,quad_segs=16)
    tabs = [Polygon([(u,50+v) for u,v in MALE]),
            Polygon([(50+v,u) for u,v in MALE])]
    sockets = [Polygon([(u,-50+v) for u,v in FEMALE]),
               Polygon([(-50+v,u) for u,v in FEMALE])]
    outline = rounded.union(unary_union(tabs)).difference(unary_union(sockets))
    # Remove collinear vertices introduced by the shared tab roots.
    outline = outline.simplify(1e-8, preserve_topology=True)
    structure = [outline.difference(rounded.buffer(-3.2)), *tabs]
    structure += [s.buffer(2.8,join_style=2) for s in sockets]
    structure += [LineString([(0,s*25),(0,s*52)]).buffer(1.2,cap_style=2)
                  for s in (-1,1)]
    structure += [LineString([(s*19.5,0),(s*52,0)]).buffer(1.2,cap_style=2)
                  for s in (-1,1)]
    for x in (-1,1):
        for y in (-1,1):
            structure += [LineString([(x*24,y*24),(x*49,y*49)]).buffer(1.2),
                          Point(x*43.5,y*43.5).buffer(5.2,quad_segs=32)]
    truss = chamfered_outline(outline) ^ slab(unary_union(structure))
    rigid_parts, cuts, springs, bosses = [], [], [], []
    for w in WALLS:
        span = w.half+1.7
        rigid_parts.append(w.rects([(z,-span,span,.5/C,5.6/C) for z in (0,H)]))
        cuts.append(w.slot(FLOOR,w.half+.15,-.30/C))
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
    rigid = union([truss,*rigid_parts])-union(cuts)
    for x in (-43.5,43.5):
        for y in (-43.5,43.5):
            hole = loft([[(x+r*math.cos(a),y+r*math.sin(a),z)
                          for a in np.arange(96)*math.tau/96]
                         for z,r in ((-.02,2.62),(.4,2.2),(6.,2.2),(H+.02,2.82))])
            rigid -= hole
    rigid -= digits("1",-.5,-37,1)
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


def slice_shape(solid,z):
    result = Polygon()
    for contour in solid.slice(z).to_polygons():
        result = result.symmetric_difference(Polygon(contour).buffer(0))
    return result


def layers(solid, name):
    areas, prev, corner_pockets = [], None, 0
    for i in range(33):
        z = (i+.5)*LAYER
        shape = slice_shape(solid,z)
        assert shape.area > 0
        areas.append(shape.area)
        if prev is not None:
            for p in getattr(shape,"geoms",(shape,)):
                assert p.intersection(prev).area > .01, (name,"floating",z,p.bounds)
            # A bead keeps at least 43.75% overlap with the preceding 0.4 mm bead.
            unsupported = shape.difference(prev.buffer(.225))
            for p in getattr(unsupported,"geoms",(unsupported,)):
                if p.area < .001:
                    continue
                # Miters can grow faster along the bisector than along either
                # printable flank. Only sub-nozzle local tips get this allowance.
                assert p.length < .85 and p.difference(prev.buffer(.4)).area < 1e-5, (
                    name,"unsupported span",z,p.area,p.bounds)
                corner_pockets += 1
        prev = shape
    bed = slice_shape(solid,1e-5).area
    print(f"{name}: 33 layers, 0 floating islands, no bridges required, "
          f"overhang check passed; bed contact {bed:.2f} mm^2, "
          f"minimum sampled layer {min(areas):.2f} mm^2; "
          f"{corner_pockets} sub-nozzle miter tips")


def audit(solid, rigid, springs, bosses):
    pins = [w.pin() for w in WALLS]
    z = FLOOR + 37.6
    side_x = max(abs(as_mesh(pin).vertices[:,0]).max() for pin in pins[2:])
    roof_x = min(slice_shape(pin,z).bounds[2] for pin in pins[:2])
    tuck = roof_x-side_x
    assert side_x <= 22.45 and abs(roof_x-23.014) < .001 and tuck >= .50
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
    for shift in ((100,0,0),(0,100,0)):
        collision(f"Puzzle tile {shift}",solid,solid.translate(shift))
    return pins,hardware,tuck




PLACEMENTS = [np.array([87.,87.,0.])]
OVERRIDES = dict(wall_loops="3",sparse_infill_density="15%",
                 sparse_infill_pattern="gyroid",brim_type="no_brim",enable_support="0")


def package(meshes):
    import sys
    references = HERE.parent / "test-pins"
    sys.path.insert(0,str(references))
    try:
        helper = runpy.run_path(str(references/"pack_a1mini_plates.py"))
    finally:
        sys.path.pop(0)
    settings = helper["profiles"](helper["STUDIO"])
    settings.update(OVERRIDES)
    export = helper["export"]
    export.__globals__.update(HERE=HERE, PINS=[(NAME,)],
                              PLATES=(("Chassis v2",None,None,10),),
                              layout=lambda _: enumerate(PLACEMENTS))
    filename = "a1mini_chassis_100x100_proto_v2.3mf"
    export(filename,(0,),meshes,settings)
    with ZipFile(HERE/filename) as z:
        assert z.testzip() is None
        model = ET.fromstring(z.read("3D/3dmodel.model"))
        config = ET.fromstring(z.read("Metadata/model_settings.config"))
        actual = json.loads(z.read("Metadata/project_settings.config"))
        for key in (*OVERRIDES,"printer_settings_id","print_settings_id",
                    "filament_settings_id","printable_area"):
            assert actual[key] == settings[key], key
        assert actual["printer_settings_id"] == "Bambu Lab A1 mini 0.4 nozzle"
        assert actual["print_settings_id"] == "0.20mm Standard @BBL A1M"
        assert actual["filament_settings_id"] == ["Bambu PLA Basic @BBL A1M"]
        assert actual["layer_height"] == "0.2"
        assert model.get("unit") == "millimeter"
        plates = config.findall("plate")
        assert len(plates) == 1
        assert [x.get("value") for x in plates[0].findall(
            "model_instance/metadata[@key='object_id']")] == ["2"]
        parts = model.findall("{*}build/{*}item")
        assert len(parts) == 1
        for n,tm,offset,item in zip((NAME,),meshes,PLACEMENTS,parts):
            sub = ET.fromstring(z.read(f"3D/Objects/{n}.model"))
            vs = [[float(v.get(k)) for k in "xyz"] for v in sub.findall(".//{*}vertex")]
            fs = [[int(f.get(k)) for k in ("v1","v2","v3")]
                  for f in sub.findall(".//{*}triangle")]
            valid(trimesh.Trimesh(vs,fs,process=False),f"3MF {n}")
            assert np.allclose(vs,tm.vertices) and np.array_equal(fs,tm.faces)
            transform = np.fromstring(item.get("transform"),sep=" ")
            assert np.allclose(transform,np.r_[np.eye(3).ravel(),offset])
            lo,hi = tm.bounds+offset
            assert min(lo[:2]) >= 15 and max(hi[:2]) <= 165
            assert lo[0]>=20 or lo[1]>=30
            assert np.allclose((lo[:2]+hi[:2])/2,90)
    print("3MF: native settings verified, one centered chassis, "
          "37 mm bed margins and front-left exclusion clear")


def weight(solid):
    section = [slice_shape(solid,(i+.5)*LAYER) for i in range(33)]
    # Three 0.4 mm shells and solid skin layers; 15% of the remaining core.
    core = [p.buffer(-1.2).area for p in section[3:-5]]
    volume = solid.volume()/1000
    return volume, 1.24*volume, 1.24*(volume-.85*sum(core)*LAYER/1000)


def preview(solids, pins, hardware, weights, tuck):
    import matplotlib
    matplotlib.use("Agg")
    # Only use Matplotlib's bundled fonts; macOS font discovery can stall in a sandbox.
    check_output = subprocess.check_output
    def bundled_fonts(command, *args, **kwargs):
        if command[0] == "fc-list":
            return b"--format" if "--help" in command else b""
        if command[0] == "system_profiler":
            return b"<plist version='1.0'><array><dict><key>_items</key><array/></dict></array></plist>"
        return check_output(command,*args,**kwargs)
    with patch.object(subprocess,"check_output",bundled_fonts):
        import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    from shapely import affinity

    fig, ax = plt.subplots(2,2,figsize=(15,12),layout="constrained")
    blue, orange, steel = "#327478","#bc5b33","#8292a4"

    def draw(a,shape,color=blue):
        for p in getattr(shape,"geoms",(shape,)):
            a.fill(*p.exterior.xy,color=color)
            for hole in p.interiors:
                a.fill(*hole.xy,color="white")
        a.set_aspect("equal")

    def call(a,label,xy,xytext):
        a.annotate(label, xy, xytext, fontsize=9, ha="center",
                   arrowprops=dict(arrowstyle="->",color="#263b43",lw=.8))

    plan = slice_shape(solids[0],5.9)
    a = ax[0,0]
    draw(a,plan)
    a.set(xlim=(-69,69),ylim=(-62,65),title="01   Chassis plan  |  100 mm tile pitch",
          xlabel="X  (mm)",ylabel="Y  (mm)")
    call(a,"6 mm male tab",(0,55),(-25,59))
    call(a,"6.25 mm socket",(0,-44),(25,-58))
    call(a,"Ø4.40 / ±43.5 mm",(43.5,43.5),(34,58))
    call(a,"2.4 mm rib",(-34,34),(-49,53))
    call(a,"Folded gable spring",(12,-16),(0,-33))
    call(a,"Inward side rib",(21,0),(35,12))
    call(a,"3.2 mm ring",(48,26),(54,34))

    a = ax[0,1]
    draw(a,plan,"#dae6e6")
    for wall,pin,color in zip(WALLS,pins,(steel,steel,orange,orange)):
        hull = MultiPoint(as_mesh(pin).vertices[:,:2]).convex_hull
        draw(a,hull,color)
        a.plot(*hull.exterior.xy,color="#263b43",lw=.65)
        label = hull.centroid
        a.text(label.x,label.y,wall.name,ha="center",va="center",fontweight="bold")
    z = FLOOR + 37.6
    roof = slice_shape(pins[1],z)
    a.plot(*roof.exterior.xy,color="#263b43",ls="--",lw=1)
    x = roof.bounds[2]
    y = roof.bounds[1]
    a.plot([x-tuck,x],[y,y],color="#263b43",marker="|",lw=1)
    a.axvline(x-tuck,ymin=.47,ymax=.74,color=orange,ls=":",lw=1)
    call(a,f"{tuck:.3f} mm inward tuck\nat side-wall top",(x-tuck/2,y),(29,41))
    a.set(xlim=(-57,57),ylim=(-57,57),title="02   Seated walls / direct XY projection",
          xlabel="X  (mm)",ylabel="Y  (mm)")

    slot = ax[1,0].get_subplotspec()
    ax[1,0].remove()
    a = fig.add_subplot(slot,projection="3d",computed_zorder=True)
    from matplotlib.colors import to_rgb
    triangles, colors = [], []
    for s,color,alpha in [(solids[0],blue,1.),*((p,orange,.36) for p in pins),
                          *((p,steel,1.) for p in hardware)]:
        tm = as_mesh(s)
        shade = np.clip(tm.face_normals @ np.array([.30,-.4,.6])+.60,.27,1)
        triangles.extend(tm.triangles)
        colors.extend(np.c_[shade[:,None]*to_rgb(color),np.full(len(shade),alpha)])
    a.add_collection3d(Poly3DCollection(triangles,facecolors=colors,linewidths=0,
                                       antialiased=False))
    a.set(xlim=(-56,56),ylim=(-56,56),zlim=(0,64),
          title="03   Seated assembly / four walls + eight clutches")
    a.set_box_aspect((112,112,64))
    a.view_init(31,-63)
    a.set_axis_off()

    a = ax[1,1]
    a.plot([0,180,180,0,0],[0,0,180,180,0],color="#263b43")
    draw(a,box(0,0,20,30),"#ebc9b4")
    for s,(x,y,_),color in zip(solids,PLACEMENTS,(blue,orange)):
        draw(a,affinity.translate(slice_shape(s,5.9),x,y),color)
    a.set(xlim=(-4,184),ylim=(-21,183),title="04   A1 mini / Plate 1  |  180 × 180 mm",
          xlabel="X  (mm)",ylabel="Y  (mm)")
    a.set_yticks(range(0,181,30))
    a.text(10,5,"Keep out",ha="center",fontsize=7)
    for i,(name,(volume,solid,estimate)) in enumerate(zip(("Chassis",),weights)):
        a.text(25,-7-i*8,f"{name}: {volume:.5f} cm³ / {estimate:.2f} g est. / "
               f"{solid:.2f} g solid",fontsize=8)
    fig.suptitle("AWS UG PIN HOUSE   /   PURE-FLAT CHASSIS V2",fontsize=19,fontweight="bold")
    fig.savefig(HERE/"preview_chassis_100x100_v2.png",dpi=220)
    plt.close(fig)


def main():
    frame,rigid,springs,bosses = chassis()
    solids = (frame,)
    meshes = [as_mesh(s) for s in solids]
    for name,tm,dims in zip((NAME,),meshes,((106,106,H),)):
        valid(tm,name)
        assert np.allclose(tm.extents,dims,atol=.05,rtol=0)
        assert abs(tm.bounds[0,2]) < 1e-8
        print(f"{name}: {tm.extents.round(4)} mm bounding box")
    pins,hardware,tuck = audit(frame,rigid,springs,bosses)
    for s,name in zip(solids,(NAME,)):
        layers(s,name)
    weights = [weight(s) for s in solids]
    for name,(volume,solid,estimate) in zip((NAME,),weights):
        print(f"{name}: {volume:.5f} cm^3, {solid:.3f} g solid, {estimate:.3f} g estimated")
    assert weights[0][2] <= 25
    for name,tm in zip((NAME,),meshes):
        path = HERE/f"{name}.stl"
        tm.export(path)
        saved = trimesh.load_mesh(path)
        valid(saved,path.name)
        assert np.allclose(saved.bounds,tm.bounds,atol=1e-5,rtol=0)
    package(meshes)
    with TemporaryDirectory(dir=HERE) as mpl_cache, patch.dict(
            os.environ, {"MPLCONFIGDIR":mpl_cache}):
        preview(solids,pins,hardware,weights,tuck)
    print("All prototype verification assertions passed.")


if __name__ == "__main__":
    main()

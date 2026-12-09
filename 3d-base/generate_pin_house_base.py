"""Generate, audit and render the AWS UG display, in millimeters.

Install numpy, scipy, shapely, trimesh, matplotlib and manifold3d.
If manifold3d lives in another environment, set MANIFOLD_PYTHON to its Python.
"""
import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np

HERE = Path(__file__).resolve().parent
BASE = (-48., 48., -55., 38.)
BASE_H, CORNER, CHAMFER = 7., 4., 1.5
GAUGE = (-32.5, 32.5, -14., 14.)
XS = (-29., 0., 29.)
TERRACE_Y, SLOT_W, SLOT_T, SLOT_DEPTH, LEAN = -43.5, 22.2, 1.85, 5., 10.
GAUGE_SMALL = (1.75, 1.85, 1.95)
GAUGE_BIG = (2.15, 2.25, 2.35)
CORE_X, CORE_Y, RIDGE = 23.2, 27.5, 69.
ROOF_M = 29.2 / 30.
EAVE = RIDGE - CORE_X * ROOF_M
COS, SIN = math.cos(math.atan(ROOF_M)), math.sin(math.atan(ROOF_M))
WALL, FIT, RECESS, RIM, NUB = 3.5, .25, 2.2, 2., .25
GABLE_OUT, GABLE_IN = 29.7, 25.5
GABLE = [(-24.1, 0), (24.1, 0), (30, 30.8), (0, 60), (-30, 30.8)]
SIDE = [(-20.8, 0), (20.8, 0), (25, 37.6), (-25, 37.6)]
GABLE_ARCH = (24., 7.45, 61.2)
SIDE_ARCH = (22., 8.6, 46.)
GABLE_NUB_Z, SIDE_NUB_Z = 29., 18.
ROLE_RELIEF_X, ROLE_RELIEF_DEPTH = 28.8, 1.5
ROLE_RELIEF_ARCH = (8., 19., 34.)
ROOF_S, ROOF_DEPTH = (12.9, 33.45), 10.55
BRIDGE_HALF_Y, BAY_OUT, END_RELIEF_OUT = 9.5, CORE_Y, 28.2
BRIDGE_PEAK, RIDGE_RELIEF_X = 48.5, 2.05
ROOF_DROP = 16.
HINGE_W, HINGE_D = 2., 1.5
ROOF_LENGTH, ROOF_WIDTH, ROOF_R = 70., 47.3, 3.
BIG_T, SMALL_T = 2., 1.5
CLUTCH_R, CLUTCH_D, CLEARANCE = 5.75, 10., .5
GABLE_HW = ((3.7, 6.9, 9.5), (3.7, 38.6, 41.1))
SIDE_HW = ((2.3, 8.2, 8.7), (2.3, 26.9, 27.5))
ROOF_HW_Y, ROOF_HW_S = (-21.85, 16.), (20., 27.)
ROLE_HW_Z = 16.3
ROLE_SIZES = ((23.3, 21.9), (23., 21.6), (23., 21.3))
CYL_SEGMENTS, CORNER_SEGMENTS = 64, 16
EPS, COLLISION_TOL = .02, 1e-5
LAYER_HEIGHT, NOZZLE = .2, .4


def worker(recipe):
    import manifold3d as m

    solids = []
    for op, args in recipe["ops"]:
        if op == "mesh":
            solid = m.Manifold(m.Mesh64(np.asarray(args[0], dtype=np.float64),
                                        np.asarray(args[1], dtype=np.uint64)))
        elif op == "add":
            solid = solids[args[0]] + solids[args[1]]
        elif op == "cut":
            solid = solids[args[0]] - solids[args[1]]
        else:
            raise ValueError(op)
        if solid.status() != m.Error.NoError:
            raise RuntimeError(f"CSG operation {len(solids)}: {solid.status()}")
        solids.append(solid)
    base = solids[recipe["models"][0]]
    result = {"models": [], "collisions": []}
    for idx in recipe["models"]:
        mesh = solids[idx].to_mesh64()
        result["models"].append([mesh.vert_properties[:, :3].tolist(),
                                 mesh.tri_verts.tolist()])
    for name, indices in recipe["checks"]:
        overlap = base ^ solids[indices[0]]
        result["collisions"].append([name, overlap.volume(), overlap.bounding_box()
                                     if not overlap.is_empty() else None])
    return result


class Design:
    def __init__(self):
        self.ops = []
        self.pins = []
        self.checks = []

    def op(self, name, *args):
        self.ops.append((name, args))
        return len(self.ops) - 1

    def mesh(self, vertices, faces):
        import trimesh

        mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
        if mesh.volume < 0:
            mesh.invert()
        if not mesh.is_volume:
            raise ValueError("Invalid primitive")
        return self.op("mesh", mesh.vertices.tolist(), mesh.faces.tolist())

    def loft(self, rings):
        """Loft matching convex rings in a consistent cyclic order."""
        n = len(rings[0])
        end = (len(rings) - 1) * n
        faces = [(0, i + 1, i) for i in range(1, n - 1)]
        faces += [(end, end + i, end + i + 1) for i in range(1, n - 1)]
        for j in range(0, end, n):
            for i in range(n):
                a, b = j + i, j + (i + 1) % n
                faces.extend(((a, b, b + n), (a, b + n, a + n)))
        return self.mesh(np.concatenate(rings), faces)

    def prism(self, poly, a, b, mapping):
        return self.loft([[mapping(u, v, w) for u, v in poly] for w in (a, b)])

    def box(self, x0, x1, y0, y1, z0, z1):
        return self.prism(rect(x0, x1, y0, y1), z0, z1, xyz)

    def plate(self, bounds):
        x0, x1, y0, y1 = bounds
        rings = []
        for inset, z in ((0, 0), (0, BASE_H - CHAMFER), (CHAMFER, BASE_H)):
            xy = rounded(x0 + inset, x1 - inset, y0 + inset, y1 - inset,
                         CORNER - inset)
            rings.append([(x, y, z) for x, y in xy])
        return self.loft(rings)

    def slot(self, x, y, width, depth, thickness, lean):
        mapping = terrace(x, y, lean)
        return self.prism(rect(-width / 2, width / 2, -thickness / 2,
                               thickness / 2), BASE_H - depth, BASE_H + EPS,
                          lambda u, v, w: mapping(u, w - BASE_H, v))

    def pin(self, name, poly, thickness, mapping, clutches, color, approach=None,
            preview=True):
        body = self.prism(poly, -thickness, 0, mapping)
        visible_hw = []
        for j, (u0, u1, v0, v1) in enumerate(clutches, 1):
            # A convex sweep covers all center positions, not just the endpoints.
            from shapely.geometry import MultiPoint

            points = [(u + x, v + y) for u in (u0, u1) for v in (v0, v1)
                      for x, y in circle((CLUTCH_R + CLEARANCE)
                                         / math.cos(math.pi / CYL_SEGMENTS))]
            envelope = list(MultiPoint(points).convex_hull.exterior.coords)[:-1]
            clearance = self.prism(envelope, 0, CLUTCH_D + CLEARANCE, mapping)
            self.checks.append((f"{name} clutch {j} (+{CLEARANCE:.2f} mm)",
                                [clearance]))
            if approach is not None:
                from scipy.spatial import ConvexHull

                vertices = np.asarray([mapping(u, v, w) for u,v in envelope
                                       for w in (0, CLUTCH_D+CLEARANCE)])
                sweep = np.concatenate((vertices, vertices+approach))
                hull = ConvexHull(sweep)
                faces = hull.simplices.copy()
                a, b, c = sweep[faces].transpose(1,0,2)
                flipped = np.einsum("ij,ij->i", np.cross(b-a,c-a),
                                    hull.equations[:, :3]) < 0
                faces[flipped] = faces[flipped][:, ::-1]
                self.checks.append((f"{name} clutch {j} insertion",
                                    [self.mesh(sweep, faces)]))
            visual = [(x + (u0 + u1) / 2, y + (v0 + v1) / 2)
                      for x, y in circle(CLUTCH_R)]
            visible_hw.append(self.prism(visual, 0, CLUTCH_D, mapping))
        self.checks.append((f"{name} body", [body]))
        if preview:
            self.pins.append((body, visible_hw, color))


def xyz(u, v, w):
    return u, v, w


def rect(a, b, c, d):
    return [(a, c), (b, c), (b, d), (a, d)]


def rounded(x0, x1, y0, y1, r):
    vertices = []
    for i, (x, y) in enumerate(((x1-r, y0+r), (x1-r, y1-r),
                                (x0+r, y1-r), (x0+r, y0+r))):
        for angle in np.linspace((i-1)*np.pi/2, i*np.pi/2, CORNER_SEGMENTS+1):
            vertices.append((x+r*np.cos(angle), y+r*np.sin(angle)))
    return vertices


def circle(r):
    return [(r*np.cos(a), r*np.sin(a))
            for a in np.linspace(0, 2*np.pi, CYL_SEGMENTS, endpoint=False)]


def terrace(x, y, lean=LEAN):
    a = math.radians(lean)
    return lambda u, v, w: (x+u, y+v*math.tan(a)+w/math.cos(a), BASE_H+v)


def arch(width, low, apex):
    r = width / 2
    return [(-r, low), (r, low), (r, apex-r), (0, apex), (-r, apex-r)]


def outline(poly, offset, top=100.):
    from shapely.geometry import Polygon, box

    shape = Polygon(poly).buffer(offset, join_style=2).intersection(
        box(-100, 0, 100, top))
    return list(shape.exterior.coords)[:-1]


def build(d):
    add = lambda a, b: d.op("add", a, b)
    cut = lambda a, b: d.op("cut", a, b)
    base = d.plate(BASE)
    for x in XS:
        base = cut(base, d.slot(x, TERRACE_Y, SLOT_W, SLOT_DEPTH, SLOT_T, LEAN))
    xz = lambda u, v, w: (u, w, v)
    solid = d.prism([(-CORE_X, BASE_H-EPS), (CORE_X, BASE_H-EPS),
                     (CORE_X, EAVE), (0, RIDGE), (-CORE_X, EAVE)],
                    -CORE_Y, CORE_Y, xz)
    inner_x = CORE_X - WALL
    inner_peak = RIDGE - WALL / COS
    def hollow(peak, y0, y1):
        section = [(-inner_x, BASE_H), (inner_x, BASE_H),
                   (inner_x, peak-inner_x), (0, peak), (-inner_x, peak-inner_x)]
        return d.prism(section, y0, y1, xz)

    solid = cut(solid, hollow(BRIDGE_PEAK, -BRIDGE_HALF_Y, BRIDGE_HALF_Y))
    for sign in (-1, 1):
        y0, y1 = sorted((sign*BRIDGE_HALF_Y, sign*(CORE_Y-WALL)))
        solid = cut(solid, hollow(inner_peak, y0, y1))
    for sign in (-1, 1):
        gable = lambda u, v, w: (u, sign*(GABLE_OUT-RECESS-w), BASE_H+v)
        frame = outline(GABLE, FIT+RIM, RIDGE-BASE_H)
        solid = add(solid, d.prism(frame, -RECESS, GABLE_OUT-RECESS-GABLE_IN,
                                    gable))
        # The ridge corbel grows outward from the center A-frame at 45 degrees.
        # Trim away isolated low ridge material before that ramp reaches it.
        top = RIDGE-ROOF_M*WALL/2-EPS
        root = BRIDGE_HALF_Y-EPS
        ramp = [(root,BRIDGE_PEAK), (root,top), (root+top-BRIDGE_PEAK,top)]
        along_y = lambda u,v,w: (w,sign*u,v)
        relief = [(BRIDGE_HALF_Y, BRIDGE_PEAK-1), (BAY_OUT, BRIDGE_PEAK-1),
                  (BAY_OUT, BRIDGE_PEAK+BAY_OUT-BRIDGE_HALF_Y),
                  (BRIDGE_HALF_Y, BRIDGE_PEAK)]
        solid = cut(solid, d.prism(relief, -RIDGE_RELIEF_X, RIDGE_RELIEF_X, along_y))
        solid = add(solid, d.prism(ramp, -WALL/2, WALL/2, along_y))
    # Clip the gable rims to the underside of the installed roof.
    for side in (-1, 1):
        trim = [(0, RIDGE), (40, RIDGE-40*ROOF_M), (40, RIDGE+5), (0, RIDGE+5)]
        solid = cut(solid, d.prism(trim, -GABLE_OUT-EPS, GABLE_OUT+EPS,
                                   lambda u, v, w: (side*u,w,v)))
        # Two shallow reliefs for the outer terrace clutches near the front rim.
        solid = cut(solid, d.prism(arch(*ROLE_RELIEF_ARCH), -GABLE_OUT-EPS,
                                   -GABLE_OUT+ROLE_RELIEF_DEPTH,
                                   lambda u, v, w: (u+side*ROLE_RELIEF_X,w,v)))
    for sign, g_name, s_name, color in ((-1, "1 front", "9 left", "#ff8500"),
                                       (1, "6 back", "3 right", "#2464d2")):
        g = lambda u, v, w: (u, sign*(GABLE_OUT-RECESS-w), BASE_H+v)
        s = lambda u, v, w: (sign*(CORE_X-RECESS-w), u, BASE_H+v)
        for poly, mapping, window, name, hw in (
                (GABLE, g, GABLE_ARCH, g_name, GABLE_HW),
                (SIDE, s, SIDE_ARCH, s_name, SIDE_HW)):
            pocket = outline(poly, FIT)
            solid = cut(solid, d.prism(pocket, -RECESS-EPS, 0, mapping))
            if poly is SIDE:
                # The recess top closes on a 45-degree ramp, not a flat shelf.
                z = max(p[1] for p in pocket)
                half = max(abs(p[0]) for p in pocket)
                rooflet = [(-RECESS-EPS,z-EPS), (0,z-EPS), (0,z),
                           (-RECESS-EPS,z+RECESS+EPS)]
                solid = cut(solid, d.prism(rooflet, -half, half,
                                           lambda u,v,w: mapping(w,v,u)))
            aperture = [(u, v-BASE_H) for u, v in arch(*window)]
            solid = cut(solid, d.prism(aperture, -EPS, CLUTCH_D+1.1, mapping))
            nub_z = GABLE_NUB_Z if poly is GABLE else SIDE_NUB_Z
            bottom, top, rise = (24.1, 30., 30.8) if poly is GABLE else (20.8,25.,37.6)
            slope = (top-bottom)/rise
            for edge in (-1, 1):
                # Ramp the nib up from the pocket wall without an unsupported ledge.
                profile = [(edge*(bottom+slope*z+extra), z)
                           for z, extra in ((nub_z-1, FIT+.5), (nub_z, FIT-NUB),
                                            (nub_z+1, FIT+.5))]
                solid = add(solid, d.prism(profile, -RECESS+.45, -.45, mapping))
            d.pin(name, poly, BIG_T, mapping,
                  [(-u, u, lo, hi) for u, lo, hi in hw], color)
        r = lambda u, v, w: (sign*(v*COS-w*SIN), u, RIDGE-v*SIN-w*COS)
        # Open the window vertically above its deepest profile, so both hinged
        # panels can come down together without catching on the ridge edges.
        from shapely.geometry import MultiPoint
        def window(s_limits, y_limits):
            profile = [r(0., v, w)[::2] for v in s_limits
                       for w in (-3., ROOF_DEPTH)]
            sweep = list(MultiPoint(profile + [(x,z+ROOF_DROP)
                         for x,z in profile]).convex_hull.exterior.coords)[:-1]
            return d.prism(sweep, *y_limits, xz)

        for bay in ((-BAY_OUT, -BRIDGE_HALF_Y), (BRIDGE_HALF_Y, BAY_OUT)):
            solid = cut(solid, window(ROOF_S, bay))
        # Extend only the clutch's outer cap into the gable backing. A full
        # width extension would unnecessarily nick the visible pocket rim.
        cap_r = (CLUTCH_R+CLEARANCE)/math.cos(math.pi/CYL_SEGMENTS)
        cap_dy = BAY_OUT-EPS-max(map(abs, ROOF_HW_Y))
        cap_s = math.sqrt(max(0., cap_r**2-cap_dy**2))+EPS
        for end in (-1, 1):
            y_limits = sorted((end*(BAY_OUT-EPS), end*END_RELIEF_OUT))
            solid = cut(solid, window((ROOF_HW_S[0]-cap_s, ROOF_HW_S[1]+cap_s),
                                      y_limits))
        for orientation in (1, -1):
            label = f"12 roof {'L' if sign < 0 else 'R'}"
            if orientation < 0:
                label += " reversed"
            d.pin(label, rounded(-ROOF_LENGTH/2, ROOF_LENGTH/2, 0., ROOF_WIDTH, ROOF_R),
                  BIG_T, r, [(orientation*y, orientation*y, *ROOF_HW_S)
                             for y in ROOF_HW_Y], "#fb8b15",
                  approach=(0, 0, ROOF_DROP), preview=orientation > 0)
    solid = cut(solid, d.box(-HINGE_W/2, HINGE_W/2, -CORE_Y-EPS, CORE_Y+EPS,
                             RIDGE-HINGE_D, RIDGE+EPS))
    base = add(base, solid)
    for x, (width, foot), name, color in zip(
            XS, ROLE_SIZES, ("Leader", "Speaker", "Volunteer"),
            ("#ff8500", "#2464d2", "#ff8500")):
        # v is measured along the metal, w inward normal to its rear surface.
        a = math.radians(LEAN)
        def role(u, v, w):
            height = v - SLOT_DEPTH / math.cos(a)
            rear = SMALL_T / 2 + w
            return (x+u, TERRACE_Y+height*math.sin(a)+rear*math.cos(a),
                    BASE_H+height*math.cos(a)-rear*math.sin(a))
        # Center the body through the slot and lift its rear lower edge off the floor.
        def position(u, v, w):
            xx, yy, zz = role(u,v,w)
            lift = SMALL_T/2*math.sin(a)
            return xx, yy+lift*math.tan(a), zz+lift
        poly = [(-foot/2, 0), (foot/2, 0), (foot/2, 8), (width/2, 18),
                (0, 30), (-width/2, 18), (-foot/2, 8)]
        d.pin(name, poly, SMALL_T, position,
              [(0., 0., ROLE_HW_Z, ROLE_HW_Z)], color,
              approach=(0, (SLOT_DEPTH+.3)*math.tan(a), SLOT_DEPTH+.3))
    gauge = d.plate(GAUGE)
    for x, small, big in zip((-20., 0., 20.), GAUGE_SMALL, GAUGE_BIG):
        # The small pockets overlap in X, so alternate their Y positions.
        gauge = cut(gauge, d.slot(x, -8. + (3. if x == 0 else 0.), SLOT_W,
                                  SLOT_DEPTH, small, LEAN))
        gauge = cut(gauge, d.slot(x, 5., 15., SLOT_DEPTH, big, 0.))
    return base, gauge


def verify(mesh, bounds, name):
    if not (mesh.is_watertight and mesh.is_winding_consistent and
            mesh.volume > 0 and mesh.body_count == 1):
        raise RuntimeError(f"{name}: invalid mesh (watertight={mesh.is_watertight}, "
                           f"winding={mesh.is_winding_consistent}, "
                           f"volume={mesh.volume}, bodies={mesh.body_count})")
    np.testing.assert_allclose(mesh.bounds, bounds, atol=1e-4, rtol=0)
    print(f"{name}: watertight, consistent winding, one body, "
          f"{mesh.volume:.1f} mm^3, extents {mesh.extents.round(4)} mm")


def check_layers(mesh, name):
    from shapely import line_merge, polygonize, union_all
    from shapely.geometry import LineString, Polygon
    from trimesh.intersections import mesh_multiplane

    heights = np.arange(LAYER_HEIGHT / 2, mesh.bounds[1, 2], LAYER_HEIGHT)
    segments, _, _ = mesh_multiplane(mesh, (0,0,0), (0,0,1), heights)
    previous = None
    worst, worst_z = 0., 0.
    for z, lines in zip(heights, segments):
        edges = [LineString(line) for line in np.round(lines, 6)
                 if np.linalg.norm(line[0] - line[1]) > 1e-6]
        merged = line_merge(union_all(edges))
        loops = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        polygons = list(polygonize(loops).geoms)
        rings = [Polygon(loop) for loop in loops if loop.is_ring]
        layer = union_all([p for p in polygons
                           if sum(r.contains(p.representative_point())
                                  for r in rings) % 2])
        if layer.is_empty:
            raise RuntimeError(f"{name}: could not close layer at Z={z:.2f}")
        if previous is not None:
            components = list(layer.geoms) if hasattr(layer, "geoms") else [layer]
            for part in components:
                if part.area > 1e-5 and part.intersection(previous).area < 1e-5:
                    raise RuntimeError(f"{name}: floating layer island at Z={z:.2f}, "
                                       f"XY={part.bounds}, area={part.area:.4f} mm^2")
            excess = layer.difference(previous.buffer(NOZZLE * .55))
            if excess.area > worst:
                worst, worst_z = excess.area, z
        previous = layer
    print(f"{name}: {len(heights)} layers, no floating islands; "
          f"largest area >0.22 mm beyond prior layer: {worst:.3f} mm^2 "
          f"at Z={worst_z:.2f}")


def export_3mf(mesh, target):
    core = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    model = ET.Element("model", xmlns=core, unit="millimeter")
    resources = ET.SubElement(model, "resources")
    obj = ET.SubElement(resources, "object", id="1", type="model")
    mesh_node = ET.SubElement(obj, "mesh")
    vertices = ET.SubElement(mesh_node, "vertices")
    for vertex in mesh.vertices:
        ET.SubElement(vertices, "vertex", dict(zip("xyz", map(str, vertex))))
    triangles = ET.SubElement(mesh_node, "triangles")
    for tri in mesh.faces:
        ET.SubElement(triangles, "triangle",
                      dict(zip(("v1", "v2", "v3"), map(str, tri))))
    ET.SubElement(ET.SubElement(model, "build"), "item", objectid="1")
    with ZipFile(target, "w", ZIP_DEFLATED) as zip_file:
        zip_file.writestr("3D/3dmodel.model", ET.tostring(model, encoding="utf-8"))
        zip_file.writestr("[Content_Types].xml",
                          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                          '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        zip_file.writestr("_rels/.rels",
                          '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                          '<Relationship Id="rel0" Target="/3D/3dmodel.model" '
                          'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')


def render(base, pins):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(13, 10), facecolor="#edf0f3")
    for i, title in enumerate(("01  Bare print", "02  Installed pin envelopes",
                               "03  Front elevation"), 1):
        ax = fig.add_subplot(2, 2, i)
        groups = [[(base, "#bac8d3", .50 if i == 2 else 1.)]]
        if i == 2:
            metals, clutches = [], []
            for body, hardware, color in pins:
                metals.append((body, color, .72))
                clutches.extend((clutch, "#748c9f", .68) for clutch in hardware)
            groups.extend((metals, clutches))
        ax.imshow(project(groups, elev=0 if i == 3 else 27,
                          azim=-90 if i == 3 else -57), interpolation="antialiased")
        ax.set_title(title)
        ax.set_axis_off()
        ax.set_facecolor(fig.get_facecolor())
    ax = fig.add_subplot(2, 2, 4)
    # The transverse section intersects representative roof clutches.
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union
    from matplotlib.path import Path as MplPath
    from matplotlib.patches import PathPatch
    from shapely.geometry.polygon import orient
    def section(mesh, color, alpha=1., y=ROOF_HW_Y[1]+.013, overlay=False):
        path = mesh.section(plane_origin=(0, y, 0),
                            plane_normal=(0,1,0))
        if path is None:
            return
        lines = [LineString(np.round(line[:, (0,2)], 6)) for line in path.discrete]
        for poly in polygonize(unary_union(lines)):
            p = poly.representative_point()
            if sum(polyline.is_ring and
                   Polygon(polyline).contains(p) for polyline in lines) % 2 == 0:
                continue
            poly = orient(poly, sign=1.)
            rings = [np.asarray(poly.exterior.coords)]
            rings += [np.asarray(ring.coords) for ring in poly.interiors]
            patch = MplPath.make_compound_path(*[MplPath(r, closed=True) for r in rings])
            ax.add_patch(PathPatch(patch, facecolor="none" if overlay else color,
                                   edgecolor=color if overlay else "#536779",
                                   linestyle="--" if overlay else "-",
                                   linewidth=.9 if overlay else .65, alpha=alpha))
    from shapely.geometry import Polygon
    section(base, "#b4c5d3")
    for body, hardware, color in pins:
        section(body, color)
        for clutch in hardware:
            section(clutch, "#6e879d", .8)
    section(base, "#1a6670", y=.013, overlay=True)
    ax.plot([], [], "--", color="#1a6670", label="Center A-frame (Y = 0 mm)")
    ax.legend(loc="upper right", frameon=False, fontsize=8)
    ax.set(xlim=(-52,52), ylim=(-3,75), xlabel="X (mm)", ylabel="Z (mm)",
           title=f"04  Transverse section at Y = {ROOF_HW_Y[1]:g} mm")
    ax.set_aspect("equal")
    ax.grid(alpha=.18)
    fig.tight_layout(pad=2.)
    fig.savefig(HERE/"preview_renders.png", dpi=240)
    plt.close(fig)


def project(groups, elev, azim):
    """Orthographic raster with a per-pixel depth buffer for each ghost layer."""
    from matplotlib.colors import to_rgb

    width, height, scale = 1200, 920, 7.5
    e, a = np.radians([elev, azim])
    look = np.array([np.cos(a)*np.cos(e), np.sin(a)*np.cos(e), np.sin(e)])
    right = np.array([-np.sin(a), np.cos(a), 0.])
    up = np.cross(look, right)
    camera = np.array([right, -up, look]).T
    light = .34*right + .55*up + .76*look
    depths, colors = [], []
    for group in groups:
        depth = np.full((height, width), -np.inf)
        rgba = np.zeros((height, width, 4))
        for mesh, color, alpha in group:
            v = (mesh.vertices - (0., -7., 34.)) @ camera
            v[:, :2] = v[:, :2] * scale + (width/2, height/2)
            shade = .52 + .48 * np.maximum(0., mesh.face_normals @ light)
            rgb = np.asarray(to_rgb(color))
            for tri, strength in zip(v[mesh.faces], shade):
                p, q, r = tri
                low = np.maximum(0, np.floor(tri[:, :2].min(axis=0)).astype(int))
                hi = np.minimum((width, height),
                                np.ceil(tri[:, :2].max(axis=0)).astype(int)+1)
                x0, y0 = low
                x1, y1 = hi
                u, w = q-p, r-p
                det = u[0]*w[1]-u[1]*w[0]
                if abs(det) < 1e-8 or x0 >= x1 or y0 >= y1:
                    continue
                y, x = np.ogrid[y0:y1, x0:x1]
                dx, dy = x+.5-p[0], y+.5-p[1]
                b = (dx*w[1]-dy*w[0])/det
                c = (u[0]*dy-u[1]*dx)/det
                z = p[2]+u[2]*b+w[2]*c
                pixels = depth[y0:y1, x0:x1]
                mask = (b >= -1e-8) & (c >= -1e-8) & (b+c <= 1+1e-8) & (z > pixels)
                pixels[mask] = z[mask]
                rgba[y0:y1, x0:x1][mask] = [*(rgb*strength), alpha]
        depths.append(depth)
        colors.append(rgba)
    rgba = np.stack(colors)
    order = np.argsort(depths, axis=0)
    image = np.broadcast_to(to_rgb("#edf0f3"), (height,width,3)).copy()
    for layer in order:
        yy, xx = np.ogrid[:height, :width]
        fg = rgba[layer, yy, xx]
        image = image * (1 - fg[..., 3:]) + fg[..., :3] * fg[..., 3:]
    return image


def main():
    import trimesh
    from trimesh.exchange.stl import export_stl

    design = Design()
    base_id, gauge_id = build(design)
    preview_ids = [i for body, hardware, _ in design.pins for i in [body, *hardware]]
    recipe = dict(ops=design.ops, models=[base_id, gauge_id, *preview_ids],
                  checks=design.checks)
    if importlib.util.find_spec("manifold3d"):
        result = worker(recipe)
    else:
        python = os.environ.get("MANIFOLD_PYTHON")
        if not python:
            raise SystemExit("Install manifold3d or set MANIFOLD_PYTHON.")
        child = subprocess.run([python, "-B", str(Path(__file__).resolve()),
                                "--worker"], input=json.dumps(recipe), text=True,
                               stdout=subprocess.PIPE, check=True)
        result = json.loads(child.stdout)
    models = [trimesh.Trimesh(v, f, process=False) for v, f in result["models"]]
    base, gauge = models[:2]
    base_bounds = ((BASE[0], BASE[2], 0), (BASE[1], BASE[3], RIDGE))
    gauge_bounds = ((GAUGE[0], GAUGE[2], 0), (GAUGE[1], GAUGE[3], BASE_H))
    verify(base, base_bounds, "House CSG")
    verify(gauge, gauge_bounds, "Gauge CSG")
    check_layers(base, "House")
    check_layers(gauge, "Gauge")
    failures = []
    for name, volume, overlap_bounds in result["collisions"]:
        print(f"{name}: {max(0., volume):.8f} mm^3 interference")
        if volume > COLLISION_TOL:
            failures.append(name)
            print(f"  overlap bounds: {overlap_bounds}")
    if failures:
        raise RuntimeError(f"Collision audit failed: {', '.join(failures)}")
    for mesh, stem, bounds in ((base, "aws_ug_pin_house_base", base_bounds),
                                (gauge, "tolerance_test_gauge", gauge_bounds)):
        path = HERE/f"{stem}.stl"
        path.write_bytes(export_stl(mesh))
        verify(trimesh.load_mesh(path), bounds, path.name)
    target = HERE/"aws_ug_pin_house_base.3mf"
    export_3mf(base, target)
    verify(trimesh.load_scene(target).to_mesh(), base_bounds, target.name)
    iterator = iter(models[2:])
    render(base, [(next(iterator), [next(iterator) for _ in hardware], color)
                  for _, hardware, color in design.pins])


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        json.dump(worker(json.load(sys.stdin)), sys.stdout)
    else:
        main()

"""Generate and verify the A1 mini Pratone cover prototype."""
from io import BytesIO
from itertools import combinations, product
import json
import math
import os
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import manifold3d as m

import numpy as np
from scipy.spatial import ConvexHull
from shapely import affinity
from shapely.geometry import MultiPoint, Point, Polygon, box
from shapely.ops import unary_union
import trimesh

from generate_chassis_100x100 import (
    C, H, HERE, LAYER, WALLS, as_mesh, chassis, collision, loft, mesh,
    slab, slice_shape, union, valid,
)

CENTERS = tuple(product((-43.5, 43.5), repeat=2))
THICKNESS = 1.4
WINDOW = unary_union([box(-24.35, -21.8, 24.35, 21.8),
                      box(-25.95, -24.55, 25.95, -20.5),
                      box(-25.95, 20.5, 25.95, 24.55)])
NAME = "grass_cover_100x100_v1"
DOWEL_OFFSETS = [(i * 11, 0, 0) for i in range(4)]
PLACEMENTS = [(77, 88, 0), *((141, y, 0) for y in (48, 74, 100, 126))]
GREEN = "#62B432"
OVERRIDES = dict(
    wall_loops="2", sparse_infill_density="10%", sparse_infill_pattern="gyroid",
    top_shell_layers="3", bottom_shell_layers="3", brim_type="no_brim",
    enable_support="0", filament_colour=[GREEN],
)


def round_loft(profile):
    angles = np.arange(96) * math.tau / 96
    circle = np.c_[np.cos(angles), np.sin(angles)]
    return loft([np.c_[radius * circle, np.full(96, z)] for z, radius in profile])


def plate():
    core = box(-48, -48, 48, 48)
    rings = []
    for z, r in ((0, 1.5), (.3, 1.8), (THICKNESS, 1.8)):
        xy = np.asarray(core.buffer(r, quad_segs=16).exterior.coords)[:-1]
        rings.append(np.c_[xy, np.full(len(xy), z)])
    return loft(rings)


def expanded(pin, clearance):
    # Intersect shifted support planes of the convex pin. The result contains
    # the true Euclidean offset, including around its edges and vertices.
    hull = ConvexHull(as_mesh(pin).vertices)
    planes = np.unique(hull.equations.round(12), axis=0)
    vertices = []
    for three in combinations(planes, 3):
        a, b = np.array(three)[:, :3], np.array(three)[:, 3]
        if abs(np.linalg.det(a)) < 1e-9:
            continue
        v = np.linalg.solve(a, clearance - b)
        if np.max(planes[:, :3] @ v + planes[:, 3]) <= clearance + 1e-9:
            vertices.append(v)
    vertices = np.unique(np.round(vertices, 10), axis=0)
    faces = ConvexHull(vertices).simplices.copy()
    center = vertices.mean(axis=0)
    a, b, c = vertices[faces].transpose(1, 0, 2)
    backwards = np.einsum("ij,ij->i", np.cross(b-a, c-a), a-center) < 0
    faces[backwards] = faces[backwards, ::-1]
    return mesh(vertices, faces)


def noise(n):
    v = math.sin(n * 127.1 + 311.7) * 43758.5453
    return v - math.floor(v)


def candidates():
    spacing = 11.
    dz = spacing * math.sqrt(3) / 2
    rows, cols = math.floor(99.6 / dz), math.floor(99.6 / spacing)
    for j, i in product(range(rows), range(-1, cols+1)):
        k = 251 + (j*(cols+2) + i+1)*11
        x = (i+.25+(j%2)*.5-cols/2)*spacing + (noise(k+1)-.5)*spacing*.22
        y = (j+.5-rows/2)*dz + (noise(k+2)-.5)*spacing*.22
        if abs(x) < 49.8 and abs(y) < 49.8:
            yield x, y, k


def blade_rings(x, y, k):
    f, yaw = noise(k+3), noise(k+4)*math.tau
    w, d, h = 5.5+2.7*f, 3.2+1.4*f, 9+10*f
    drift = h * math.tan(math.radians(4+11*noise(k+5)))
    c, s = math.cos(yaw), math.sin(yaw)
    profile = ((-.5, w, d, 0), (0, w, d, 0), (.55*h, .85*w, .86*d, .46*drift),
               (.90*h, 3.4+1.6*f, 2+.8*f, .87*drift), (h, 2.2+1.2*f, 1.6+.4*f, drift))
    rings = []
    for z, width, depth, lean in profile:
        a, b = width/2, depth/2
        hexagon = [(-.65*a,-b), (.65*a,-b), (a,0), (.65*a,b), (-.65*a,b), (-a,0)]
        rings.append([(x+u*c-(v+lean)*s, y+u*s+(v+lean)*c, THICKNESS+z)
                      for u, v in hexagon])
    return np.asarray(rings)


def components(shape):
    return getattr(shape, "geoms", (shape,)) if not shape.is_empty else ()


def slices(solid):
    top = solid.bounding_box()[-1]
    return [slice_shape(solid, min((i+.5)*LAYER, top-1e-5))
            for i in range(math.ceil(top/LAYER-1e-9))]


def overhangs(layers):
    floating = bridges = 0
    for prev, current in zip(layers, layers[1:]):
        floating += sum(p.intersection(prev).area <= 1e-6 for p in components(current))
        # Same 0.225 mm extrusion-overlap criterion as the chassis audit.
        bridges += sum(p.area > 1e-6 for p in components(current.difference(prev.buffer(.225))))
    return floating, bridges


def ring_thickness(ring):
    xy = np.asarray(Polygon(ring).minimum_rotated_rectangle.exterior.coords)[:-1]
    return min(np.linalg.norm(np.roll(xy, 1, axis=0)-xy, axis=1))


def select_blades(plate_solid):
    window = slab(WINDOW, 0, 22)
    safe = box(-48.8, -48.8, 48.8, 48.8)
    keepouts = [expanded(w.pin(), .6).translate((0, 0, -H)) for w in WALLS]
    keepouts += [s.translate((0, 0, -H)) for w in WALLS for e, s, _ in w.clutches()]
    blades, footprints = [], []
    for x, y, k in candidates():
        rings = blade_rings(x, y, k)
        xy = rings[:, :, :2]
        projection = MultiPoint(xy.reshape(-1, 2)).convex_hull
        root = Polygon(xy[0])
        if not safe.contains_properly(projection) or projection.intersects(WINDOW):
            continue
        if min(projection.distance(Point(p)) for p in CENTERS) < 3.8:
            continue
        if root.area < 6 or min(map(ring_thickness, xy)) < 1.6:
            continue
        solid = loft(rings)
        if any((solid ^ obstacle).volume() > 1e-8 for obstacle in keepouts):
            continue
        if (solid ^ plate_solid).volume() < 3:
            continue
        layers = slices(solid)[7:]
        if overhangs([root, *layers]) != (0, 0):
            continue
        blades.append(solid)
        footprints.append(root)
    assert blades
    print(f"{len(blades)} intact blades: envelope, hole keep-outs, root area, thickness "
          "and per-blade support verified")
    return blades, footprints


def audit_geometry(cover, dowel, frame, blades):
    tm = as_mesh(cover)
    valid(tm, "Grass cover")
    assert np.allclose(tm.extents[:2], 99.6, atol=.05, rtol=0)
    assert tm.bounds[0, 2] == 0 and tm.bounds[1, 2] <= 21
    print(f"Cover bounds: {tm.extents.round(4)} mm, Z min = 0")
    installed = cover.translate((0, 0, H))
    collision("Cover vs chassis", installed, frame)
    installed_blades = union(blades).translate((0, 0, H))
    for wall in WALLS:
        pin = wall.pin()
        clearance = WINDOW.boundary.distance(slice_shape(pin, H+THICKNESS))
        assert clearance >= .55, (wall.name, clearance)
        print(f"Window to pin {wall.name} at Z=8.00: {clearance:.3f} mm")
        collision(f"Cover vs pin {wall.name}", installed, pin)
        collision(f"Cover vs pin {wall.name} + 0.40 mm", installed, expanded(pin, .4))
        collision(f"Blades vs pin {wall.name} + 0.60 mm",
                  installed_blades, expanded(pin, .6))
        for j, (env, sweep, _) in enumerate(wall.clutches(), 1):
            collision(f"Cover vs pin {wall.name} clutch {j}", installed, env)
            collision(f"Cover vs pin {wall.name} clutch {j} sweep", installed, sweep)
    for shift in ((100, 0, 0), (0, 100, 0)):
        collision(f"Cover tile {shift}", cover, cover.translate(shift))
    for i, (x, y) in enumerate(CENTERS, 1):
        seated = dowel.translate((x, y, 2.8))
        collision(f"Dowel {i} vs chassis", seated, frame)
        collision(f"Dowel {i} vs cover", seated, installed)


def audit_seating(cover, rigid):
    bearing = slice_shape(cover, 1e-5)
    rigid_top = slice_shape(rigid, H-1e-5)
    for wall in WALLS:
        # A continuous strip over the rigid outer rail; stop just inside the
        # rail's outer limit rather than sampling its boundary.
        outer = wall.point(0, 5.6/C, H)
        n = abs(outer[1 if wall.gable else 0])
        near, far = sorted((wall.sign*(n-.8), wall.sign*(n-.05)))
        strip = box(-wall.half, near, wall.half, far) if wall.gable else (
            box(near, -wall.half, far, wall.half))
        contact = strip.intersection(rigid_top).intersection(bearing).area
        assert contact >= strip.area-1e-6, (wall.name, contact)
        print(f"Pin {wall.name} outer rail: {contact:.2f} mm^2 continuous bearing strip")


def estimate(solid, layers):
    # Approximate two 0.4 mm walls and three solid layers above/below a
    # changing section. Only the core common to these layers gets 10% infill.
    core = 0.
    for i in range(3, len(layers)-3):
        inner = layers[i].buffer(-.8)
        for p in layers[i-3:i+4]:
            inner = inner.intersection(p)
        core += inner.area * LAYER
    volume = solid.volume() / 1000
    return volume, (volume-.9*core/1000)*1.24


def package(cover, dowel):
    refs = HERE.parent / "test-pins"
    sys.path.insert(0, str(refs))
    try:
        helper = runpy.run_path(str(refs / "pack_a1mini_plates.py"))
    finally:
        sys.path.pop(0)
    settings = helper["profiles"](helper["STUDIO"])
    settings.update(OVERRIDES)
    names = [NAME, *(f"cover_dowel_{i+1}" for i in range(4))]
    filename = "a1mini_grass_cover_100x100_proto_v1.3mf"
    buffer = BytesIO()
    export = helper["export"]
    export.__globals__.update(
        HERE=HERE, PINS=[(name,) for name in names],
        PLATES=(("Pratone grass cover", None, None, 10),),
        layout=lambda _: enumerate(map(np.asarray, PLACEMENTS)),
        ZipFile=lambda _, *args: ZipFile(buffer, *args))
    meshes = [as_mesh(cover), *[as_mesh(dowel) for _ in range(4)]]
    export(filename, (0,), meshes, settings)
    with ZipFile(buffer) as source, ZipFile(HERE/filename, "w", helper["ZIP_DEFLATED"]) as dest:
        for name in source.namelist():
            data = source.read(name)
            if name == "Metadata/plate_1.json":
                summary = json.loads(data)
                summary["filament_colors"] = [GREEN]
                data = json.dumps(summary)
            elif name == "3D/3dmodel.model":
                # Preserve the packer's production namespace prefix.
                data = data.replace(b"A1 mini pin test-fit plates", b"A1 mini Pratone grass cover")
            dest.writestr(name, data)
    with ZipFile(HERE/filename) as z:
        assert z.testzip() is None
        model = ET.fromstring(z.read("3D/3dmodel.model"))
        config = ET.fromstring(z.read("Metadata/model_settings.config"))
        actual = json.loads(z.read("Metadata/project_settings.config"))
        assert actual == settings and actual["layer_height"] == "0.2"
        assert actual["printer_settings_id"] == "Bambu Lab A1 mini 0.4 nozzle"
        assert actual["print_settings_id"] == "0.20mm Standard @BBL A1M"
        assert actual["filament_settings_id"] == ["Bambu PLA Basic @BBL A1M"]
        assert actual["printable_area"] == ["0x0", "180x0", "180x180", "0x180"]
        assert model.get("unit") == "millimeter"
        objects = model.findall("{*}resources/{*}object")
        items = model.findall("{*}build/{*}item")
        plates = config.findall("plate")
        assert len(plates) == 1 and len(objects) == len(items) == 5
        assert plates[0].find("metadata[@key='plater_id']").get("value") == "1"
        ids = [str(i) for i in range(2, 7)]
        assert [n.get("value") for n in plates[0].findall(
            "model_instance/metadata[@key='object_id']")] == ids
        boxes = []
        rels = ET.fromstring(z.read("3D/_rels/3dmodel.model.rels"))
        targets = {n.get("Target") for n in rels}
        for name, obj, item, tm, offset, oid in zip(names, objects, items, meshes, PLACEMENTS, ids):
            assert obj.get("name") == name and obj.get("id") == item.get("objectid") == oid
            comp = obj.find(".//{*}component")
            path = comp.get(f"{{{helper['PROD']}}}path")
            assert path in targets and comp.get("transform") == helper["IDENTITY"] + " 0 0 0"
            sub = ET.fromstring(z.read(path.lstrip("/")))
            node = sub.find(f".//{{*}}object[@id='{comp.get('objectid')}']")
            vs = [[float(v.get(k)) for k in "xyz"] for v in node.findall(".//{*}vertex")]
            fs = [[int(f.get(k)) for k in ("v1","v2","v3")] for f in node.findall(".//{*}triangle")]
            valid(trimesh.Trimesh(vs, fs, process=False), f"3MF {name}")
            assert np.allclose(vs, tm.vertices) and np.array_equal(fs, tm.faces)
            assert np.allclose(np.fromstring(item.get("transform"), sep=" "),
                               np.r_[np.eye(3).ravel(), offset])
            lo, hi = tm.bounds + offset
            assert min(lo[:2]) >= 15 and max(hi[:2]) <= 165
            assert (lo[0] >= 20 or lo[1] >= 30) and lo[2] == 0
            boxes.append(box(*lo[:2], *hi[:2]))
        gap = min(boxes[0].distance(b) for b in boxes[1:])
        assert gap >= 10
        assert min(a.distance(b) for a, b in combinations(boxes[1:], 2)) >= 6
        summary = json.loads(z.read("Metadata/plate_1.json"))
        assert summary["filament_colors"] == [GREEN]
        assert np.allclose(summary["bbox_all"], unary_union(boxes).bounds, atol=1e-5)
    print(f"3MF: native presets, five parts on Plate 1, {gap:.2f} mm cover gap; "
          "bed margins and exclusion zone verified")


def preview(frame, cover, dowel, footprints, volume, mass):
    import matplotlib
    matplotlib.use("Agg")
    check_output = subprocess.check_output

    def bundled_fonts(command, *args, **kwargs):
        if command[0] == "fc-list":
            return b"--format" if "--help" in command else b""
        if command[0] == "system_profiler":
            return b"<plist version='1.0'><array><dict><key>_items</key><array/></dict></array></plist>"
        return check_output(command, *args, **kwargs)

    with patch.object(subprocess, "check_output", bundled_fonts):
        import matplotlib.pyplot as plt
    from matplotlib.colors import to_rgb
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    teal, orange, dark = "#327478", "#de8048", "#244735"
    fig, axes = plt.subplots(2, 2, figsize=(15, 13), layout="constrained")
    fig.suptitle("PRATONE GRASS COVER  /  100 MM PROTOTYPE V1", fontweight="bold", fontsize=19)

    def draw(ax, shape, color):
        for p in components(shape):
            ax.fill(*p.exterior.xy, facecolor=color, edgecolor=dark, linewidth=.45)
            for ring in p.interiors:
                ax.fill(*ring.xy, facecolor="white", edgecolor=dark, linewidth=.45)

    def call(ax, label, xy, xytext):
        ax.annotate(label, xy, xytext, ha="center", fontsize=9,
                    arrowprops=dict(arrowstyle="-", lw=.8, color=dark))

    plan = slice_shape(cover, .7)
    ax = axes[0, 0]
    draw(ax, plan, "#b6d98b")
    for root in footprints:
        draw(ax, root, GREEN)
    call(ax, "4 × Ø4.18", (43.5,43.5), (30,54))
    call(ax, "Stepped house window", (-25,23), (0,10))
    ax.annotate("", (-49.8,-54), (49.8,-54), arrowprops=dict(arrowstyle="<->", color=dark))
    ax.text(0, -53.5, "99.60 × 99.60 mm", ha="center", va="bottom", fontsize=9)
    ax.set(title=f"01  /  PLAN   ·   {len(footprints)} blades", xlim=(-60,60), ylim=(-59,59),
           xlabel="X (mm)", ylabel="Y (mm)", aspect="equal")

    def section(solid, x):
        return affinity.affine_transform(slice_shape(solid.rotate((0,-90,0)), x),
                                         (0,1,-1,0,0,0))

    ax = axes[0, 1]
    installed = cover.translate((0,0,H))
    pin = WALLS[0].pin()
    seated = dowel.translate((43.5,-43.5,2.8))
    # Jog the section between the corner socket and the centerline slot.
    front, center = box(-60,-1,-35,65), box(-35,-1,60,65)
    for solid, color in ((frame,teal), (installed,GREEN)):
        draw(ax, section(solid,43.5).intersection(front).union(
            section(solid,0).intersection(center)), color)
    draw(ax, section(seated,43.5), "#875d9c")
    draw(ax, section(pin,0), orange)
    env = section(next(WALLS[0].clutches())[0],0)
    for p in components(env):
        ax.plot(*p.exterior.xy, "--", lw=1.2, color="#7c536d")
    call(ax, "Dowel  Ø4.10 × 5.20", (-43.5,5), (-44,28))
    call(ax, "Gable 1", (-23,15), (-32,39))
    call(ax, "Lower clutch envelope", (-13,11), (5,24))
    call(ax, "1.40 mm cover", (34,7.3), (37,22))
    call(ax, "6.60 mm chassis", (48,3), (34,-6))
    ax.axvline(-35, color="#768380", lw=.7, ls=":")
    ax.set(title="02  /  OFFSET Y–Z SECTION   ·   X = 43.5 → 0 mm",
           xlim=(-56,57), ylim=(-9,65), xlabel="Y (mm)", ylabel="Z (mm)", aspect="equal")

    slot = axes[1,0].get_subplotspec()
    axes[1,0].remove()
    ax = fig.add_subplot(slot, projection="3d")
    triangles, colors = [], []
    elev, azim = 42, -45
    el, az = np.radians([elev, azim])
    eye = np.array([np.cos(el)*np.cos(az), np.cos(el)*np.sin(az), np.sin(el)])
    for solid, color in [(frame,teal), (installed,GREEN), *((w.pin(),orange) for w in WALLS)]:
        tm = as_mesh(solid)
        visible = tm.face_normals @ eye > 0
        triangles.extend(tm.triangles[visible])
        shade = .66 + .34*np.clip(tm.face_normals[visible] @ np.array([-.35,-.4,.84]), 0, 1)
        colors.extend(shade[:,None]*np.asarray(to_rgb(color)))
    ax.add_collection3d(Poly3DCollection(triangles, facecolors=colors, linewidths=0))
    ax.set(xlim=(-53,53), ylim=(-53,53), zlim=(0,64), title="03  /  SEATED ASSEMBLY")
    ax.set_box_aspect((106,106,64))
    ax.set_proj_type("ortho")
    ax.view_init(elev,azim)
    ax.set_axis_off()

    ax = axes[1, 1]
    draw(ax, box(0,0,180,180), "#f2f5f3")
    draw(ax, box(0,0,20,30), "#e7b7ad")
    ax.plot(*box(15,15,165,165).exterior.xy, "--", lw=.8, color=teal)
    draw(ax, affinity.translate(plan,*PLACEMENTS[0][:2]), "#b6d98b")
    for x,y,_ in PLACEMENTS[1:]:
        draw(ax, Point(x,y).buffer(2.05), GREEN)
    ax.set(title="04  /  A1 MINI   ·   PLATE 1", aspect="equal", xlim=(-4,184), ylim=(-4,184),
           xlabel=f"{volume:.5f} cm³  /  {mass:.2f} g estimated PLA",
           xticks=range(0,181,30), yticks=range(0,181,30))
    ax.set_axisbelow(True)
    ax.grid(alpha=.2)
    fig.savefig(HERE/"preview_grass_cover_100x100.png", dpi=220)
    plt.close(fig)


def main():
    frame, rigid, _, _ = chassis()
    hole = round_loft(((-.01,2.4),(0,2.39),(.3,2.09),(1.1,2.09),(1.4,2.39),(1.41,2.4)))
    base = plate() - slab(WINDOW, -.01, 1.41) - union(
        hole.translate((x,y,0)) for x,y in CENTERS)
    assert len(WINDOW.exterior.coords) == 13
    dowel = round_loft(((0,1.65),(.4,2.05),(4.8,2.05),(5.2,1.65)))
    blades, footprints = select_blades(base)
    cover = union([base, *blades])
    audit_geometry(cover, dowel, frame, blades)
    audit_seating(cover, rigid)
    cover_layers, dowel_layers = slices(cover), slices(dowel)
    for name, layers in ((NAME,cover_layers), ("Dowel",dowel_layers)):
        floating, bridges = overhangs(layers)
        assert floating == bridges == 0, (name, floating, bridges)
        print(f"{name}: {len(layers)} layers at 0.20 mm; 0 floating islands, "
              "0 bridges, overhang check passed")
    cv, cm = estimate(cover, cover_layers)
    dv, dm = estimate(dowel, dowel_layers)
    volume, mass = cv+4*dv, cm+4*dm
    print(f"Cover: {cv:.5f} cm^3; four dowels: {4*dv:.5f} cm^3; "
          f"total: {volume:.5f} cm^3, {mass:.3f} g estimated PLA")
    assert mass <= 22, mass
    dowels = union(dowel.translate(shift) for shift in DOWEL_OFFSETS)
    for name, solid, count in ((NAME,cover,1), ("cover_dowels_x4",dowels,4)):
        tm = as_mesh(solid)
        path = HERE/f"{name}.stl"
        tm.export(path)
        saved = trimesh.load_mesh(path)
        parts = saved.split(only_watertight=False)
        assert len(parts) == count and np.allclose(saved.bounds,tm.bounds,atol=1e-5,rtol=0)
        for i, part in enumerate(parts,1):
            valid(part, f"{path.name} volume {i}")
        if count == 4:
            assert all(np.allclose(p.extents, (4.1,4.1,5.2)) for p in parts)
            assert min(max(a.bounds[0,0]-b.bounds[1,0], b.bounds[0,0]-a.bounds[1,0])
                       for a,b in combinations(parts,2)) >= 6
    package(cover,dowel)
    with TemporaryDirectory(dir=HERE) as cache, patch.dict(os.environ, {"MPLCONFIGDIR":cache}):
        preview(frame, cover, dowel, footprints, volume, mass)
    print("All grass cover prototype verification assertions passed.")


if __name__ == "__main__":
    main()

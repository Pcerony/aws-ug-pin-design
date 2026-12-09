"""Generate and verify printable test pins. Requires manifold3d, numpy,
trimesh and Pillow; lxml and networkx enable trimesh's native 3MF loader.
All dimensions are in mm.
"""
import argparse
from importlib.util import find_spec
from itertools import combinations
from math import cos, radians, sin, sqrt
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import manifold3d as m
import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
PLATE = "all_test_pins_plate"
DEPTH = 0.4
# Positions are lower-left bounding-box corners, not polygon origins.
PINS = (
    ("pin_01_gable_1", "1", "gable", (60., 60., 2.), (108.6, 10.)),
    ("pin_06_gable_6", "6", "gable", (60., 60., 2.), (0., 77.)),
    ("pin_03_side_3", "3", "side", (50., 37.6, 2.), (67., 77.)),
    ("pin_09_side_9", "9", "side", (50., 37.6, 2.), (124., 77.)),
    ("pin_12_roof_1", "12-1", "roof", (47.3, 70., 2.), (0., 0.)),
    ("pin_12_roof_2", "12-2", "roof", (47.3, 70., 2.), (54.3, 0.)),
    ("pin_small_leader", "L", "role", (23.3, 30., 1.5), (67., 121.6)),
    ("pin_small_speaker", "S", "role", (23., 30., 1.5), (97.3, 121.6)),
    ("pin_small_volunteer", "V", "role", (23., 30., 1.5), (127.3, 121.6)),
)
GLYPHS = {
    "1": [[(.12, .77), (.36, 1), (.36, 0)], [(.08, 0), (.64, 0)]],
    "2": [[(0, .81), (.16, 1), (.52, 1), (.66, .84), (.66, .68),
           (0, 0), (.66, 0)]],
    "3": [[(0, 1), (.56, 1), (.66, .88), (.66, .64), (.48, .51),
           (.27, .51)], [(.48, .51), (.66, .38), (.66, .14), (.52, 0), (0, 0)]],
    "6": [[(.59, 1), (.22, 1), (0, .72), (0, .15), (.15, 0), (.51, 0),
           (.66, .15), (.66, .38), (.51, .52), (.15, .52), (0, .38)]],
    "9": [[(.07, 0), (.44, 0), (.66, .28), (.66, .85), (.51, 1), (.15, 1),
           (0, .85), (0, .62), (.15, .48), (.51, .48), (.66, .62)]],
    "-": [[(.12, .48), (.54, .48)]],
    "L": [[(.05, 1), (.05, 0), (.64, 0)]],
    "S": [[(.64, .89), (.51, 1), (.16, 1), (.02, .86), (.02, .66),
           (.15, .53), (.51, .47), (.64, .34), (.64, .14), (.5, 0),
           (.15, 0), (.02, .11)]],
    "V": [[(0, 1), (.33, 0), (.66, 1)]],
}


def outline(kind, w, h, label):
    if kind == "gable":
        return [(-24.1, 0), (24.1, 0), (30, 30.8), (0, 60), (-30, 30.8)]
    if kind == "side":
        return [(-20.8, 0), (20.8, 0), (25, 37.6), (-25, 37.6)]
    if kind == "roof":
        r = 3.
        centers = [(w / 2 - r, r), (w / 2 - r, h - r),
                   (-w / 2 + r, h - r), (-w / 2 + r, r)]
        return [(x + r * cos(a), y + r * sin(a))
                for i, (x, y) in enumerate(centers)
                for a in map(radians, np.linspace(i * 90 - 90, i * 90, 17))]

    # Flat plaque, inset under the eaves; the leader has a small flag on the right.
    a = 10.8
    p = [(-a, 0), (a, 0), (11.35, .6), (11.35, 9.3), (10.6, 10),
         (8.8, 10), (8.8, 13.0)]
    if label == "L":
        flag_x = w - 11.5
        p += [(flag_x, 14.4), (flag_x, 16.7), (8.8, 16.0)]
    return p + [(8.8, 20), (10.6, 19.9), (11.5, 21.5), (8.1, 24.4),
                (8.1, 28.8), (5.7, 28.8), (5.7, 26.5), (1.6, 30),
                (-.5, 30), (-11.5, 21.7), (-10.9, 20), (-8.8, 20.5),
                (-8.8, 10), (-10.6, 10), (-11.35, 9.3), (-11.35, .6)]


def engraving(label, height, y, diameter):
    disk = m.CrossSection.circle(diameter / 2, 16)
    paths = []
    for i, char in enumerate(label):
        shift = (i * .90 - ((len(label) - 1) * .90 + .66) / 2) * height
        for path in GLYPHS[char]:
            joints = [disk.translate((shift + x * height, y + (v - .5) * height))
                      for x, v in path]
            paths.extend(m.CrossSection.batch_hull([a, b])
                         for a, b in zip(joints, joints[1:]))
    return m.CrossSection.batch_boolean(paths, m.OpType.Add)


def create_pin(pin):
    _, label, kind, (w, h, t), _ = pin
    profile = m.CrossSection([np.array(outline(kind, w, h, label))])
    y, height, stroke = {
        "gable": (27., 19., 2.), "side": (20., 17., 1.8),
        "roof": (35., 11., 1.55), "role": (17., 7., 1.15),
    }[kind]
    groove = engraving(label, height, y, stroke)
    assert abs((profile ^ groove).area() - groove.area()) < 1e-6, label
    solid = profile.extrude(t) - groove.extrude(DEPTH + .5).translate((0, 0, t - DEPTH))
    assert solid.status() == m.Error.NoError and not solid.is_empty(), label
    mesh = solid.to_mesh64()
    return trimesh.Trimesh(mesh.vert_properties[:, :3], mesh.tri_verts, process=False)


def export_3mf(meshes):
    model = ET.Element("model", unit="millimeter",
                       xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02")
    resources = ET.SubElement(model, "resources")
    build = ET.SubElement(model, "build")
    for i, (pin, mesh) in enumerate(zip(PINS, meshes), 1):
        obj = ET.SubElement(resources, "object", id=str(i), name=pin[0], type="model")
        node = ET.SubElement(obj, "mesh")
        vertices = ET.SubElement(node, "vertices")
        for v in mesh.vertices:
            ET.SubElement(vertices, "vertex", dict(zip("xyz", (f"{x:.10g}" for x in v))))
        triangles = ET.SubElement(node, "triangles")
        for f in mesh.faces:
            ET.SubElement(triangles, "triangle", dict(zip(("v1", "v2", "v3"), map(str, f))))
        ET.SubElement(build, "item", objectid=str(i))
    with ZipFile(HERE / (PLATE + ".3mf"), "w", ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", ET.tostring(model, encoding="utf-8"))
        z.writestr("[Content_Types].xml",
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rel0" Target="/3D/3dmodel.model" '
                   'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
                   '</Relationships>')


def verify_pin(mesh, pin):
    name, _, _, dims, _ = pin
    assert mesh.is_watertight and mesh.is_winding_consistent and mesh.is_volume, name
    assert np.allclose(mesh.extents, dims, atol=.01, rtol=0), (name, mesh.extents)
    assert len(face_groups(mesh)) == 1, name
    planes = np.unique(np.round(mesh.vertices[:, 2], 5))
    assert np.array_equal(planes, [0., dims[2] - DEPTH, dims[2]]), (name, planes)


def face_groups(mesh):
    # Traverse trimesh's face adjacency without requiring scipy or networkx.
    neighbors = [[] for _ in mesh.faces]
    for a, b in mesh.face_adjacency:
        neighbors[a].append(b)
        neighbors[b].append(a)
    unseen = set(range(len(neighbors)))
    groups = []
    while unseen:
        queue = [unseen.pop()]
        for face in queue:
            for other in neighbors[face]:
                if other in unseen:
                    unseen.remove(other)
                    queue.append(other)
        groups.append(queue)
    return groups


def load_plate_3mf(path):
    missing = [name for name in ("networkx", "lxml") if find_spec(name) is None]
    if missing:
        # This generator writes core 3MF with one named mesh per build item.
        # Read its indexed triangles directly into trimesh if optional readers
        # are missing, without repairing or merging any of the 3MF geometry.
        with ZipFile(path) as z:
            assert z.testzip() is None
            model = ET.fromstring(z.read("3D/3dmodel.model"))
        assert model.get("unit") == "millimeter"
        objects = {obj.get("id"): obj for obj in model.findall("{*}resources/{*}object")}
        items = model.findall("{*}build/{*}item")
        assert len(objects) == len(items) == len(PINS)
        assert {item.get("objectid") for item in items} == set(objects)
        meshes = {}
        for item in items:
            assert "transform" not in item.attrib
            obj = objects[item.get("objectid")]
            verts = [[float(v.get(axis)) for axis in "xyz"]
                     for v in obj.findall("{*}mesh/{*}vertices/{*}vertex")]
            faces = [[int(f.get(axis)) for axis in ("v1", "v2", "v3")]
                     for f in obj.findall("{*}mesh/{*}triangles/{*}triangle")]
            meshes[obj.get("name")] = trimesh.Trimesh(verts, faces, process=False)
        print(f"3MF: verified indexed meshes in trimesh (native loader needs {', '.join(missing)})")
        return meshes
    scene = trimesh.load_scene(path)
    assert len(scene.geometry) == len(scene.graph.nodes_geometry) == len(PINS)
    placed = {}
    for node in scene.graph.nodes_geometry:
        matrix, name = scene.graph[node]
        placed[name] = scene.geometry[name].copy().apply_transform(matrix)
    return placed


def verify():
    single = [trimesh.load_mesh(HERE / (pin[0] + ".stl")) for pin in PINS]
    placed = load_plate_3mf(HERE / (PLATE + ".3mf"))
    assert set(placed) == {pin[0] for pin in PINS}
    combined = trimesh.load_mesh(HERE / (PLATE + ".stl"))
    assert combined.is_watertight and combined.is_winding_consistent
    parts = list(combined.submesh(face_groups(combined), repair=False))
    assert len(parts) == 9
    for pin, mesh in zip(PINS, single):
        name, _, _, dims, xy = pin
        verify_pin(mesh, pin)
        plate_mesh = placed[name]
        verify_pin(plate_mesh, pin)
        assert np.allclose(plate_mesh.bounds[0], (*xy, 0.), atol=.0001, rtol=0)
        matches = [part for part in parts if np.allclose(part.bounds, plate_mesh.bounds,
                                                        atol=.0001, rtol=0)]
        assert len(matches) == 1, name
        verify_pin(matches[0], pin)
        print(f"{name}: {dims[0]:.1f} x {dims[1]:.1f} x {dims[2]:.1f} mm; STL + 3MF OK")
    scene_mesh = trimesh.util.concatenate(list(placed.values()))
    assert scene_mesh.is_watertight and scene_mesh.is_winding_consistent
    assert np.allclose(scene_mesh.bounds, combined.bounds, atol=.0001, rtol=0)
    assert np.all(combined.extents[:2] <= 180.)
    nearest = {name: float("inf") for name in placed}
    for (a, ma), (b, mb) in combinations(placed.items(), 2):
        lo_a, hi_a = ma.bounds[:, :2]
        lo_b, hi_b = mb.bounds[:, :2]
        gap = np.linalg.norm(np.maximum(0, np.maximum(lo_b - hi_a, lo_a - hi_b)))
        assert gap >= 6., (a, b, gap)
        nearest[a], nearest[b] = min(nearest[a], gap), min(nearest[b], gap)
    assert all(6. <= gap <= 8. for gap in nearest.values()), nearest
    print(f"Plate: {combined.extents[0]:.1f} x {combined.extents[1]:.1f} mm; "
          f"9 solids, {min(nearest.values()):.1f} mm minimum bounding-box clearance")


def preview(meshes):
    k = 2
    size = (1680, 875)
    im = Image.new("RGB", tuple(v * k for v in size), "#f4f6f6")
    draw = ImageDraw.Draw(im)
    ink, muted, line = "#15282d", "#516568", "#d4dddd"
    palette = {"roof": (238, 171, 86), "gable": (91, 179, 159),
               "side": (154, 181, 220), "role": (229, 150, 138)}

    def px(pt):
        return tuple(round(v * k) for v in pt)

    def text(xy, string, size, fill=ink, bold=False, anchor="la"):
        mac = Path("/System/Library/Fonts/Supplemental")
        family = "Arial Bold.ttf" if bold else "Arial.ttf"
        source = str(mac / family) if (mac / family).exists() else ("DejaVuSans-Bold.ttf"
                                                                   if bold else "DejaVuSans.ttf")
        try:
            font = ImageFont.truetype(source, size * k)
        except OSError:
            font = ImageFont.load_default(size * k)
        draw.text(px(xy), string, font=font, fill=fill, anchor=anchor)

    def poly(vertices, fill, outline=None):
        draw.polygon([px(p) for p in vertices], fill=fill, outline=outline)

    def segment(a, b, fill=line):
        draw.line([px(a), px(b)], fill=fill, width=k)

    def top(v):
        return 71 + 4.12 * v[0], 805 - 4.12 * v[1]

    def iso(v):
        x, y, z = v
        return 1239 + 3.05 * (x - y) / sqrt(2), 753 - 3.05 * ((x + y) / sqrt(6) + z * sqrt(2 / 3))

    def grid(project, extent):
        poly([project(v) for v in [(0, 0, 0), (extent, 0, 0),
                                   (extent, extent, 0), (0, extent, 0)]], "#ffffff")
        for i in range(0, extent + 1, 10):
            segment(project((i, 0, 0)), project((i, extent, 0)))
            segment(project((0, i, 0)), project((extent, i, 0)))

    def render(project, view):
        faces = []
        for pin, mesh in zip(PINS, meshes):
            color = np.array(palette[pin[2]])
            for tri, normal in zip(mesh.triangles, mesh.face_normals):
                if normal @ view <= 1e-7:
                    continue
                z = tri[:, 2]
                if np.allclose(z, pin[3][2]):
                    shade = 1.
                elif np.allclose(z, pin[3][2] - DEPTH):
                    shade = .37
                else:
                    shade = .64 + .12 * abs(normal[1])
                faces.append((tri.mean(axis=0) @ view, tri, tuple((color * shade).astype(int))))
        for _, tri, color in sorted(faces, key=lambda item: item[0]):
            poly([project(v) for v in tri], color)

    text((48, 26), "Pin test-fit plate", 36, bold=True)
    text((48, 78), "TOP VIEW   /   W \u00d7 H \u00d7 T IN MM", 16, muted, bold=True)
    text((905, 78), "ISOMETRIC   /   TRUE THICKNESS", 16, muted, bold=True)
    segment((858, 82), (858, 805))
    grid(top, 160)
    # Extend the orthographic grid to the full 180 mm print-bed width.
    poly([top(v) for v in [(160, 0), (180, 0), (180, 160), (160, 160)]], "#ffffff")
    for i in range(0, 161, 10):
        segment(top((160, i)), top((180, i)))
    for i in (160, 170, 180):
        segment(top((i, 0)), top((i, 160)))
    for i in range(0, 181, 20):
        text((top((i, 0))[0], 819), str(i), 12, muted, anchor="mt")
    for i in range(0, 161, 20):
        text((61, top((0, i))[1]), str(i), 12, muted, anchor="rm")
    render(top, np.array([0., 0., 1.]))
    for _, _, kind, (w, h, t), (x, y) in PINS:
        small = kind == "role"
        text(top((x + w / 2, y - 2.6 if small else y + 5.7)),
             f"{w:.1f} \u00d7 {h:.1f} \u00d7 {t:.1f}", 11 if small else 15,
             bold=True, anchor="mm")
    grid(iso, 180)
    render(iso, np.array([-1., -1., 1.]) / sqrt(3))
    text((1239, 802), "174.0 \u00d7 151.6 mm footprint", 18, bold=True, anchor="mt")
    text((1239, 832), "Z = 0 bed contact  /  0.40 mm recess", 15, muted, anchor="mt")
    im.resize(size, Image.Resampling.LANCZOS).save(HERE / "preview_test_pins.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    if not parser.parse_args().verify_only:
        meshes = []
        for pin in PINS:
            mesh = create_pin(pin)
            verify_pin(mesh, pin)
            mesh.export(HERE / (pin[0] + ".stl"))
            offset = np.array((*pin[4], 0.)) - mesh.bounds[0]
            meshes.append(mesh.copy().apply_translation(offset))
        export_3mf(meshes)
        trimesh.util.concatenate(meshes).export(HERE / (PLATE + ".stl"))
        preview(meshes)
    verify()


if __name__ == "__main__":
    main()

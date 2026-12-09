"""Pack the existing pin STLs into A1 mini Bambu Studio projects.

Run with Python and the same dependencies as generate_test_pins.py.
The installed Bambu Studio supplies the machine, process and filament presets.
"""
import argparse
from itertools import combinations
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont

from generate_test_pins import HERE, PINS, verify_pin

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
PROD = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
MODEL_REL = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
STUDIO = Path("/Applications/BambuStudio.app")
MACHINE = "Bambu Lab A1 mini 0.4 nozzle"
PROCESS = "0.20mm Standard @BBL A1M"
FILAMENT = "Bambu PLA Basic @BBL A1M"
BED = 180
STRIDE = 216  # Bambu Studio logical plate gap is 20% of bed width.
IDENTITY = "1 0 0 0 1 0 0 0 1"
PLATES = (
    ("\u5899\u4f53\u4e0e\u89d2\u8272\u5c0f\u5fbd\u7ae0", "Walls and role badges",
     ((6, 7, 8), (2, 3), (0, 1)), 8),
    ("\u5c4b\u9876\u4e24\u7247", "Roof pair", ((4, 5),), 10),
)
OUTPUTS = (
    ("a1mini_test_pins_multiplate.3mf", (0, 1)),
    ("a1mini_plate1_walls_and_roles.3mf", (0,)),
    ("a1mini_plate2_roof.3mf", (1,)),
)


def layout(index):
    _, _, rows, gap = PLATES[index]
    heights = [max(PINS[j][3][1] for j in row) for row in rows]
    y = (BED - sum(heights) - gap * (len(rows) - 1)) / 2
    for row, h in zip(rows, heights):
        x = (BED - sum(PINS[j][3][0] for j in row) - gap * (len(row) - 1)) / 2
        for j in row:
            yield j, np.array([x, y, 0.])
            x += PINS[j][3][0] + gap
        y += h + gap


def profiles(studio):
    bbl = studio / "Contents/Resources/profiles/BBL"

    def preset(folder, name):
        raw = json.loads((bbl / folder / (name + ".json")).read_text())
        parents = ([raw["inherits"]] if raw.get("inherits") else []) + raw.get("include", [])
        merged = {}
        for parent in parents:
            merged.update(preset(folder, parent))
        metadata = {"name", "inherits", "include", "type", "from", "setting_id",
                    "instantiation", "description", "compatible_printers"}
        merged.update({k: v for k, v in raw.items() if k not in metadata})
        return merged

    settings = {**preset("machine", MACHINE), **preset("process", PROCESS),
                **preset("filament", FILAMENT)}
    settings.update(printer_settings_id=MACHINE, print_settings_id=PROCESS,
                    filament_settings_id=[FILAMENT], filament_colour=["#70B5A5"],
                    filament_ids=["GFA00"], curr_bed_type="Textured PEI Plate",
                    enable_prime_tower="0", brim_type="no_brim",
                    skirt_loops="0", print_sequence="by layer")
    assert settings["printable_area"] == ["0x0", "180x0", "180x180", "0x180"]
    return settings


def metadata(parent, **fields):
    for key, value in fields.items():
        ET.SubElement(parent, "metadata", key=key, value=str(value))


def xml(node):
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def mesh_xml(parent, mesh):
    node = ET.SubElement(parent, "mesh")
    vs, fs = ET.SubElement(node, "vertices"), ET.SubElement(node, "triangles")
    for v in mesh.vertices:
        ET.SubElement(vs, "vertex", dict(zip("xyz", (f"{x:.10g}" for x in v))))
    for f in mesh.faces:
        ET.SubElement(fs, "triangle", dict(zip(("v1", "v2", "v3"), map(str, f))))


def box(mesh):
    return np.r_[mesh.bounds[0, :2], mesh.bounds[1, :2]].round(5).tolist()


def export(filename, indices, meshes, settings):
    model = ET.Element("model", unit="millimeter", xmlns=CORE,
                       **{"xmlns:p": PROD, "requiredextensions": "p"})
    for name, value in (("Application", "BambuStudio-02.07.01.62"),
                        ("BambuStudio:3mfVersion", "1"),
                        ("Title", "A1 mini pin test-fit plates")):
        ET.SubElement(model, "metadata", name=name).text = value
    resources, build = ET.SubElement(model, "resources"), ET.SubElement(model, "build")
    config = ET.Element("config")
    rels = ET.Element("Relationships", xmlns=REL)
    root_rels = ET.Element("Relationships", xmlns=REL)
    ET.SubElement(root_rels, "Relationship", Id="rel0", Type=MODEL_REL,
                  Target="/3D/3dmodel.model")
    members, plates, assemble = {}, [], ET.Element("assemble")
    for p, index in enumerate(indices, 1):
        title, _, _, _ = PLATES[index]
        plate = ET.Element("plate")
        plates.append(plate)
        metadata(plate, plater_id=p, plater_name=title, locked="true")
        placed, objects = [], []
        for j, xy in layout(index):
            name = PINS[j][0]
            mesh = meshes[j]
            oid = str(j + 2)
            # Studio caches shared meshes by numeric ID even across submodels.
            mesh_id = str(j + 20)
            subpath = f"/3D/Objects/{name}.model"
            sub = ET.Element("model", unit="millimeter", xmlns=CORE)
            child = ET.SubElement(ET.SubElement(sub, "resources"), "object", id=mesh_id, type="model")
            mesh_xml(child, mesh)
            members[subpath[1:]] = xml(sub)
            ET.SubElement(rels, "Relationship", Id=f"rel{oid}", Type=MODEL_REL, Target=subpath)
            obj = ET.SubElement(resources, "object", id=oid, type="model", name=name)
            ET.SubElement(ET.SubElement(obj, "components"), "component", objectid=mesh_id,
                          transform=IDENTITY + " 0 0 0", **{"p:path": subpath})
            offset = xy + [(p - 1) * STRIDE, 0, 0]
            transform = IDENTITY + " " + " ".join(f"{v:.8f}" for v in offset)
            ET.SubElement(build, "item", objectid=oid, transform=transform, printable="1")
            obj_cfg = ET.SubElement(config, "object", id=oid)
            metadata(obj_cfg, name=name, extruder=1)
            part = ET.SubElement(obj_cfg, "part", id=mesh_id, subtype="normal_part")
            metadata(part, name=name)
            ET.SubElement(part, "mesh_stat", face_count=str(len(mesh.faces)),
                          edges_fixed="0", degenerate_facets="0", facets_removed="0",
                          facets_reversed="0", backwards_edges="0")
            metadata(ET.SubElement(plate, "model_instance"),
                     object_id=oid, instance_id=0, identify_id=oid)
            ET.SubElement(assemble, "assemble_item", object_id=oid, instance_id="0",
                          transform=transform, offset="0 0 0")
            local = mesh.copy().apply_translation(xy)
            placed.append(local)
            objects.append(dict(id=int(oid), name=name, bbox=box(local),
                                area=float(local.area_faces[np.isclose(local.face_normals[:, 2], -1)].sum()),
                                layer_height=.2))
        members[f"Metadata/plate_{p}.json"] = json.dumps(
            dict(version=2, bbox_all=box(trimesh.util.concatenate(placed)),
                 bbox_objects=objects, filament_ids=[0], filament_colors=["#70B5A5"],
                 first_extruder=0, is_seq_print=False, nozzle_diameter=.4, bed_type=4))
    config.extend(plates)
    config.append(assemble)
    types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
    for ext, content in (("rels", "application/vnd.openxmlformats-package.relationships+xml"),
                         ("model", "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"),
                         ("config", "application/octet-stream"), ("json", "application/json")):
        ET.SubElement(types, "Default", Extension=ext, ContentType=content)
    members.update({
        "[Content_Types].xml": xml(types),
        "_rels/.rels": xml(root_rels),
        "3D/_rels/3dmodel.model.rels": xml(rels),
        "3D/3dmodel.model": xml(model),
        "Metadata/model_settings.config": xml(config),
        "Metadata/project_settings.config": json.dumps(settings, indent=2),
    })
    with ZipFile(HERE / filename, "w", ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)


def verify(filename, indices):
    with ZipFile(HERE / filename) as z:
        assert z.testzip() is None
        model = ET.fromstring(z.read("3D/3dmodel.model"))
        assert model.attrib["unit"] == "millimeter"
        cfg = ET.fromstring(z.read("Metadata/model_settings.config"))
        settings = json.loads(z.read("Metadata/project_settings.config"))
        assert settings["printer_settings_id"] == MACHINE
        assert settings["printable_area"] == ["0x0", "180x0", "180x180", "0x180"]
        objects = {obj.get("id"): obj for obj in model.findall("{*}resources/{*}object")}
        items = {item.get("objectid"): item for item in model.findall("{*}build/{*}item")}
        plates = cfg.findall("plate")
        assert len(plates) == len(indices)
        assert len(items) == len(objects) == sum(len(list(layout(i))) for i in indices)
        mesh_ids = [node.get("objectid") for node in model.findall(".//{*}component")]
        assert len(mesh_ids) == len(set(mesh_ids)) == len(objects)
        for p, (index, plate) in enumerate(zip(indices, plates), 1):
            membership = [int(n.get("value")) - 2 for n in
                          plate.findall("model_instance/metadata[@key='object_id']")]
            expected = dict(layout(index))
            assert sorted(membership) == sorted(expected)
            boxes = []
            for j in membership:
                oid = str(j + 2)
                obj = objects[oid]
                assert obj.get("name") == PINS[j][0]
                comp = obj.find("{*}components/{*}component")
                assert comp.get("transform") == IDENTITY + " 0 0 0"
                sub = ET.fromstring(z.read(comp.get(f"{{{PROD}}}path").lstrip("/")))
                node = sub.find(f"{{*}}resources/{{*}}object[@id='{comp.get('objectid')}']/{{*}}mesh")
                vertices = [[float(v.get(k)) for k in "xyz"] for v in node.findall("{*}vertices/{*}vertex")]
                faces = [[int(f.get(k)) for k in ("v1", "v2", "v3")]
                         for f in node.findall("{*}triangles/{*}triangle")]
                mesh = trimesh.Trimesh(vertices, faces, process=False)
                verify_pin(mesh, PINS[j])
                transform = np.fromstring(items[oid].get("transform"), sep=" ")
                assert np.array_equal(transform[:9], np.eye(3).ravel())
                mesh.apply_translation(transform[9:] - [(p - 1) * STRIDE, 0, 0])
                assert np.allclose(mesh.bounds[0], expected[j], atol=.0001, rtol=0)
                lo, hi = mesh.bounds[:, :2]
                assert np.all(lo >= 15) and np.all(hi <= 165)
                assert lo[1] >= 12 and (lo[0] >= 20 or lo[1] >= 30)
                boxes.append((lo, hi))
            min_gap = min(np.linalg.norm(np.maximum(0, np.maximum(a[0] - b[1], b[0] - a[1])))
                          for a, b in combinations(boxes, 2))
            lo = np.min([b[0] for b in boxes], axis=0)
            hi = np.max([b[1] for b in boxes], axis=0)
            assert np.allclose((lo + hi) / 2, 90, atol=.001)
            assert min_gap >= PLATES[index][3] - .001
            summary = json.loads(z.read(f"Metadata/plate_{p}.json"))
            assert np.allclose(summary["bbox_all"], np.r_[lo, hi], atol=.001)
            print(f"{filename}: plate {p}, {len(boxes)} parts, "
                  f"{hi[0]-lo[0]:.1f} x {hi[1]-lo[1]:.1f} mm, {min_gap:.1f} mm gap")


def preview(meshes):
    image = Image.new("RGB", (1630, 980), "#f6f8f8")
    draw = ImageDraw.Draw(image)
    font_dir = Path("/System/Library/Fonts/Supplemental")
    tones = {"role": "#efb0a1", "gable": "#82c5b2", "side": "#a9bfe3", "roof": "#f3bc72"}

    def text(pos, value, size=18, bold=False, anchor="la"):
        name = "Arial Bold.ttf" if bold else "Arial.ttf"
        try:
            font = ImageFont.truetype(str(font_dir / name), size)
        except OSError:
            font = ImageFont.load_default(size)
        draw.text(pos, value, font=font, fill="#182c30", anchor=anchor)

    text((55, 28), "A1 mini / Pin test-fit plates", 37, True)
    text((56, 78), "180 \u00d7 180 mm beds   /   Dimensions and clearances in mm", 20)
    for i, (_, title, _, gap) in enumerate(PLATES):
        start = 56 + i * 812

        def point(x, y):
            return start + x * 3.9, 851 - y * 3.9

        def rect(x0, y0, x1, y1, **style):
            draw.rectangle((point(x0, y1), point(x1, y0)), **style)

        text((start, 116), f"Plate {i + 1}  /  {title}", 23, True)
        rect(0, 0, 180, 180, fill="#ffffff")
        rect(0, 0, 180, 12, fill="#f6deb2")
        rect(0, 0, 20, 30, fill="#edaaa2")
        for v in range(0, 181, 10):
            draw.line((point(v, 0), point(v, 180)), fill="#d9e2e3")
            draw.line((point(0, v), point(180, v)), fill="#d9e2e3")
        rect(15, 15, 165, 165, outline="#8d9ea0", width=2)
        draw.line((point(140, 6), point(153, 6)), fill="#9a6117", width=3)
        text(point(138, 6), "Prime line: Y < 12", 15, anchor="rm")
        text(point(22, 9), "Cutter zone: X < 20, Y < 30", 15, anchor="lm")
        bounds = []
        for j, xy in layout(i):
            _, label, kind, (w, h, t), _ = PINS[j]
            mesh = meshes[j].copy().apply_translation(xy)
            bounds.append(mesh.bounds)
            x, y, _ = xy
            for face, normal in zip(mesh.triangles, mesh.face_normals):
                if normal[2] > .9:
                    fill = tones[kind] if face[0, 2] > t - .2 else "#324a4d"
                    draw.polygon([point(*v[:2]) for v in face], fill=fill)
            rect(x, y, x+w, y+h, outline="#779290")
            text(point(x+w/2, y+4.7), f"{w:.1f}\u00d7{h:.1f}\u00d7{t:.1f}",
                 12 if kind == "role" else 17, True, "mm")
        lo = np.min([b[0] for b in bounds], axis=0)
        hi = np.max([b[1] for b in bounds], axis=0)
        rect(lo[0], lo[1], hi[0], hi[1], outline="#314c50", width=2)
        for v in range(0, 181, 30):
            text((point(v, 0)[0], 859), str(v), 13, anchor="mt")
            text((start-8, point(0, v)[1]), str(v), 13, anchor="rm")
        text((start, 901), f"Footprint {hi[0]-lo[0]:.1f} \u00d7 {hi[1]-lo[1]:.1f}  /  "
             f"Minimum part gap {gap:.1f}", 18, True)
        text((start, 931), f"Margins: left/right {lo[0]:.1f} each  \u00b7  front/back {lo[1]:.1f} each", 18)
    image.save(HERE / "preview_a1mini_plates.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--studio", type=Path, default=STUDIO)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if not args.verify_only:
        meshes = []
        for pin in PINS:
            mesh = trimesh.load_mesh(HERE / (pin[0] + ".stl"))
            verify_pin(mesh, pin)
            meshes.append(mesh.apply_translation(-mesh.bounds[0]))
        settings = profiles(args.studio)
        for filename, indices in OUTPUTS:
            export(filename, indices, meshes, settings)
        preview(meshes)
    for filename, indices in OUTPUTS:
        verify(filename, indices)


if __name__ == "__main__":
    main()

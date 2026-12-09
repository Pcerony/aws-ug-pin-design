"""Generate the six independently removable Pratone tiles for Chassis v2."""
from io import BytesIO
from itertools import combinations
import json
import os
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import affinity, constrained_delaunay_triangles
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
import trimesh

from generate_grass_cover_100x100_v2 import (
    CENTERS, GREEN, OVERRIDES, THICKNESS, WINDOW, blade_rings, candidates,
    components, estimate, expanded, overhangs, ring_thickness,
    round_loft, slices,
)
from generate_chassis_100x100_v2 import (
    H, HERE, WALLS, as_mesh, chassis, collision, loft, mesh, slab, slice_shape,
    union, valid,
)

SEAM, CLEARANCE, CHAMFER = .30, .20, .30
TAB = Polygon([(0,-2.6),(2.6,-3.8),(3.2,-3.2),(3.2,3.2),(2.6,3.8),(0,2.6)])
CUT = TAB.buffer(CLEARANCE, join_style=2)
NAMES = ["tile_" + str(i) + "_" + name for i, name in enumerate(
    ("back_left", "back_center", "back_right", "front_left", "front_center", "front_right"))]
COLORS = ("#b2ce83", "#86c0a0", "#65ad8c", "#c6d995", "#9ccdb7", "#67afb1")
PROJECT = "a1mini_grass_cover_6tile_v2.3mf"
PREVIEW = "preview_grass_cover_6tile_v2.png"
SPLIT = 99.6 / 6


def joint_transform(shape, axis, edge, along):
    if axis == 1:
        shape = affinity.affine_transform(shape, (0,1,1,0,0,0))
        return affinity.translate(shape, along, edge)
    return affinity.translate(shape, edge, along)


# One joint on every solid seam; the seventh grid adjacency crosses the window.
JOINTS = [(r+c, r+c+1, 0, x-SEAM/2, y)
          for r, y in ((0,-33), (3,33))
          for c, x in enumerate((-SPLIT,SPLIT))]
JOINTS += [(0,3,1,-SEAM/2,-35), (2,5,1,-SEAM/2,35)]


def outlines():
    raw = [box(a+.15 if c else a, y0+.15 if r else y0,
               b-.15 if c < 2 else b, y1-.15 if not r else y1)
           for r, (y0,y1) in enumerate(((-51,0),(0,51)))
           for c, (a,b) in enumerate(zip((-51,-SPLIT,SPLIT), (-SPLIT,SPLIT,51)))]
    shapes = raw.copy()
    assert np.isclose(CUT.intersection(LineString([(SEAM,-5),(SEAM,5)])).length/2,
                      2.959, atol=.001)
    for male, female, *position in JOINTS:
        tab = joint_transform(TAB, *position)
        socket = joint_transform(CUT, *position).intersection(raw[female])
        shapes[male] = shapes[male].union(tab)
        shapes[female] = shapes[female].difference(socket)
    return raw, [p.simplify(1e-9) for p in shapes]


def beveled(poly):
    # Offset each edge inward and intersect adjacent offset lines at each vertex.
    xy = np.asarray(orient(poly).exterior.coords)[:-1]
    edges = np.roll(xy,-1,axis=0)-xy
    normals = np.c_[-edges[:,1],edges[:,0]] / np.linalg.norm(edges,axis=1)[:,None]
    prev = np.roll(normals,1,axis=0)
    bisectors = (normals+prev)/(1+np.sum(normals*prev,axis=1))[:,None]
    inset = xy + CHAMFER*bisectors
    assert Polygon(inset).is_valid and poly.covers(Polygon(inset))
    n = len(xy)
    # The intermediate ring limits the printable step at mitered corners.
    step = np.minimum(.15,.218/np.linalg.norm(bisectors,axis=1))
    rings = ((inset,0),(xy+step[:,None]*bisectors,.1),(xy,CHAMFER),(xy,THICKNESS))
    vertices = np.concatenate([np.c_[ring,np.full(n,z)] for ring,z in rings])
    faces = []
    for ring,start in ((inset,0),(xy,3*n)):
        indices = {tuple(p): start+i for i,p in enumerate(ring)}
        for tri in constrained_delaunay_triangles(Polygon(ring)).geoms:
            ids = [indices[p] for p in list(orient(tri).exterior.coords)[:3]]
            faces.append(ids if start else ids[::-1])
    for start in (0,n,2*n):
        for i in range(n):
            a,b = start+i,start+(i+1)%n
            faces.extend(((a,b,b+n),(a,b+n,a+n)))
    return mesh(vertices,faces)


def make_tiles(raw, outlines, pin_blade_clearance, clutches):
    holes = round_loft(((-.01,2.4),(0,2.39),(.3,2.09),(1.1,2.09),
                        (1.4,2.39),(1.41,2.4)))
    core = box(-48,-48,48,48)
    rings = [(z,core.buffer(r,quad_segs=16))
             for z,r in ((0,1.5),(.1,1.65),(.3,1.8),(THICKNESS,1.8))]
    outer = rings[-1][1]
    deck = loft([np.c_[np.asarray(p.exterior.coords)[:-1],np.full(len(p.exterior.coords)-1,z)]
                 for z,p in rings])
    common = deck - slab(WINDOW,-.01,1.41) - union(
        holes.translate((x,y,0)) for x,y in CENTERS)
    keepouts = [p.translate((0,0,-H)) for p in [*pin_blade_clearance,*clutches]]
    bases, tiles, projections, blade_sets, roots = [], [], [], [], []
    for i,(rect,outline) in enumerate(zip(raw,outlines)):
        base = common ^ beveled(outline)
        projection = outline.intersection(outer).difference(WINDOW)
        fit = projection.intersection(rect).buffer(-.55)
        blades, footprints = [], []
        cx,cy = rect.centroid.coords[0]
        for x,y,k in candidates():
            # Use the native staggered pattern plus a tile-local phase and seed.
            rings = blade_rings(x+(cx%5)-2.5,y+(cy%5)-2.5,k+137*i)
            xy = rings[:,:,:2]
            hull = MultiPoint(xy.reshape(-1,2)).convex_hull
            root = Polygon(xy[0])
            if not fit.covers(hull) or min(hull.distance(Point(p)) for p in CENTERS) < 3.8:
                continue
            if root.area < 6 or min(map(ring_thickness,xy)) < 1.6:
                continue
            blade = loft(rings)
            if any((blade ^ p).volume() > 1e-8 for p in keepouts):
                continue
            if (blade ^ base).volume() < 3 or overhangs([root,*slices(blade)[7:]]) != (0,0):
                continue
            blades.append(blade)
            footprints.append(root)
        assert len(blades) >= 4, (NAMES[i],len(blades))
        tile = union([base,*blades])
        layers = slices(tile)
        assert overhangs(layers) == (0,0), (NAMES[i],overhangs(layers))
        print(f"{NAMES[i]}: {len(blades)} intact blades, {len(layers)} layers, "
              "0 islands, 0 bridges, overhang check passed")
        bases.append(base)
        tiles.append(tile)
        projections.append(projection)
        blade_sets.append(blades)
        roots.append(footprints)
    return tiles, bases, projections, blade_sets, roots


def verify_joints(tiles, projections):
    for tile,outline in zip(tiles,projections):
        shadow = Polygon()
        for contour in tile.project().to_polygons():
            shadow = shadow.symmetric_difference(Polygon(contour).buffer(0))
        assert outline.buffer(1e-7).covers(shadow)
    for male,female,*position in JOINTS:
        profile = joint_transform(TAB,*position)
        points = list(TAB.exterior.coords)[:-1]
        # The nominal projection contains every Z section (the bevel only removes
        # material). Its edge-to-region distance proves the bound continuously.
        for p,q in zip(points,points[1:]):
            edge = joint_transform(LineString([p,q]),*position)
            perp = edge.distance(projections[female])
            assert abs(perp-CLEARANCE) < 1e-8, (male,female,p,q,perp)
        distances = []
        for z in np.linspace(0,THICKNESS,29):
            z = min(z,THICKNESS-1e-6)
            a,b = (slice_shape(tiles[i],z) for i in (male,female))
            distances.append(a.intersection(profile).distance(b))
            assert not a.intersection(profile).is_empty
        assert min(distances) >= .199, (male,female,min(distances))
        print(f"Joint {male}/{female}: {min(distances):.6f} mm perpendicular "
              "clearance, Z=0..1.40 mm")
    for i,j in combinations(range(6),2):
        collision(f"Tile {i} vs {j}",tiles[i],tiles[j])
    # A stationary projection prism covers the other tile for the whole sweep.
    # Disjoint projections are an exact zero-collision certificate for +Z travel.
    for i,j in ((i,j) for i in range(6) for j in range(6) if i != j):
        assert projections[i].distance(projections[j]) >= .199
        prism = slab(projections[j],-30,tiles[j].bounding_box()[-1])
        collision(f"Lift +30 mm: tile {i} vs {j}",tiles[i],prism)


def verify_assembly(tiles, blade_sets, dowel, frame, rigid, pins, pin04, pin06, clutches):
    installed = [t.translate((0,0,H)) for t in tiles]
    combined = union(installed)
    blades = union(b for group in blade_sets for b in group).translate((0,0,H))
    top = slice_shape(rigid,H-1e-6)
    for name,t,part in zip(NAMES,tiles,installed):
        collision(f"{name} vs Chassis v2",part,frame)
        bearing = slice_shape(t,1e-6).intersection(top)
        continuous = max(p.area for p in components(bearing))
        assert continuous >= 15,(name,continuous)
        print(f"{name}: {continuous:.2f} mm^2 continuous bearing")
    for wall,a,b in zip(WALLS,pin04,pin06):
        collision(f"Tiles vs pin {wall.name} +0.40 mm",combined,a)
        collision(f"Blades vs pin {wall.name} +0.60 mm",blades,b)
    for i,obstacle in enumerate(clutches):
        collision(f"Tiles vs clutch {i//2+1} {'sweep' if i%2 else 'envelope'}",
                  combined,obstacle)
    seated_dowels = [dowel.translate((x,y,2.8)) for x,y in CENTERS]
    for shift in ((100,0,0),(0,100,0)):
        for label,part in [("tiles",combined),("chassis",frame),
                           ("pins",union(pins)),("clutches/sweeps",union(clutches)),
                           ("dowels",union(seated_dowels))]:
            collision(f"Tiles vs adjacent {shift} {label}",combined,part.translate(shift))
            if label != "tiles":
                collision(f"Adjacent {shift} tiles vs {label}",combined.translate(shift),part)
    for i,seated in enumerate(seated_dowels,1):
        collision(f"Dowel {i} vs chassis",seated,frame)
        for j in (0,2,3,5):
            collision(f"Dowel {i} vs tile {j}",seated,installed[j])


def export_stl(tm,path):
    tm.export(path)
    saved = trimesh.load_mesh(path)
    valid(saved,path.name)
    assert np.allclose(saved.bounds,tm.bounds,atol=1e-5,rtol=0)


def package(meshes):
    refs = HERE.parent/"test-pins"
    sys.path.insert(0,str(refs))
    try:
        helper = runpy.run_path(str(refs/"pack_a1mini_plates.py"))
    finally:
        sys.path.pop(0)
    settings = helper["profiles"](helper["STUDIO"])
    settings.update(OVERRIDES)
    names = [*NAMES,*(f"cover_dowel_{i}" for i in range(1,5))]
    mins = [(23+43*(i%3),32+60*(i//3)) for i in range(6)]
    mins += [(151,37+24*i) for i in range(4)]
    offsets = [np.r_[xy,0]-tm.bounds[0] for xy,tm in zip(mins,meshes)]
    buffer = BytesIO()
    export = helper["export"]
    export.__globals__.update(
        HERE=HERE, PINS=[(name,) for name in names],
        PLATES=(("Pratone grass cover v2",None,None,6),),
        layout=lambda _: enumerate(offsets),
        ZipFile=lambda _, *args: ZipFile(buffer,*args))
    export(PROJECT,(0,),meshes,settings)
    with ZipFile(buffer) as source, ZipFile(HERE/PROJECT,"w",ZIP_DEFLATED) as dest:
        for name in source.namelist():
            data = source.read(name)
            if name == "Metadata/plate_1.json":
                summary = json.loads(data)
                summary["filament_colors"] = [GREEN]
                data = json.dumps(summary)
            elif name == "3D/3dmodel.model":
                data = data.replace(b"A1 mini pin test-fit plates",b"A1 mini Pratone grass cover v2")
            dest.writestr(name,data)
    with ZipFile(HERE/PROJECT) as z:
        assert z.testzip() is None
        config = ET.fromstring(z.read("Metadata/model_settings.config"))
        model = ET.fromstring(z.read("3D/3dmodel.model"))
        actual = json.loads(z.read("Metadata/project_settings.config"))
        assert actual == settings and actual["layer_height"] == "0.2"
        assert actual["printer_settings_id"] == "Bambu Lab A1 mini 0.4 nozzle"
        assert actual["print_settings_id"] == "0.20mm Standard @BBL A1M"
        assert actual["filament_settings_id"] == ["Bambu PLA Basic @BBL A1M"]
        assert actual["printable_area"] == ["0x0","180x0","180x180","0x180"]
        assert model.get("unit") == "millimeter"
        objs, items, plates = (model.findall("{*}resources/{*}object"),
                               model.findall("{*}build/{*}item"),config.findall("plate"))
        assert len(objs) == len(items) == 10 and len(plates) == 1
        assert plates[0].find("metadata[@key='plater_id']").get("value") == "1"
        ids = [str(i) for i in range(2,12)]
        assert [e.get("value") for e in plates[0].findall(
            "model_instance/metadata[@key='object_id']")] == ids
        rels = ET.fromstring(z.read("3D/_rels/3dmodel.model.rels"))
        targets = {e.get("Target") for e in rels}
        boxes = []
        for oid,name,obj,item,tm,offset in zip(ids,names,objs,items,meshes,offsets):
            assert obj.get("id") == item.get("objectid") == oid
            assert obj.get("name") == name and item.get("printable") == "1"
            assert config.find(f"object[@id='{oid}']/metadata[@key='name']").get("value") == name
            comp = obj.find(".//{*}component")
            path = comp.get(f"{{{helper['PROD']}}}path")
            assert path in targets and comp.get("transform") == helper["IDENTITY"]+" 0 0 0"
            node = ET.fromstring(z.read(path.lstrip("/"))).find(
                f".//{{*}}object[@id='{comp.get('objectid')}']")
            vs = [[float(v.get(k)) for k in "xyz"] for v in node.findall(".//{*}vertex")]
            fs = [[int(f.get(k)) for k in ("v1","v2","v3")] for f in node.findall(".//{*}triangle")]
            valid(trimesh.Trimesh(vs,fs,process=False),f"3MF {name}")
            assert np.allclose(vs,tm.vertices,atol=1e-7,rtol=0) and np.array_equal(fs,tm.faces)
            transform = np.fromstring(item.get("transform"),sep=" ")
            assert np.allclose(transform,np.r_[np.eye(3).ravel(),offset])
            placed = np.array(vs)+transform[9:]
            lo,hi = placed.min(axis=0),placed.max(axis=0)
            assert min(lo[:2]) >= 15 and max(hi[:2]) <= 165 and abs(lo[2]) < 1e-8
            assert lo[0] >= 20 or lo[1] >= 30
            boxes.append(box(*lo[:2],*hi[:2]))
        gap = min(a.distance(b) for a,b in combinations(boxes,2))
        assert gap >= 6,(gap,[b.bounds for b in boxes])
        summary = json.loads(z.read("Metadata/plate_1.json"))
        assert summary["filament_colors"] == [GREEN]
        assert [o["name"] for o in summary["bbox_objects"]] == names
        assert np.allclose(summary["bbox_all"],unary_union(boxes).bounds,atol=1e-5)
    print(f"3MF: 10 separate objects on Plate 1; minimum gap {gap:.3f} mm; "
          "15 mm margins and keep-out verified")
    return offsets


def preview(frame,tiles,bases,roots,pins,dowel,offsets,volume,mass):
    import matplotlib
    matplotlib.use("Agg")
    check_output = subprocess.check_output

    def bundled_fonts(command,*args,**kwargs):
        if command[0] == "fc-list":
            return b"--format" if "--help" in command else b""
        if command[0] == "system_profiler":
            return b"<plist version='1.0'><array><dict><key>_items</key><array/></dict></array></plist>"
        return check_output(command,*args,**kwargs)

    with patch.object(subprocess,"check_output",bundled_fonts):
        import matplotlib.pyplot as plt
    from matplotlib.colors import to_rgb
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    ink,teal,orange = "#244438","#538781","#e98a49"
    fig = plt.figure(figsize=(16,13),layout="constrained")
    fig.suptitle("PRATONE GRASS COVER  /  6-TILE MODULAR V2",fontsize=20,fontweight="bold")
    grid = fig.add_gridspec(2,2)

    def draw(ax,shape,color,lw=.6):
        for p in components(shape):
            if not isinstance(p,Polygon):
                continue
            ax.fill(*p.exterior.xy,facecolor=color,edgecolor=ink,linewidth=lw)
            for ring in p.interiors:
                ax.fill(*ring.xy,facecolor="white",edgecolor=ink,linewidth=lw)

    def label(ax,text,xy):
        ax.text(*xy,text,ha="center",va="center",fontsize=9,color=ink,
                bbox=dict(fc="white",ec="none",alpha=.9,pad=2))

    plans = [slice_shape(b,.7) for b in bases]
    ax = fig.add_subplot(grid[0,0])
    for i,(plan,group,color) in enumerate(zip(plans,roots,COLORS)):
        draw(ax,plan,color)
        for root in group:
            draw(ax,root,"#548259",.35)
        label(ax,f"{i}  /  {len(group)} blades",(0 if i%3 == 1 else (-37 if i%3 == 0 else 37),
                                                 -45 if i<3 else 45))
    ax.set(title="01  /  ASSEMBLED TOP PLAN",aspect="equal",xlim=(-55,55),ylim=(55,-55),
           xlabel="X (mm)",ylabel="Y (mm)")

    detail = grid[0,1].subgridspec(2,1,height_ratios=(2.2,1))
    ax = fig.add_subplot(detail[0])
    _,_,_,edge,y = JOINTS[0]
    focus = box(edge-2,y-5,edge+5.2,y+5)
    for i in (0,1):
        draw(ax,plans[i].intersection(focus),COLORS[i])
    p = np.array([edge+1.6,y-2.6-1.6*1.2/2.6])
    n = np.array([-1.2/2.6,-1.])
    q = p+.2*n/np.linalg.norm(n)
    ax.plot(*np.array([p,q]).T,color="#9d472d",lw=2,marker=".",ms=4)
    ax.annotate("0.20 mm normal clearance",(p+q)/2,(edge+4.5,y-4.15),
                ha="right",color=ink,arrowprops=dict(arrowstyle="-",color=ink))
    ax.annotate("0.30 mm seam",(edge+.15,y+4.4),(edge+2.4,y+4.4),
                color=ink,arrowprops=dict(arrowstyle="->",color=ink),va="center",ha="center")
    ax.set(title="02  /  MITERED SOCKET AND SEATED SECTION",aspect="equal",
           xlim=(edge-2,edge+5.2),ylim=(y-5,y+5),xlabel="X (mm)",ylabel="Y (mm)")

    ax = fig.add_subplot(detail[1])
    sy = -48
    def xz(solid):
        return affinity.scale(slice_shape(solid.rotate((90,0,0)),sy),yfact=-1,origin=(0,0))
    clip = box(edge-5,0,edge+5,8.05)
    rail = xz(frame).intersection(clip)
    assert rail.area > 0
    draw(ax,rail,teal)
    for i in (0,1):
        draw(ax,xz(bases[i].translate((0,0,H))).intersection(clip),COLORS[i])
    ax.annotate("0.30 mm bottom chamfer",(edge-.16,H+.12),(edge+1,9.3),
                color=ink,arrowprops=dict(arrowstyle="->",color=ink))
    ax.axhline(H,color=ink,ls=":",lw=.7)
    ax.text(edge-4.7,H-.55,"CHASSIS V2   /   Z = 6.60 mm seating plane",
            fontsize=8,color="white")
    ax.set(xlim=(edge-5,edge+5),ylim=(4,10.2),xlabel=f"X (mm)   /   Y = {sy:.2f} mm",
           ylabel="Z (mm)")

    ax = fig.add_subplot(grid[1,0],projection="3d")
    triangles,colors = [],[]
    elev,azim = 40,-54
    el,az = np.radians([elev,azim])
    eye = np.array([np.cos(el)*np.cos(az),np.cos(el)*np.sin(az),np.sin(el)])
    for solid,color in [(frame,teal),*((t.translate((0,0,H)),c) for t,c in zip(tiles,COLORS)),
                        *((pin,orange) for pin in pins)]:
        tm = as_mesh(solid)
        visible = tm.face_normals @ eye > 0
        triangles.extend(tm.triangles[visible])
        shade = .64+.36*np.clip(tm.face_normals[visible] @ np.array([-.35,-.4,.84]),0,1)
        colors.extend(shade[:,None]*np.asarray(to_rgb(color)))
    ax.add_collection3d(Poly3DCollection(triangles,facecolors=colors,linewidths=0))
    ax.set(xlim=(-54,54),ylim=(-54,54),zlim=(0,61),title="03  /  SEATED ASSEMBLY")
    ax.set_box_aspect((108,108,61))
    ax.set_proj_type("ortho")
    ax.view_init(elev,azim)
    ax.set_axis_off()

    ax = fig.add_subplot(grid[1,1])
    draw(ax,box(0,0,180,180),"#f2f5f1")
    draw(ax,box(0,0,20,30),"#e8bcae")
    ax.plot(*box(15,15,165,165).exterior.xy,"--",lw=.8,color=teal)
    for i,(plan,offset,color) in enumerate(zip(plans,offsets,COLORS)):
        placed = affinity.translate(plan,*offset[:2])
        draw(ax,placed,color)
        label(ax,str(i),placed.representative_point().coords[0])
    for i,(x,y,_) in enumerate(offsets[6:],1):
        draw(ax,affinity.translate(slice_shape(dowel,2.6),x,y),"#a098b3")
        ax.text(x+3.6,y,f"D{i}",va="center",fontsize=8,color=ink)
    ax.set(title="04  /  A1 MINI  ·  PLATE 1  ·  180 × 180 mm",aspect="equal",
           xlim=(-4,184),ylim=(-4,184),xticks=range(0,181,30),yticks=range(0,181,30),
           xlabel=f"{volume:.6f} cm³ solid volume  /  {mass:.3f} g estimated PLA")
    ax.set_axisbelow(True)
    ax.grid(alpha=.22)
    fig.savefig(HERE/PREVIEW,dpi=230)
    plt.close(fig)


def main():
    frame,rigid,_,_ = chassis()
    pins = [wall.pin() for wall in WALLS]
    pin04 = [expanded(pin,.4) for pin in pins]
    pin06 = [expanded(pin,.6) for pin in pins]
    clutches = [p for wall in WALLS for e,s,_ in wall.clutches() for p in (e,s)]
    assert len(pins) == 4 and len(clutches) == 16
    tiles,bases,projections,blades,roots = make_tiles(*outlines(),pin06,clutches)
    dowel = round_loft(((0,1.65),(.4,2.05),(4.8,2.05),(5.2,1.65)))
    dl = slices(dowel)
    assert overhangs(dl) == (0,0)
    print(f"Dowel: {len(dl)} layers, 0 islands, 0 bridges, overhang check passed")
    verify_joints(tiles,projections)
    verify_assembly(tiles,blades,dowel,frame,rigid,pins,pin04,pin06,clutches)
    volume,mass = np.sum([estimate(t,slices(t)) for t in tiles]+[estimate(dowel,dl)]*4,axis=0)
    print(f"Total: {volume:.6f} cm^3, {mass:.3f} g estimated PLA")
    assert mass <= 23,mass
    meshes = [as_mesh(t) for t in tiles]+[as_mesh(dowel)]*4
    folder = HERE/"tiles-6-v2"
    folder.mkdir(exist_ok=True)
    for name,tm in zip(NAMES,meshes):
        export_stl(tm,folder/f"{name}.stl")
    export_stl(meshes[-1],HERE/"cover_dowel_6tile_v2.stl")
    offsets = package(meshes)
    with TemporaryDirectory(dir=HERE) as cache, patch.dict(os.environ,{"MPLCONFIGDIR":cache}):
        preview(frame,tiles,bases,roots,pins,dowel,offsets,volume,mass)
    print("All 6-tile grass cover v2 verification assertions passed.")


if __name__ == "__main__":
    main()

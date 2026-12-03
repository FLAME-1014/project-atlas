"""Render the fictional Harbor Town scene plate used by the field observation UI.

Run with Blender, for example:
  blender --background --python scripts/render_harbor_scene.py

The scene is an authored visual aid. Its architecture, vegetation, shoreline and
roads are illustrative. Location markers and network lines belong to the UI and
are drawn separately from the model's current world state.
"""

from __future__ import annotations

import argparse
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Vector


SEED = 82
WIDTH = 1600
HEIGHT = 1000
OUTPUT = Path("frontend/public/assets/harbor-town.webp")
random.seed(SEED)


def material(name: str, colour: tuple[float, float, float, float], roughness: float = 0.86, metallic: float = 0.0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = colour
    mat.use_nodes = True
    bsdf = next(node for node in mat.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = colour
    bsdf.inputs["Roughness"].default_value = roughness
    if "tile" in name or "roof" in name or "plaster" in name or "coastline" in name or "grass" in name:
        nodes = mat.node_tree.nodes
        links = mat.node_tree.links
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 18.0 if "tile" in name or "roof" in name else 3.4
        noise.inputs["Detail"].default_value = 2.1
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.12
        bump.inputs["Distance"].default_value = 0.035 if "tile" in name or "roof" in name else 0.12
        links.new(noise.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    bsdf.inputs["Metallic"].default_value = metallic
    return mat


def mesh_object(name: str, vertices, faces, mat, z=0.0):
    mesh = bpy.data.meshes.new(name + " geometry")
    mesh.from_pydata([(x, y, h + z) for x, y, h in vertices], [], faces)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def ground_height(x: float, y: float):
    # A low, inhabited headland gives the rooflines a little elevation context.
    outer_ridge = 0.68 * math.exp(-((x - 36) / 21) ** 2 - ((y - 13) / 17) ** 2)
    village_slope = 0.42 * math.exp(-((x - 40) / 23) ** 2 - ((y - 77) / 22) ** 2)
    little_terraces = 0.16 * math.exp(-((x - 70) / 27) ** 2 - ((y - 23) / 15) ** 2)
    detail = 0.04 * math.sin(x * 0.31) * math.cos(y * 0.22)
    return max(0.03, 0.12 + outer_ridge + village_slope + little_terraces + detail)


def headland_mesh(shoreline):
    # A subdivided continuous surface follows the tide line and gently undulates
    # behind the houses instead of ending as a flat paper island.
    max_x, max_y, spacing = 100, 110, 2
    verts, faces = [], []
    for y in range(0, max_y + 1, spacing):
        for x in range(0, max_x + 1, spacing):
            coast = shoreline[int(x)]
            z = ground_height(x, y) if y <= coast + 2 else -0.2
            verts.append((x, y, z))
    cols = max_x // spacing + 1
    for row in range(max_y // spacing):
        for col in range(max_x // spacing):
            corners = (row * cols + col, row * cols + col + 1, (row + 1) * cols + col + 1, (row + 1) * cols + col)
            x = col * spacing + spacing / 2
            y = row * spacing + spacing / 2
            if y + spacing / 2 <= shoreline[int(x)]:
                faces.append(corners)
    terrain = mesh_object("continuous relief of the fictional headland", verts, faces, land_mat)
    for polygon in terrain.data.polygons:
        polygon.use_smooth = True
    return terrain


def box(name: str, location, dimensions, mat, bevel=0.0, rotation=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = dimensions
    obj.rotation_euler.z = rotation
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat)
    if bevel:
        edge = obj.modifiers.new("Soft worn corners", "BEVEL")
        edge.width = bevel
        edge.segments = 2
    return obj


def building(name, x, y, w, d, height, wall, roof, angle=0.0, gabled=True):
    base_z = 0.18
    surface_z = ground_height(x, y)
    base_z += surface_z
    box(name + " plaster and timber", (x, y, base_z + height * 0.48), (w, d, height), wall, 0.11, angle)

    roof_start = len(bpy.context.scene.objects)

    def local(dx, dy):
        return (x + dx * math.cos(angle) - dy * math.sin(angle), y + dx * math.sin(angle) + dy * math.cos(angle))

    if gabled:
        # Two quietly varied roof planes meet at a long ridgeline.
        ridge = min(d, w) * 0.31
        left = [(-w / 2 - 0.22, -d / 2 - 0.25, height), (w / 2 + 0.22, -d / 2 - 0.25, height), (0, -d / 2 - 0.25, height + ridge)]
        right = [(w / 2 + 0.22, -d / 2 - 0.25, height), (-w / 2 - 0.22, d / 2 + 0.25, height), (0, d / 2 + 0.25, height + ridge)]
        # Build complete pitched roof as a pentagonal ridge profile extruded along x.
        roof_profile = [(-d / 2 - 0.32, height - 0.02), (d / 2 + 0.32, height - 0.02), (0, height + ridge)]
        vertices = []
        for px, ph in roof_profile:
            a, b = local(-w / 2 - 0.25, px)
            c, e = local(w / 2 + 0.25, px)
            vertices.extend([(a, b, ph + base_z), (c, e, ph + base_z)])
        # Individual softly varied slates share one mesh object, which keeps the
        # offline render responsive even with dozens of detailed rooftops.
        mesh = bpy.data.meshes.new(name + " roof tiles")
        tile_vertices, tile_faces = [], []
        columns = max(4, int(w / 0.98))
        for row in range(5):
            tile_y = -d / 2 + (row + 0.5) * d / 5
            roof_height = height + ridge * (1 - abs(tile_y) / max(d / 2 + 0.32, 0.01))
            for col in range(columns):
                tile_x = -w / 2 + (col + 0.5) * w / columns
                dx, dy = w / columns * random.uniform(0.89, 0.98) / 2, d / 5 * random.uniform(0.92, 1) / 2
                rise = ridge * 2 / max(d, w) * dy
                cx, cy = local(tile_x, tile_y)
                first = len(tile_vertices)
                tile_vertices.extend([
                    (cx - dx, cy - dy, base_z + roof_height - rise + 0.055),
                    (cx + dx, cy - dy, base_z + roof_height - rise + 0.055),
                    (cx + dx, cy + dy, base_z + roof_height + rise + 0.055),
                    (cx - dx, cy + dy, base_z + roof_height + rise + 0.055),
                ])
                tile_faces.append((first, first + 1, first + 2, first + 3))
        mesh.from_pydata(tile_vertices, [], tile_faces)
        mesh.materials.clear()
        for tile_mat in roof_mats:
            mesh.materials.append(tile_mat)
        for polygon in mesh.polygons:
            polygon.material_index = random.randrange(len(roof_mats)) if random.random() < 0.16 else 0
        tiled_roof = bpy.data.objects.new(name + " hand-laid clay tiles", mesh)
        bpy.context.collection.objects.link(tiled_roof)
        a, b = local(-w / 2 - 0.3, 0)
        c, e = local(w / 2 + 0.3, 0)
        mid = height + ridge + base_z + 0.08
        box(name + " roof ridge", ((a + c) / 2, (b + e) / 2, mid), (w + 0.68, 0.16, 0.1), roof, 0.025, angle)
    else:
        box(name + " weathered roof", (x, y, base_z + height + 0.19), (w + 0.44, d + 0.44, 0.36), roof, 0.09, angle)

    # Small deep-set windows remain visible between the roof edges at the UI's overview scale.
    if w > 4.5:
        facade_z = base_z + height * 0.5
        for offset in (-w * 0.28, w * 0.28):
            px, py = local(offset, -d / 2 - 0.04)
            window = box(name + " dark window", (px, py, facade_z), (0.56, 0.1, 0.82), window_mat, 0.035, angle)
            # Pale shutters are simple chips, not exaggerated picture-book detailing.
            for shutter in (-1, 1):
                sx, sy = local(offset + shutter * 0.39, -d / 2 - 0.055)
                box(name + " painted shutter", (sx, sy, facade_z), (0.16, 0.095, 0.72), faded_blue, 0.025, angle)
        door_x, door_y = local(0, -d / 2 - 0.055)
        box(name + " timber entry", (door_x, door_y, base_z + 1.0), (0.68, 0.105, 1.72), door_mat, 0.04, angle)
        box(name + " door lintel", (door_x, door_y - 0.015, base_z + 1.9), (0.9, 0.15, 0.14), window_mat, 0.025, angle)


def road(name, points, width=1.25, mat=None):
    # Smooth each established route without changing its data-driven endpoints.
    dense = []
    for start, end in zip(points, points[1:]):
        for index in range(6):
            blend = index / 6
            dense.append((start[0] * (1 - blend) + end[0] * blend, start[1] * (1 - blend) + end[1] * blend))
    dense.append(points[-1])
    left, right = [], []
    for index, (x, y) in enumerate(dense):
        prev = Vector(dense[max(0, index - 1)])
        nex = Vector(dense[min(len(dense) - 1, index + 1)])
        direction = (nex - prev).normalized()
        side = Vector((-direction.y, direction.x)) * width / 2
        z = ground_height(x, y) + 0.08
        left.append((x + side.x, y + side.y, z))
        right.append((x - side.x, y - side.y, z))
    vertices = left + right
    total = len(dense)
    faces = [(total + i, total + i + 1, i + 1, i) for i in range(total - 1)]
    return mesh_object(name, vertices, faces, mat or road_mat)


def tree(x, y, scale=1.0, terrain=None):
    terrain = ground_height(x, y) if terrain is None else terrain
    box("Tapered cypress trunk", (x, y, terrain + 0.68 * scale), (0.20 * scale, 0.22 * scale, 1.32 * scale), bark, 0.08)
    crown = random.choice(leaf_mats)
    # Three overlapped crowns catch side light and read as a whole tree, not map pins.
    for dx, dy, dz, radius, squash in [
        (-0.36, 0.04, 1.45, 0.8, 0.92), (0.36, 0.12, 1.55, 0.76, 1.02),
        (0, -0.34, 1.67, 0.82, 0.89), (0, 0.02, 2.05, 0.65, 1.04),
    ]:
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=radius * scale, location=(x + dx * scale, y + dy * scale, terrain + dz * scale))
        obj = bpy.context.object
        obj.name = "clustered evergreen leaves"
        obj.scale = (1.0, 0.82, squash)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        obj.data.materials.append(crown)


def low_wall(name, a, b, height=0.48, mat=None):
    av, bv = Vector(a), Vector(b)
    mid = (av + bv) / 2
    direction = bv - av
    obj = box(name, (mid.x, mid.y, height * 0.5 + 0.1), (direction.length, 0.26, height), mat or stone, 0.08)
    obj.rotation_euler.z = math.atan2(direction.y, direction.x)


def shoreline_reeds():
    reed_mat = material("salt grasses along the bay", (0.48, 0.51, 0.33, 1))
    rng = random.Random(42)
    for cx, cy, length in [(22, 92, 12), (28, 100, 10), (72, 91, 13), (83, 89, 9), (88, 96, 12), (58, 103, 9)]:
        for _ in range(32):
            x = cx + rng.uniform(-length / 2, length / 2)
            y = cy + rng.uniform(-1.1, 1.1)
            if random.random() < 0.36:
                continue
            bpy.ops.mesh.primitive_cone_add(vertices=5, radius1=0.025, radius2=0, depth=rng.uniform(0.4, 0.95), location=(x, y, 0.48 + rng.uniform(0, 0.25)))
            blade = bpy.context.object
            blade.name = "individual shore reed"
            blade.data.materials.append(reed_mat)
            blade.rotation_euler.y = rng.uniform(-0.18, 0.18)


def fishing_boats():
    hull_mat = material("blue-black fishing hull paint", (0.14, 0.27, 0.29, 1), 0.42)
    sail_mat = material("warm ivory canvas sail", (0.72, 0.64, 0.49, 1))
    for index, (x, y, length, width) in enumerate([(18, 111, 8.0, 2.4), (29, 113, 6.0, 1.8)]):
        vertices = [
            (x - width / 2, y - length / 2, 0.28), (x + width / 2, y - length / 2, 0.28),
            (x + width * 0.42, y + length / 2 - 1.1, 0.3), (x, y + length / 2, 0.34),
            (x - width * 0.42, y + length / 2 - 1.1, 0.3),
            (x - width / 2, y - length / 2, 1.08), (x + width / 2, y - length / 2, 1.08),
            (x + width * 0.42, y + length / 2 - 1.1, 0.93), (x, y + length / 2, 0.9),
            (x - width * 0.42, y + length / 2 - 1.1, 0.93),
        ]
        boat = mesh_object(f"tied-up fishing boat {index + 1}", vertices, [(0, 4, 3, 2, 1), (5, 6, 7, 8, 9), (0, 1, 6, 5), (1, 2, 7, 6), (2, 3, 8, 7), (3, 4, 9, 8), (4, 0, 5, 9)], hull_mat)
        bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=0.085, depth=4.6 if index == 0 else 3.8, location=(x, y, 2.5))
        mast = bpy.context.object
        mast.name = "weathered fishing mast"
        mast.data.materials.append(bark)
        sail = mesh_object("furled cream working sail", [(x, y - length * 0.24, 1.45), (x, y + length * 0.2, 1.48), (x + 1.5, y + length * 0.02, 3.45)], [(0, 1, 2)], sail_mat)


def warehouse(x, y, rotation=0.0):
    building("Harbour freight shed", x, y, 9, 6, 3.2, stone, zinc, rotation, False)
    for stripe in (-2.5, 0, 2.5):
        px = x + stripe * math.cos(rotation)
        py = y + stripe * math.sin(rotation)
        box("Roll-up loading door", (px, py - 3.05, 1.6), (1.6, 0.08, 2.5), dock_door, 0.08, rotation)


def make_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)

    global land_mat, terrain_mat, sea_mat, road_mat, roof_mats, wall_mats, leaf_mats
    global stone, zinc, dock_door, bark, window_mat, faded_blue, door_mat
    land_mat = material("weathered chalky coastline", (0.48, 0.48, 0.37, 1))
    terrain_mat = material("cultivated island grass", (0.34, 0.45, 0.30, 1))
    sea_mat = material("deep jade harbour water", (0.035, 0.26, 0.31, 1), 0.25, 0.24)
    road_mat = material("quiet grey limestone lanes", (0.59, 0.56, 0.47, 1))
    old_plaster = material("salt-faded limewash", (0.81, 0.76, 0.65, 1))
    ochre_plaster = material("warm harbour brick", (0.62, 0.42, 0.29, 1))
    coral_plaster = material("old red plaster", (0.64, 0.35, 0.29, 1))
    pale_plaster = material("cream shopfronts", (0.85, 0.76, 0.61, 1))
    wall_mats = [old_plaster, ochre_plaster, coral_plaster, pale_plaster]
    slate = material("blue-grey clay tiles", (0.35, 0.45, 0.47, 1))
    weathered_slate = material("aged charcoal roof tiles", (0.30, 0.36, 0.37, 1))
    red_tile = material("weathered russet tile", (0.46, 0.27, 0.21, 1))
    zinc = material("oxidised zinc roof", (0.33, 0.41, 0.41, 1), 0.65, 0.16)
    roof_mats = [slate, weathered_slate, red_tile]
    stone = material("working port concrete", (0.39, 0.44, 0.41, 1))
    dock_door = material("deep warehouse green", (0.21, 0.31, 0.28, 1))
    bark = material("wet cypress bark", (0.3, 0.23, 0.16, 1))
    window_mat = material("old blue-green glass", (0.1, 0.22, 0.23, 1), 0.28)
    faded_blue = material("painted shutters", (0.28, 0.43, 0.44, 1))
    door_mat = material("worn blue pine doors", (0.28, 0.37, 0.35, 1))
    leaf_mats = [material("camellia leaves", (0.19, 0.31, 0.23, 1)), material("pine leaves", (0.25, 0.34, 0.24, 1)), material("laurel leaves", (0.31, 0.39, 0.26, 1))]
    pier_wood = material("sun-bleached wharf timbers", (0.43, 0.32, 0.22, 1))
    awning_mats = [material("faded persimmon awning", (0.56, 0.27, 0.2, 1)), material("sage awning", (0.29, 0.42, 0.37, 1)), material("washed canvas awning", (0.74, 0.62, 0.43, 1))]

    # A hand-shaped headland, without chart borders or implied real-world geography.
    shoreline = [92 + int(3.0 * math.sin(x / 8.5) + 1.2 * math.sin(x / 3.1) + 0.6 * math.sin(x * 1.87)) for x in range(101)]
    shore = [(0, 90), (18, 95), (29, 91), (42, 94), (54, 88), (65, 86), (77, 89), (88, 88), (100, 90), (100, 140), (0, 140)]
    box("Quiet teal water", (50, 125, -0.7), (180, 100, 0.8), sea_mat, 0.4)
    headland_mesh(shoreline)

    # Open hillside park and orchard among residential terraces.
    patches = [
        (31, 23, 11, 9, (0.29, 0.40, 0.28, 1)), (46, 31, 10, 7, (0.34, 0.42, 0.29, 1)),
        (39, 48, 12, 8, (0.26, 0.36, 0.27, 1)), (49, 71, 12, 9, (0.33, 0.41, 0.29, 1)),
        (77, 56, 11, 8, (0.29, 0.38, 0.27, 1)),
    ]
    for index, (cx, cy, w, d, color) in enumerate(patches):
        patch = material(f"garden patch {index}", color)
        box("patch of lawn and coastal garden", (cx, cy, 0.1), (w, d, 0.08), patch, 2.0)

    # Pale public road stones link the scenario's ten actual locations.
    routes = [
        ("Port Market artery", [(8, 52), (16, 53), (26, 49), (37, 46), (49, 43), (64, 45)], 2.3),
        ("Warehouse row lane", [(8, 52), (13, 60), (18, 72)], 1.65),
        ("Old dock quay road", [(13, 60), (9, 72), (4, 86)], 1.6),
        ("Northern hillside lane", [(26, 49), (29, 37), (34, 28), (38, 18)], 1.6),
        ("Town Park lane", [(34, 28), (43, 31), (49, 43)], 1.5),
        ("Southern residential lane", [(37, 46), (41, 55), (43, 62)], 1.8),
        ("High Street", [(64, 45), (72, 42), (78, 39)], 1.7),
        ("Cafe Lane", [(72, 42), (73, 34), (69, 26)], 1.45),
        ("South Market lane", [(64, 45), (64, 55), (60, 63)], 1.65),
        ("Small south neighbourhood lane", [(43, 62), (50, 62), (60, 63)], 1.45),
    ]
    for name, points, width in routes:
        road(name, points, width)

    # An organically varied port with sheds, a concrete quay and old working docks.
    box("Old harbour quay", (7, 89.2, 0.12), (21, 11, 0.43), stone, 0.45)
    for index in range(11):
        box("Individual wharf plank", (1.5 + index * 1.08, 83.95, 0.41), (0.88, 0.25, 0.06), pier_wood, 0.05, random.uniform(-0.035, 0.035))
    for x in (2.1, 7.1, 12.2):
        box("Piled harbour pier", (x, 95.2, 0.2), (1.75, 15, 0.32), pier_wood, 0.1)
        for y in (89, 94, 99, 102):
            box("Pier piling", (x, y, -0.28), (0.3, 0.32, 1.15), bark, 0.1)
    warehouse(4.0, 77.0, 0.16)
    warehouse(15.0, 77.5, -0.09)
    warehouse(19, 70.5, 0.12)
    for x, y in [(0.0, 68), (5.0, 70), (11, 68), (17, 83)]:
        tree(x, y, random.uniform(0.72, 0.93))
    # One modest fishing boat, moored parallel to the outside wharf.
    fishing_boats()
    shoreline_reeds()

    # Homes sit along an airy ridge street; tree canopy shades irregular footpaths.
    homes = [
        (30, 14, 7.0, 5.3), (39, 16, 6.1, 5.2), (26, 22, 6.2, 4.8), (41, 24, 7.1, 5.1),
        (33, 34, 7.2, 4.9), (44, 28, 6.0, 4.7), (27, 39, 6.4, 4.8),
        (36, 59, 6.4, 5.1), (46, 61, 7.0, 5.2), (33, 66, 6.0, 4.7), (49, 67, 6.5, 4.7),
        (38, 73, 6.6, 5.0), (50, 75, 6.0, 4.8), (42, 80, 5.9, 4.7),
    ]
    for index, (x, y, w, d) in enumerate(homes):
        wall = random.choice(wall_mats)
        roof = random.choice(roof_mats)
        building(f"Ridge-home {index + 1:02d}", x, y, w, d, random.uniform(3.2, 4.4), wall, roof, random.choice((0, 0, 0.12, -0.12)))
        if index % 3 == 1:
            px, py = x + 1.1, y - 0.3
            tree(px, py, random.uniform(0.65, 0.82), ground_height(px, py))

    # A small park in the residential valley, with an open paved forecourt.
    box("Town Park central lawn", (44, 31, 0.16), (11.4, 9.0, 0.13), material("park lawn", (0.34, 0.44, 0.29, 1)), 1.1)
    path_mat = material("park paths pale river stone", (0.64, 0.61, 0.52, 1))
    for points in [[(44, 26.3), (44, 35.7)], [(38.3, 31), (49.7, 31)]]:
        road("winding paths through Town Park", points, 0.52, path_mat)
    for wall_line in [[(37.6, 27.0), (38.2, 29.5)], [(37.6, 35), (38.2, 33)], [(49.9, 28.5), (50.5, 30.5)], [(50, 34.5), (49.5, 32.6)]]:
        low_wall("dry-stacked park garden wall", wall_line[0], wall_line[1], 0.48, stone)
    for x, y, scale in [(37.3, 27, 0.94), (47.9, 27.8, 0.9), (38, 35.3, 0.9), (49.6, 34.8, 0.87), (43, 27.0, 0.82), (50.4, 31.2, 0.8)]:
        tree(x, y, scale)
    box("weathered stone square", (64, 45, 0.17), (11, 8, 0.18), material("market cobbles", (0.57, 0.53, 0.44, 1)), 1.0)
    # Open market shade with alternating, softly worn awnings.
    for index, x in enumerate((60.5, 63.1, 65.7, 68.3)):
        box("market pavilion upright", (x, 43.7, 1.3), (0.22, 0.22, 2.5), bark, 0.07)
        box("market pavilion awning", (x, 43.65, 2.72), (2.3, 4.9, 0.19), awning_mats[index % len(awning_mats)], 0.09, random.uniform(-0.04, 0.04))

    # Tightly built older shop streets. Each shopfront is individually varied.
    shops = [(64, 39.5), (70.0, 41), (76, 38), (78, 34), (75, 30), (68, 26), (72, 25.5), (62, 49), (57, 58), (62, 61), (67, 61), (56, 44), (53, 46), (72, 47), (80, 47), (68, 53)]
    for index, (x, y) in enumerate(shops):
        wall = random.choice(wall_mats)
        roof = random.choice(roof_mats)
        yaw = math.pi / 2 + random.uniform(-0.16, 0.16) if index % 3 else random.uniform(-0.1, 0.1)
        building(f"Old market shophouse {index + 1:02d}", x, y, random.uniform(5.1, 6.6), random.uniform(4.5, 5.8), random.uniform(3.4, 4.7), wall, roof, yaw)
        if index % 2 == 0:
            box("faded canvas street awning", (x, y - 2.2, 2.05), (2.6, 0.68, 0.22), random.choice(awning_mats), 0.08, yaw)
            for post_dx in (-1.15, 1.15):
                post_x = x + post_dx * math.cos(yaw)
                post_y = y + post_dx * math.sin(yaw) - 2.2
                box("awnings slender post", (post_x, post_y, 1.15), (0.09, 0.09, 1.75), bark, 0.025)

    # Roadside shade and a wind-swept ribbon of trees above the waterline.
    for x, y, scale in [(31, 40, 0.84), (24, 48, 0.9), (51, 41, 0.82), (47, 51, 0.86), (30, 54, 0.9),
                        (34, 60, 0.79), (49, 57, 0.9), (52, 75, 0.75), (79, 49, 0.83), (82, 41, 0.81),
                        (72, 69, 0.89), (70, 76, 0.85), (82, 72, 0.96), (88, 66, 0.92), (86, 53, 0.8)]:
        tree(x, y, scale)

    # Gentle relief under the outer village gives depth, while the location plate remains legible.
    hill = material("higher ridge olive green", (0.25, 0.35, 0.25, 1))
    for x, y, w, d, z in [(26, 15, 8, 2.4, 0.32), (39, 12, 12, 2.1, 0.2), (49, 21, 5, 2, 0.18), (34, 75, 10, 2.2, 0.15)]:
        box("low sheltered garden terrace", (x, y, z), (w, d, 0.13), hill, 0.5)

    world = bpy.data.worlds.new("late-afternoon sea haze")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.27, 0.38, 0.38, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.56
    bpy.context.scene.world = world

    bpy.ops.object.light_add(type="AREA", location=(10, 12, 155))
    key = bpy.context.object
    key.name = "large hazy late-afternoon sun"
    key.data.energy = 44000
    key.data.shape = "DISK"
    key.data.size = 82
    target = Vector((49, 48, 0))
    key.rotation_euler = (target - key.location).to_track_quat("-Z", "Y").to_euler()

    bpy.ops.object.camera_add(location=(50, -23, 126))
    camera = bpy.context.object
    camera.name = "landscape overview"
    camera.rotation_euler = (Vector((50, 57, 0)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 138
    camera.data.lens = 48
    bpy.context.scene.camera = camera

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 28
    scene.cycles.use_denoising = True
    scene.render.resolution_x = WIDTH
    scene.render.resolution_y = HEIGHT
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "WEBP"
    scene.render.image_settings.quality = 86
    scene.render.image_settings.compression = 15
    scene.render.image_settings.file_format = "PNG"
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = 0.8
    scene.camera.data.dof.use_dof = False
    scene.render.film_transparent = False
    scene.render.image_settings.color_mode = "RGB"
    scene.camera.data.lens = 48
    scene.world.color = (0.09, 0.18, 0.19)
    scene.render.filepath = str(OUTPUT.resolve())


def main():
    global WIDTH, HEIGHT, OUTPUT
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--preview", action="store_true")
    arguments = parser.parse_args(argv)
    WIDTH, HEIGHT = arguments.width, arguments.height
    OUTPUT = arguments.output.resolve()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    make_scene()
    scene = bpy.context.scene
    scene.render.image_settings.file_format = "PNG" if OUTPUT.suffix.lower() == ".png" else "WEBP"
    if arguments.preview:
        scene.render.resolution_percentage = 65
        scene.cycles.samples = 6
    bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT.with_suffix(".blend")))
    bpy.ops.render.render(write_still=True)
    print(f"Rendered illustrative Harbor Town scene to {OUTPUT}")


if __name__ == "__main__":
    import os

    main()

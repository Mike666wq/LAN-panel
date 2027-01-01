"""Small modeling helpers. All dimensions and positions passed in millimetres."""
import math

import bpy
from mathutils import Vector

MM = 0.001


def meters(values):
    return Vector(values) * MM


def linear(value):
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def material(name, hex_color, roughness, metal=0, *, coat=0, glow=0):
    rgba = tuple(linear(int(hex_color[i:i + 2], 16) / 255) for i in (0, 2, 4)) + (1,)
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    shader = mat.node_tree.nodes.get('Principled BSDF')
    for socket, value in {'Base Color': rgba, 'Roughness': roughness, 'Metallic': metal,
                          'Coat Weight': coat, 'Coat Roughness': 0.22,
                          'Emission Color': rgba, 'Emission Strength': glow}.items():
        shader.inputs[socket].default_value = value
    mat.diffuse_color = rgba
    return mat


def assign(obj, name, mat):
    obj.name = name
    if mat:
        obj.data.materials.append(mat)
    return obj


def bevel(obj, radius, segments=2, *, weighted=True):
    if radius:
        chamfer = obj.modifiers.new('Edge radius', 'BEVEL')
        chamfer.width = radius * MM
        chamfer.segments = segments
        chamfer.harden_normals = True
    if weighted:
        normals = obj.modifiers.new('Weighted surface normals', 'WEIGHTED_NORMAL')
        normals.keep_sharp = True
    return obj


def mesh(name, vertices, faces, mat, *, smooth=False):
    data = bpy.data.meshes.new(name)
    data.from_pydata([meters(p) for p in vertices], [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    for face in data.polygons:
        face.use_smooth = smooth
    return assign(obj, name, mat)


def box(name, size, pos, mat, radius=0, segments=2):
    bpy.ops.mesh.primitive_cube_add(size=1, location=meters(pos))
    obj = assign(bpy.context.object, name, mat)
    for v in obj.data.vertices:
        for axis in range(3):
            v.co[axis] *= size[axis] * MM
    return bevel(obj, radius, segments) if radius else obj


def outline(width, depth, radius, arc=5):
    radius = min(radius, width / 2 - 0.01, depth / 2 - 0.01)
    points = []
    for corner in range(4):
        signs = ((1, 1), (-1, 1), (-1, -1), (1, -1))[corner]
        cx, cy = signs[0] * (width / 2 - radius), signs[1] * (depth / 2 - radius)
        for step in range(arc + 1):
            a = (corner + step / arc) * math.pi / 2
            points.append((cx + radius * math.cos(a), cy + radius * math.sin(a)))
    return points


def round_box(name, size, pos, mat, corner, edge=0.4, *, axis='Z', arc=5):
    width, depth, height = size
    ring = outline(width, depth, corner, arc)
    n = len(ring)
    vertices = [(x, y, z) for z in (-height / 2, height / 2) for x, y in ring]
    faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    faces += [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    obj = mesh(name, vertices, faces, mat, smooth=True)
    obj.data.polygons[0].use_smooth = False
    obj.data.polygons[1].use_smooth = False
    obj.location = meters(pos)
    if axis == 'Y':
        obj.rotation_euler.x = math.pi / 2
    return bevel(obj, edge)


def cylinder(name, radius, depth, pos, mat, *, axis='Z', sides=24, edge=0.25):
    bpy.ops.mesh.primitive_cylinder_add(vertices=sides, radius=radius * MM, depth=depth * MM,
                                       location=meters(pos))
    obj = assign(bpy.context.object, name, mat)
    if axis == 'Y':
        obj.rotation_euler.x = math.pi / 2
    elif axis == 'X':
        obj.rotation_euler.y = math.pi / 2
    for face in obj.data.polygons:
        face.use_smooth = len(face.vertices) == 4
    return bevel(obj, edge) if edge else obj


def rod(name, start, end, radius, mat, *, sides=16, edge=0.25):
    a, b = Vector(start), Vector(end)
    obj = cylinder(name, radius, (b - a).length, (a + b) / 2, mat, sides=sides, edge=edge)
    obj.rotation_euler = (b - a).to_track_quat('Z', 'Y').to_euler()
    return obj


def lathe(name, profile, mat, sides=40):
    vertices = [(r * math.cos(math.tau * i / sides), r * math.sin(math.tau * i / sides), z)
                for r, z in profile for i in range(sides)]
    faces = [tuple(reversed(range(sides)))]
    for layer in range(len(profile) - 1):
        for i in range(sides):
            j = (i + 1) % sides
            a, b = layer * sides, (layer + 1) * sides
            faces.append((a + i, a + j, b + j, b + i))
    faces.append(tuple(range(len(vertices) - sides, len(vertices))))
    obj = mesh(name, vertices, faces, mat, smooth=True)
    obj.data.polygons[0].use_smooth = False
    obj.data.polygons[-1].use_smooth = False
    return obj


def apply_modifier(obj, modifier):
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=modifier.name)


def recess(body, cutter):
    # The delivered .blend keeps the cutters editable in a hidden collection.
    obj = body.modifiers.new(cutter.name, 'BOOLEAN')
    obj.operation = 'DIFFERENCE'
    obj.solver = 'EXACT'
    obj.object = cutter
    for normal in [m for m in body.modifiers if m.type == 'WEIGHTED_NORMAL']:
        body.modifiers.move(list(body.modifiers).index(normal), len(body.modifiers) - 1)
    cutters = bpy.data.collections.get('Cutters')
    if cutters is None:
        cutters = bpy.data.collections.new('Cutters')
        bpy.context.scene.collection.children.link(cutters)
        cutters.hide_render = True
    for collection in list(cutter.users_collection):
        collection.objects.unlink(cutter)
    cutters.objects.link(cutter)
    cutter.display_type = 'WIRE'
    cutter.hide_render = True
    cutter.hide_set(True)
    return obj


def socket(name, body, x, face_y, z, width, height, depth, shell, inner, *, corner=1, pin=None, inward=1):
    """Closed pocket with a reveal and tongue behind the rim. Rear faces use inward=-1."""
    cutter = round_box(name + ' pocket tool', (width, height, depth + 4),
                       (x, face_y + inward * (depth - 4) / 2, z), None, corner, 0, axis='Y', arc=3)
    recess(body, cutter)
    round_box(name + ' inner wall', (width - 0.15, height - 0.15, 0.85),
              (x, face_y + inward * (depth - 0.35), z), shell, corner, 0.08, axis='Y', arc=3)
    round_box(name + ' inset backing', (width - 0.65, height - 0.65, 0.32),
              (x, face_y + inward * (depth - 0.88), z), inner, max(0.3, corner - 0.3), 0.08, axis='Y', arc=3)
    if pin:
        box(name + ' tongue', (width * 0.56, depth * 0.69, max(0.38, height * 0.14)),
            (x, face_y + inward * depth * 0.61, z - height * 0.13), pin, 0.12)

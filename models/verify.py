"""Run in a separate Blender background session after building assets."""
import json
from pathlib import Path
import re
import struct
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree
import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / 'web' / 'assets' / 'models'
TOLERANCE = 0.00001  # 0.01 mm
HERO_KEYS = {'mac-mini-m4', 'mac-mini-2018', 'nighthawk-' 'ac1900',
             'xiaomi-be3600', 'iphone-15-pro', 'galaxy-' 's24-ultra'}
PHONE_KEYS = {'iphone-15-pro', 'galaxy-' 's24-ultra'}


def file_data(path):
    raw = path.read_bytes()
    assert struct.unpack_from('<4sII', raw) == (b'glTF', 2, len(raw))
    length, kind = struct.unpack_from('<I4s', raw, 12)
    assert kind == b'JSON'
    document = json.loads(raw[20:20 + length])
    size, kind = struct.unpack_from('<I4s', raw, 20 + length)
    assert kind == b'BIN\x00' and len(raw) == 28 + length + size
    return document, raw[28 + length:]


def exported_positions(document, binary):
    for primitive in document['meshes'][0]['primitives']:
        position = document['accessors'][primitive['attributes']['POSITION']]
        view = document['bufferViews'][position['bufferView']]
        assert position['type'] == 'VEC3' and position['componentType'] == 5126
        offset = view.get('byteOffset', 0) + position.get('byteOffset', 0)
        stride = view.get('byteStride', 12)
        for i in range(position['count']):
            x, y, z = struct.unpack_from('<fff', binary, offset + i * stride)
            yield Vector((x, -z, y))


def model_parts():
    deps = bpy.context.evaluated_depsgraph_get()
    cutters = bpy.data.collections.get('Cutters')
    for original in bpy.context.scene.objects:
        if original.type != 'MESH' or (cutters and original.name in cutters.objects):
            continue
        obj = original.evaluated_get(deps)
        vertices = [obj.matrix_world @ point.co for point in obj.data.vertices]
        yield original.name, obj.data, vertices


def scene_geometry(parts):
    vertices = []
    mats = {}
    triangles = 0
    for _, data, points in parts:
        vertices.extend(points)
        data.calc_loop_triangles()
        triangles += len(data.loop_triangles)
        for face in data.polygons:
            mat = data.materials[face.material_index]
            shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
            base = shader.inputs['Base Color']
            color = tuple(base.default_value)
            if base.is_linked:
                link = base.links[0].from_node
                if link.type == 'MIX':
                    # glTF imports COLOR_0 multiplied by the material factor.
                    factors = [s for s in link.inputs if s.type == 'RGBA' and not s.is_linked]
                    color = tuple(factors[0].default_value) if len(factors) == 1 else color
                elif link.type in {'VERTEX_COLOR', 'ATTRIBUTE'}:
                    color = (1, 1, 1, 1)
            mats[mat.name] = (*color, shader.inputs['Metallic'].default_value,
                              shader.inputs['Roughness'].default_value)
    return vertices, mats, triangles


def extremes(vertices):
    return np.min(vertices, axis=0), np.max(vertices, axis=0)


def check_contacts(parts):
    tolerance = 0.00017
    surfaces = [(name, vertices, *extremes(vertices),
                 BVHTree.FromPolygons(vertices, [p.vertices[:] for p in data.polygons]))
                for name, data, vertices in parts]
    remaining = set(range(1, len(surfaces)))
    group = [0]
    for i in group:
        _, vertices, low, high, tree = surfaces[i]
        for j in list(remaining):
            _, other, other_low, other_high, other_tree = surfaces[j]
            if np.any(high + tolerance < other_low) or np.any(other_high + tolerance < low):
                continue
            if (tree.overlap(other_tree)
                    or any(other_tree.find_nearest(v, tolerance)[0] is not None for v in vertices)
                    or any(tree.find_nearest(v, tolerance)[0] is not None for v in other)):
                group.append(j)
                remaining.remove(j)
    assert not remaining, 'Detached source parts: ' + ', '.join(surfaces[i][0] for i in sorted(remaining))


def nearest(measured, reference):
    tree = KDTree(len(reference))
    for i, vertex in enumerate(reference):
        tree.insert(vertex, i)
    tree.balance()
    return max(tree.find(v)[2] for v in measured)


def png_data(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    width, height = image.size
    assert width == height and 320 <= width <= 480 and image.channels == 4
    data = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(data)
    bpy.data.images.remove(image)
    pixels = data.reshape(height, width, 4)
    y, x = np.where(pixels[:, :, 3] > 0.05)
    margin = min(x.min(), width - 1 - x.max(), y.min(), height - 1 - y.max())
    coverage = max(np.ptp(x) + 1, np.ptp(y) + 1) / width
    assert margin >= 12 and 0.80 < coverage < 0.94 and pixels[:, :, 3].max() > 0.99
    return int(margin), round(float(coverage), 3)


def verify(key):
    glb = OUT / f'{key}.glb'
    png = OUT / f'{key}.png'
    source = HERE / f'{key}.blend'
    document, binary = file_data(glb)
    assert len(document['meshes']) == len(document['nodes']) == 1
    assert document['nodes'][0]['mesh'] == 0
    assert not {'matrix', 'rotation', 'translation', 'scale'} & document['nodes'][0].keys()
    assert not {'cameras', 'animations', 'images', 'textures', 'skins'} & document.keys()
    assert not document.get('extensionsRequired')
    assert not any('compression' in ext.lower() for ext in document.get('extensionsUsed', []))
    assert all('uri' not in buffer for buffer in document['buffers'])
    points = list(exported_positions(document, binary))

    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False)
    parts = list(model_parts())
    check_contacts(parts)
    vertices, expected_mats, expected_count = scene_geometry(parts)
    low, high = extremes(vertices)
    assert np.allclose([low[2], low[0] + high[0], low[1] + high[1]], 0, atol=TOLERANCE)
    triangle_budget = 28_000 if key in HERO_KEYS else 12_500 if key == 'focus-g' else 10_000
    assert 0 < expected_count <= triangle_budget, (key, expected_count, triangle_budget)
    error = max(nearest(points, vertices), nearest(vertices, points))
    assert error <= TOLERANCE, f'raw axis or geometry error: {error}'
    primitives = document['meshes'][0]['primitives']
    assert len(primitives) == len(expected_mats)
    for primitive in primitives:
        assert primitive.get('mode', 4) == 4 and 'NORMAL' in primitive['attributes']
    if key in PHONE_KEYS:
        wallpaper, = [p for p in primitives if 'wallpaper' in document['materials'][p['material']]['name']]
        colors = document['accessors'][wallpaper['attributes']['COLOR_0']]
        view = document['bufferViews'][colors['bufferView']]
        start = view.get('byteOffset', 0)
        assert len(set(binary[start:start + view['byteLength']])) > 16, 'Wallpaper colors were lost'
    assert sum(document['accessors'][p['indices']]['count'] for p in primitives) == expected_count * 3

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb))
    assert len(bpy.context.scene.objects) == 1
    imported, mats, triangles = scene_geometry(model_parts())
    roundtrip_error = max(nearest(imported, vertices), nearest(vertices, imported))
    assert roundtrip_error <= TOLERANCE, f'import geometry error: {roundtrip_error}'
    assert triangles == expected_count
    assert mats.keys() == expected_mats.keys()
    for name, values in mats.items():
        assert np.allclose(values, expected_mats[name], atol=0.00001), name
    assert np.allclose(extremes(imported), (low, high), atol=TOLERANCE)
    margin, coverage = png_data(png)
    print('QA', json.dumps({'asset': key, 'size_mm': [round(float(i) * 1000, 1) for i in high - low],
                           'triangles': triangles, 'primitives': len(primitives),
                           'glb_bytes': glb.stat().st_size, 'png_bytes': png.stat().st_size,
                           'png_margin_px': margin, 'png_frame_ratio': coverage,
                           'roundtrip_error_mm': round(roundtrip_error * 1000, 6)}, ensure_ascii=False), flush=True)


def main():
    demo = (HERE.parent / 'lan' / 'demo.py').read_text(encoding='utf-8')
    keys = set(re.findall(r'photo="([^\"]+)"', demo)) | {'server', 'relay', 'unknown', 'thinkpad-t460', 'macbook-m1'}
    selection = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    manifest = json.loads((OUT / 'manifest.json').read_text(encoding='utf-8'))
    if not selection:
        selection = sorted(keys | HERO_KEYS)
    for key in selection:
        assert key in keys | HERO_KEYS
        assert key in manifest['glbs'] and key in manifest['pngs'], key
        verify(key)


if __name__ == '__main__':
    main()

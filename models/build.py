"""Build the editable sources, object-only GLBs and alpha PNGs with Blender."""
import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from devices import DEVICE_BUILDERS, palette
from other_devices import ADDITIONAL
from asus_devices import ASUS_BUILDERS, ASUS_HERO_VIEWS
from macbook_m1 import MACBOOK_BUILDERS, MACBOOK_HERO_VIEWS
from xiaomi_be3600 import KEY as BE3600_KEY, VIEW as BE3600_VIEW, xiaomi_be3600

DEVICE_BUILDERS = DEVICE_BUILDERS | ADDITIONAL | ASUS_BUILDERS | MACBOOK_BUILDERS | {BE3600_KEY: xiaomi_be3600}
HERO_VIEWS = {
    'nighthawk-' 'ac1900': (0.55, -0.86, 0.46),
    BE3600_KEY: BE3600_VIEW,
    'iphone-15-pro': (-0.32, 0.96, 0.25),
    'galaxy-' 's24-ultra': (-0.30, -0.96, 0.24),
    'mac-mini-m4': (0.52, -0.86, 0.255),
    'mac-mini-2018': (0.53, -0.84, 0.39),
    'focus-g': (-0.68, -0.72, 0.36),
    'server': (0.58, -0.80, 0.44),
    'relay': (0.60, -0.78, 0.42),
    'unknown': (0.58, -0.78, 0.50),
    'homepod-mini': (0.54, -0.80, 0.56),
    'qnap-ts-251': (0.56, -0.82, 0.42),
    'unifi-ac': (0.50, -0.76, 0.68),
    'tapo-c100': (0.42, -0.90, 0.28),
} | ASUS_HERO_VIEWS | MACBOOK_HERO_VIEWS

OUT = HERE.parent / 'web' / 'assets' / 'models'
FRONT = Vector((0.62, -0.78, 0.58)).normalized()


def points(objects):
    deps = bpy.context.evaluated_depsgraph_get()
    for source in objects:
        obj = source.evaluated_get(deps)
        yield from (obj.matrix_world @ v.co for v in obj.data.vertices)


def bounds(vertices):
    vertices = list(vertices)
    return tuple(Vector([fn(v[i] for v in vertices) for i in range(3)]) for fn in (min, max))


def center_model(objects):
    low, high = bounds(points(objects))
    shift = Vector((-(low.x + high.x) / 2, -(low.y + high.y) / 2, -low.z))
    for obj in bpy.context.scene.objects:
        obj.location += shift
    bpy.context.view_layer.update()


def aimed(obj, target):
    obj.rotation_euler = (target - obj.location).to_track_quat('-Z', 'Y').to_euler()


def studio(objects, direction=FRONT, *, fill=0.34):
    scene = bpy.context.scene
    studio_collection = bpy.data.collections.new('Studio · camera and area lights')
    scene.collection.children.link(studio_collection)
    vertices = list(points(objects))
    low, high = bounds(vertices)
    target = (low + high) / 2
    size = max(high - low)
    camera = bpy.data.objects.new('Product camera', bpy.data.cameras.new('Product camera'))
    studio_collection.objects.link(camera)
    camera.location = target + direction * size * 4.8
    aimed(camera, target)
    camera.data.type = 'ORTHO'
    camera.data.clip_start = 0.005
    scene.camera = camera
    inverse = camera.rotation_euler.to_matrix().transposed()
    lower, upper = bounds(inverse @ (v - target) for v in vertices)
    pixel_center = (lower + upper) / 2
    pixel_center.z = 0
    camera.location += camera.rotation_euler.to_matrix() @ pixel_center
    camera.data.ortho_scale = max((upper - lower)[:2]) * 1.14

    def light(name, offset, strength, color, width, height):
        data = bpy.data.lights.new(name, 'AREA')
        data.shape = 'RECTANGLE'
        data.size = width * size
        data.size_y = height * size
        data.energy = strength * size ** 2
        data.color = color
        obj = bpy.data.objects.new(name, data)
        studio_collection.objects.link(obj)
        obj.location = target + Vector(offset) * size
        aimed(obj, target)

    side = 1 if direction.y < 0 else -1
    light('Key · large softbox', (-1.4, -1.65 * side, 2.2), 156, (1.0, 0.92, 0.82), 2.1, 1.5)
    light('Fill · diffuse', (1.65, -1.45 * side, 0.85), 156 * fill, (0.81, 0.90, 1.0), 1.5, 1.8)
    light('Rim · stripbox', (0.15, 1.6 * side, 1.7), 112, (0.82, 0.92, 1.0), 1.6, 0.62)
    scene.world = bpy.data.worlds.new('Neutral studio ambient')
    if scene.world.node_tree is None:
        scene.world.use_nodes = True
    scene.world.node_tree.nodes.get('Background').inputs[0].default_value = (0.49, 0.54, 0.61, 1)
    scene.world.node_tree.nodes.get('Background').inputs[1].default_value = 0.43
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 20
    scene.cycles.use_denoising = True
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = min(6, scene.render.threads)
    scene.render.resolution_x = scene.render.resolution_y = 448
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.film_transparent = True
    scene.view_settings.view_transform = 'AgX'
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.length_unit = 'MILLIMETERS'
    return studio_collection


def export(key, objects):
    # Join only evaluated copies so each material becomes one glTF primitive.
    bpy.ops.object.select_all(action='DESELECT')
    deps = bpy.context.evaluated_depsgraph_get()
    copies = []
    for obj in objects:
        evaluated = obj.evaluated_get(deps)
        data = bpy.data.meshes.new_from_object(evaluated, depsgraph=deps)
        data.transform(obj.matrix_world)
        copies.append(bpy.data.objects.new(key, data))
    for obj in copies:
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
    bpy.context.view_layer.objects.active = copies[0]
    bpy.ops.object.join()
    product = bpy.context.object
    product.name = key
    product.data.name = key
    bpy.ops.export_scene.gltf(filepath=str(OUT / f'{key}.glb'), export_format='GLB',
                              use_selection=True, export_yup=True, export_texcoords=False,
                              export_vertex_color='MATERIAL', export_all_vertex_colors=False,
                              export_active_vertex_color_when_no_material=False,
                              export_cameras=False, export_lights=False, export_animations=False)
    bpy.data.objects.remove(product, do_unlink=True)


def render(path):
    bpy.context.scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def build(key, write_png):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version = 0
    DEVICE_BUILDERS[key](palette())
    cutters = bpy.data.collections.get('Cutters')
    objects = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH'
               and (cutters is None or obj.name not in cutters.objects)]
    bpy.context.view_layer.update()
    center_model(objects)
    if key in HERO_VIEWS:
        studio(objects, Vector(HERO_VIEWS[key]).normalized(), fill=0.40)
        scene = bpy.context.scene
        scene.cycles.samples = 40
        scene.render.resolution_x = scene.render.resolution_y = 480
    else:
        studio(objects)
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.scene.render.filepath = '//../web/assets/models/' + key + '.png'
    bpy.ops.wm.save_as_mainfile(filepath=str(HERE / f'{key}.blend'), compress=True)
    export(key, objects)
    if write_png:
        render(OUT / f'{key}.png')


def write_manifest():
    assets = {f'{ext}s': sorted(path.stem for path in OUT.glob(f'*.{ext}') if path.is_file())
              for ext in ('glb', 'png')}
    (OUT / 'manifest.json').write_text(json.dumps(assets, indent=2) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('keys', nargs='*', choices=None, help='Omit to build every device')
    parser.add_argument('--glb-only', action='store_true', help='Skip PNG rendering')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    OUT.mkdir(parents=True, exist_ok=True)
    for key in args.keys or DEVICE_BUILDERS:
        if key not in DEVICE_BUILDERS:
            parser.error(f'Unknown device: {key}')
        build(key, not args.glb_only)
    write_manifest()


if __name__ == '__main__':
    main()

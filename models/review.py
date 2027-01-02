"""Render local QA comparisons into a new .review-* folder under models/."""
from pathlib import Path
import sys
from tempfile import mkdtemp

import bpy
from mathutils import Vector
import numpy as np

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import HERE, OUT, render, studio

HERO_VIEWS = {
    'nighthawk-' 'ac1900': ((.88,-.52,.28), (.40,.96,.25)),
    'iphone-15-pro': ((-.30,-.96,.18), (-.34,.94,-.30)),
    'galaxy-' 's24-ultra': ((.22,-.97,.15), (.33,.92,-.38)),
    'mac-mini-m4': ((.25,-.96,.11), (.34,.94,.18)),
    'mac-mini-2018': ((.32,-.95,.15), (.26,.96,.19)),
    'asus-tianxuan-5-pro': ((0.0, -0.96, 0.28), (-0.52, 0.80, 0.38)),
    'asus-vivobook-2in1': ((0.0, -0.96, 0.26), (0.62, 0.72, 0.34)),
}


def sheet(paths, filename, size, cols, *, alternate_background=True):
    rows = (len(paths) + cols - 1) // cols
    data = np.ones((rows * size, cols * size, 4), dtype=np.float32)
    for i, path in enumerate(paths):
        row, col = divmod(i, cols)
        image = bpy.data.images.load(str(path), check_existing=False)
        image.scale(size, size)
        samples = np.empty(size * size * 4, dtype=np.float32)
        image.pixels.foreach_get(samples)
        bpy.data.images.remove(image)
        pixels = samples.reshape(size, size, 4)
        color, alpha = pixels[:, :, :3], pixels[:, :, 3:4]
        bottom = (rows - row - 1) * size
        dark = alternate_background and (row + col) % 2
        bg = np.array((0.13, 0.16, 0.21) if dark else (0.93, 0.94, 0.96))
        data[bottom:bottom + size, col * size:(col + 1) * size, :3] = color * alpha + bg * (1 - alpha)
    image = bpy.data.images.new(filename.stem, width=cols * size, height=rows * size, alpha=True)
    image.pixels.foreach_set(data.ravel())
    image.filepath_raw = str(filename)
    image.file_format = 'PNG'
    image.save()
    bpy.data.images.remove(image)


def alternate(key, directory, label, *, fill=None, direction=None, resolution=448):
    bpy.ops.wm.open_mainfile(filepath=str(HERE / f'{key}.blend'), load_ui=False)
    if direction is not None:
        old = bpy.data.collections.get('Studio · camera and area lights')
        for obj in list(old.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(old)
        cutters = bpy.data.collections.get('Cutters')
        objects = [o for o in bpy.context.scene.objects if o.type == 'MESH'
                   and (cutters is None or o.name not in cutters.objects)]
        studio(objects, Vector(direction).normalized(), fill=0.40)
    if fill is not None:
        saved_fill = 0.40 if key in HERO_VIEWS else 0.34
        bpy.data.lights['Fill · diffuse'].energy *= fill / saved_fill
    scene = bpy.context.scene
    scene.cycles.samples = 24
    scene.render.resolution_x = scene.render.resolution_y = resolution
    scene.render.resolution_percentage = 100
    path = directory / f'{key}-{label}.png'
    render(path)
    return path


def main():
    directory = Path(mkdtemp(prefix='.review-', dir=HERE))
    print(f'QA directory {directory}', flush=True)
    keys = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else list(HERO_VIEWS)
    thumbnails = [OUT / f'{key}.png' for key in keys]
    sheet(thumbnails, directory / 'thumbs-100.png', 100, len(keys))
    sheet(thumbnails, directory / 'thumbs-160.png', 160, len(keys))
    angles = []
    for key in keys:
        for label, direction in zip(('front-oblique', 'rear-oblique'), HERO_VIEWS[key]):
            angles.append(alternate(key, directory, label, direction=direction, resolution=640))
    sheet(angles, directory / 'front-and-rear.png', 270, 2)
    comparisons = []
    for key in keys:
        if key in {'nighthawk-' 'ac1900', 'iphone-15-pro'}:
            for label, fill in (('low-fill', 0.25), ('mid-fill', 0.40), ('high-fill', 0.56)):
                comparisons.append(alternate(key, directory, label, fill=fill, resolution=320))
    if comparisons:
        sheet(comparisons, directory / 'fill-comparison.png', 186, 3, alternate_background=False)


if __name__ == '__main__':
    main()

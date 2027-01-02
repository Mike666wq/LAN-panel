"""Xiaomi BE3600, measured in millimetres. Blender front is -Y and up is +Z."""
import math

import bpy

from detail_geometry import frame, perforate, skin
from geometry import (MM, box, cylinder, material, mesh, recess, round_box,
                      socket)

KEY = 'xiaomi-be3600'
VIEW = (0.29, -0.95, 0.16)
WIDTH = 209.98
FRONT_Y = -20.40
REAR_Y = 20.49
BODY_BOTTOM = 2.40
BODY_TOP = 111.00
ANTENNA_TOP = 219.83
ANTENNA_WIDTH = 22.30
ANTENNA_PITCH = 59.30
REAR_RAKE = 0.139


def finishes():
    # Calibrated albedos stay clear of blowout in both light and dark spatial themes.
    return {
        'face': material('BE3600 · satin silver-white face', 'D0D5DA', .38),
        'shell': material('BE3600 · warm cool-white moulded shell', 'C3C8CE', .45),
        'blade': material('BE3600 · matte silver-grey antenna', 'B3B9C1', .45),
        'rib': material('BE3600 · antenna flute crest', 'D8DCE1', .37),
        'mark': material('BE3600 · slate grey printed mark', '697078', .48),
        'seam': material('BE3600 · shadowed parting seam', '555C65', .62),
        'badge': material('BE3600 · raised relief badge', 'E5E8EC', .39),
        'rubber': material('BE3600 · dark rubber footing', '2F343B', .78),
        'light': material('BE3600 · cyan light guide', '0FBCD1', .26, glow=1.35),
        'dark': material('BE3600 · dark connector and vent interior', '22272E', .66),
        'metal': material('BE3600 · nickel connector shield', '999FA6', .32, .80),
        'pin': material('BE3600 · plated connector contact', 'B89858', .30, .78),
    }


def printed_text(name, text, size, position, mat, *, rear=False, angle=0):
    """Turn Blender's built-in font into thin, self-contained surface geometry."""
    font = bpy.data.curves.new(name, 'FONT')
    font.body = text
    font.resolution_u = 4
    source = bpy.data.objects.new(name, font)
    bpy.context.collection.objects.link(source)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = source.evaluated_get(depsgraph)
    data = evaluated.to_mesh()
    low_x = min(v.co.x for v in data.vertices)
    high_x = max(v.co.x for v in data.vertices)
    low_y = min(v.co.y for v in data.vertices)
    high_y = max(v.co.y for v in data.vertices)
    x, y, z = position
    cosine, sine = math.cos(angle), math.sin(angle)
    direction = -1 if rear else 1
    vertices = []
    for vertex in data.vertices:
        u = ((vertex.co.x - low_x) / (high_x - low_x) - .5) * size[0]
        v = ((vertex.co.y - low_y) / (high_y - low_y) - .5) * size[1]
        vertices.append((x + direction * (u * cosine - v * sine), y,
                         z + u * sine + v * cosine))
    faces = [tuple(face.vertices) for face in data.polygons]
    evaluated.to_mesh_clear()
    bpy.data.objects.remove(source, do_unlink=True)
    bpy.data.curves.remove(font)
    return mesh(name, vertices, faces, mat)


def face_and_footing(mats):
    height = BODY_TOP - BODY_BOTTOM
    center = (BODY_TOP + BODY_BOTTOM) / 2
    skin('Front cover · rounded satin face', [
        (WIDTH - .65, height - .65, 4.2, 0, center, -4.1),
        (WIDTH, height, 4.5, 0, center, -3.0),
        (WIDTH, height, 4.5, 0, center, 17.4),
        (WIDTH - .30, height - .30, 4.35, 0, center, 18.95),
        (WIDTH - 1.14, height - 1.14, 3.93, 0, center, 20.03),
        (WIDTH - 2.45, height - 2.45, 3.28, 0, center, -FRONT_Y),
    ], mats['face'], arc=5, smooth=True)
    # Slightly proud perimeter shadow reveal separates front satin fascia from rear shell.
    round_box('Cover joint · fine casing reveal', (207.8, 106.8, 2.0),
              (0, 4.55, center), mats['seam'], 4.0, .12, axis='Y')
    round_box('Recessed lower plinth', (202.4, 35.6, 2.0),
              (0, -.20, 2.05), mats['rubber'], 3.6, .24)
    for side, x in (('Left', -76), ('Right', 76)):
        round_box(f'{side} low rubber foot', (39, 30, 1.55),
                  (x, -.2, .77), mats['rubber'], 3.0, .20)
    printed_text('Front xiaomi wordmark', 'xiaomi', (34.5, 5.55), (0, FRONT_Y - .04, 57.5), mats['mark'])
    # Subtle dark recessed pill around the authentic single centered cyan slit so it reads at diorama scale.
    round_box('Status light bezel', (8.8, 2.15, .36),
              (0, FRONT_Y + .06, 30.35), mats['dark'], .95, .09, axis='Y', arc=4)
    round_box('Status light · cyan slit', (7.2, 1.32, .24),
              (0, FRONT_Y - .02, 30.35), mats['light'], .55, .06, axis='Y', arc=4)


def antenna_flutes(name, x, y, mat):
    # Sharper flute crest catches raking light cleanly across all four blades.
    section = ((-.52, .12), (-.52, -.05), (-.26, -.36), (.22, -.40), (.52, -.08), (.52, .12))
    z_low, z_high = BODY_TOP + .9, ANTENNA_TOP - 1.85
    vertices, faces = [], []
    for rib in range(-6, 7):
        offset = len(vertices)
        n = len(section)
        for z, relief in ((z_low, .22), (z_low + .75, 1), (z_high - .75, 1), (z_high, .22)):
            vertices.extend((x + rib * 1.54 + u, y + v * relief, z) for u, v in section)
        faces.append(tuple(offset + i for i in reversed(range(n))))
        for layer in range(3):
            for i in range(n):
                a = offset + layer * n + i
                b = offset + layer * n + (i + 1) % n
                faces.append((a, b, b + n, a + n))
        faces.append(tuple(offset + 3 * n + i for i in range(n)))
    mesh(name, vertices, faces, mat)


def antennas(mats):
    face_y = 4.65
    lower = 104.6
    for number in range(1, 5):
        x = (number - 2.5) * ANTENNA_PITCH
        label = f'Antenna {number}'
        cylinder(label + ' · recessed pivot bushing', 4.3, 23.4,
                 (x, face_y + 3.15, 106.45), mats['seam'], axis='X', sides=20, edge=.18)
        for sign in (-1, 1):
            cylinder(label + ' · pivot cap', 3.15, .8,
                     (x + sign * 11.6, face_y + 3.15, 106.45), mats['shell'], axis='X', sides=16, edge=.12)
        height = ANTENNA_TOP - lower
        round_box(label + ' · flat blade', (ANTENNA_WIDTH, height, 6.4),
                  (x, face_y + 3.15, lower + height / 2), mats['blade'], 1.35, .48, axis='Y', arc=4)
        antenna_flutes(label + ' · front longitudinal flutes', x, face_y, mats['rib'])
        if number == 4:
            # High-legibility Wi-Fi 7 vertical mark with subtle shadowed backing rail.
            round_box(label + ' · Wi-Fi backing plate', (15.0, 56.5, .24),
                      (x, face_y - .31, 161.5), mats['blade'], 1.6, .08, axis='Y', arc=4)
            printed_text(label + ' · raised Wi-Fi lettering', 'Wi-Fi', (53.5, 12.7),
                         (x, face_y - .46, 161.5), mats['badge'], angle=math.pi / 2)
            round_box(label + ' · 7 relief tile', (14.6, 16.4, .44), (x, face_y - .26, 192.7),
                      mats['badge'], 2.1, .12, axis='Y', arc=4)
            printed_text(label + ' · 7 badge inset', '7', (8.4, 8.8),
                         (x, face_y - .50, 192.7), mats['mark'], angle=math.pi / 2)


def port_bank(mats):
    bay_y = REAR_Y - 3.10
    rear_base = round_box('Rear I/O · recessed jack carrier', (134, 26.8, 7.2),
                          (0, bay_y - 3.6, 18.3), mats['shell'], 2.1, .25, axis='Y')
    shield = round_box('Shared Ethernet shield', (68.3, 14.0, .76),
                       (-.15, bay_y - .01, 19.2), mats['metal'], .9, .14, axis='Y', arc=4)
    for index, x in enumerate((24.75, 8.15, -8.45, -25.05), start=1):
        name = f'RJ45 {index}' + (' · 2.5G' if index == 4 else ' · gigabit')
        socket(name, rear_base, x, bay_y, 19.3, 13.4, 10.4, 5.8,
               mats['dark'], mats['dark'], corner=.75, pin=mats['seam'], inward=-1)
        tool = bpy.data.objects[name + ' pocket tool']
        recess(shield, tool)
        for contact in range(8):
            box(name + ' · contact', (.46, 2.5, .24),
                (x + (contact - 3.5) * .91, bay_y - 3.7, 18.737), mats['pin'])
        printed_text(name + ' number', str(index), (1.7, 2.0),
                     (x, bay_y + .06, 10.3), mats['mark'], rear=True)
    printed_text('Rear 2.5G designation', '2.5G', (8.2, 2.0),
                 (-25.05, bay_y + .06, 27.6), mats['mark'], rear=True)

    for name, x, radius, depth in (('DC power', 56.5, 3.3, 4.7), ('Reset', 44.0, .90, 1.8),
                                    ('Mesh', -55.0, 4.05, 2.3)):
        cutter = cylinder(name + ' · circular pocket tool', radius, depth + 2,
                          (x, bay_y + 1 - depth / 2, 19.3), None, axis='Y', sides=20, edge=0)
        recess(rear_base, cutter)
        cylinder(name + ' · inset well', radius - .06, .62,
                 (x, bay_y - depth + .27, 19.3), mats['dark'], axis='Y', sides=20, edge=.10)
        label_w = 10.5 if name == 'DC power' else 8.8
        printed_text(name + ' label', name.split()[0].upper(), (label_w, 1.9),
                     (x, bay_y + .06, 10.1), mats['mark'], rear=True)
    cylinder('DC barrel centre pin', .62, 2.4, (56.5, bay_y - 3.10, 19.3),
             mats['metal'], axis='Y', sides=12, edge=.10)
    cylinder('Mesh button', 3.40, 1.75, (-55, bay_y - 1.04, 19.3),
             mats['shell'], axis='Y', sides=20, edge=.14)
    return rear_base


def rake_rear(obj, shell):
    """Tilt the rear wall toward the front at the top while fixing its cover joint."""
    world = obj.matrix_world
    inverse = world.inverted()
    for vertex in obj.data.vertices:
        point = world @ vertex.co
        depth = point.y / MM
        z = point.z / MM
        influence = max(0, min(1, (depth - 5.05) / (REAR_Y - 5.05))) if obj == shell else 1
        point.y -= REAR_RAKE * max(0, z - 4.80) * influence * MM
        vertex.co = inverse @ point
    obj.data.update()


def rear_shell(mats):
    original = set(bpy.context.scene.objects)
    center = (BODY_TOP + BODY_BOTTOM) / 2
    cover = skin('Rear housing · tapered side walls', [
        (206.6, 105.6, 4.0, 0, center, -REAR_Y),
        (208.4, 107.6, 4.6, 0, center, -19.4),
        (209.3, 108.30, 4.65, 0, center, -17.65),
        (208.0, 107.0, 4.4, 0, center, -5.05),
    ], mats['shell'], arc=5, smooth=True)
    # Cut the rear vent cavity so dark shadow backing sits cleanly behind the perforated grille,
    # and cut a deeper pocket behind rear_base so all 4 RJ45 sockets (5.8 mm), DC barrel (4.7 mm),
    # Reset, and Mesh wells stay completely unobstructed by the rear shell after rake_rear().
    recess(cover, box('Rear vent field · cavity tool', (197.4, 7.6, 98.4),
                      (0, REAR_Y + .3, 55.0), None))
    recess(cover, round_box('Rear port well · shell pocket tool', (131.6, 26.2, 10.6),
                            (0, REAR_Y - 4.30, 18.3), None, 2.0, 0, axis='Y', arc=4))
    frame('Rear vent field · perimeter lip', 199, 100, 1.35, 1.05,
          (0, 55.0, REAR_Y), .48, mats['shell'], arc=3).rotation_euler.z = math.pi
    screen_y = REAR_Y - .18
    upper = perforate('Rear vents · perforated upper grille', (197.66, 72.20), (39, 17),
                      (0, 68.07, screen_y), mats['shell'], openness=.50, skew=.20)
    upper.rotation_euler.z = math.pi
    for side, x in (('left', -81.95), ('right', 81.95)):
        wing = perforate(f'Rear vents · {side} perforated wing', (33.76, 26.26), (7, 6),
                         (-x, 18.84, screen_y), mats['shell'], openness=.50, skew=.20)
        wing.rotation_euler.z = math.pi
    backing = box('Rear vents · shadow backing', (197.3, 1.15, 98.12),
                  (0, REAR_Y - 3.04, 55.0), mats['dark'])
    rear_base = port_bank(mats)
    opening = round_box('Rear port well · backing relief tool', (132.2, 27.4, 4.8),
                        (0, REAR_Y - 2.9, 18.3), None, 2.3, 0, axis='Y', arc=4)
    recess(backing, opening)
    frame('Rear port well · bevelled reveal', 133.5, 27.65, 2.5, 1.55,
          (0, 18.30, REAR_Y - .055), 3.75, mats['shell'], arc=4).rotation_euler.z = math.pi
    box('Lower edge · I/O well sill', (134.4, 6.0, 1.6), (0, 16.9, 4.8), mats['shell'], .35)
    bpy.context.view_layer.update()
    for obj in set(bpy.context.scene.objects) - original:
        rake_rear(obj, cover)
    rear_base['layout_reference'] = 'Xiaomi international product image, viewed from the rear'


def xiaomi_be3600(_palette=None):
    mats = finishes()
    face_and_footing(mats)
    antennas(mats)
    rear_shell(mats)


def build_asset():
    """Build only this device using the shared renderer and exporter."""
    from build import DEVICE_BUILDERS, HERO_VIEWS, build

    DEVICE_BUILDERS[KEY] = xiaomi_be3600
    HERO_VIEWS[KEY] = VIEW
    build(KEY, write_png=True)

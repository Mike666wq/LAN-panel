"""Geometry shared by the five product-specific models. Dimensions are in mm."""
import math

import bpy
from mathutils import Vector

from geometry import bevel, box, cylinder, linear, material, mesh, meters, outline, recess, round_box


def hull(name, rings, mat, edge=0, *, smooth=False):
    n = len(rings[0])
    faces = [tuple(reversed(range(n)))]
    for level in range(len(rings) - 1):
        a, b = level * n, (level + 1) * n
        faces.extend((a + i, a + (i + 1) % n, b + (i + 1) % n, b + i) for i in range(n))
    faces.append(tuple(range((len(rings) - 1) * n, len(rings) * n)))
    obj = mesh(name, sum((list(ring) for ring in rings), []), faces, mat, smooth=smooth)
    obj.data.polygons[0].use_smooth = False
    obj.data.polygons[-1].use_smooth = False
    return bevel(obj, edge, 2) if edge else obj


def polygon_prism(name, coords, low, high, mat, edge=0):
    return hull(name, [[(x, y, z) for x, y in coords] for z in (low, high)], mat, edge)


def surface_frame(side):
    # Local X reads to the right, Y reads up, Z points away from the surface.
    return {'front': ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
            'rear': ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
            'top': ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
            'bottom': ((1, 0, 0), (0, -1, 0), (0, 0, -1))}[side]


def on_surface(obj, center, side):
    from mathutils import Matrix
    axes = surface_frame(side)
    obj.rotation_euler = Matrix(axes).transposed().to_euler()
    obj.location = meters(center)
    return obj


def inset(name, body, center, side, width, height, depth, mats, *, kind='usb', corner=0.8):
    """Cut a real pocket, with an embedded liner and optional independent contacts."""
    out = Vector(surface_frame(side)[2])
    up = Vector(surface_frame(side)[1])
    right = Vector(surface_frame(side)[0])
    center = Vector(center)
    trim, black, tongue, gold = mats
    cutter = round_box(name + ' pocket tool', (width, height, depth + 2), (0, 0, 0),
                       None, corner, 0, arc=4)
    recess(body, on_surface(cutter, center + out * (1 - depth / 2), side))

    def insert(label, w, h, thick, distance, mat, r, position=None):
        obj = round_box(name + ' ' + label, (w, h, thick), (0, 0, 0), mat,
                        r, min(0.15, thick * 0.23), arc=3)
        return on_surface(obj, (center if position is None else position) - out * distance, side)

    insert('seated port shell', width + 0.09, height + 0.09, 0.93, depth - 0.13, trim, corner)
    insert('deep black liner', width - 0.55, height - 0.50, 0.28, depth - 0.63, black, corner * 0.83)
    if kind in ('usb', 'vertical', 'rj45'):
        horizontal = kind != 'vertical'
        position = center - up * height * 0.15 if horizontal else center
        bar = (width * 0.74, max(height * 0.16, 0.38)) if horizontal else (width * 0.26, height * 0.73)
        insert('contact carrier', *bar, depth * 0.73, depth * 0.54, tongue, 0.32, position)
    if kind == 'rj45':
        for i in range(7):
            x = center + right * ((i - 3) * width * 0.087) + up * height * 0.02
            insert('gold leaf', width * 0.034, 0.38, depth * 0.60, depth * 0.6, gold, 0.13, x)
    if kind == 'power':
        for i in (-1, 1):
            pin_at = center + right * i * width * 0.19 - out * depth * 0.63
            on_surface(cylinder(name + ' AC pin', height * 0.10, depth * 0.62, (0, 0, 0), trim,
                                sides=16, edge=0.12), pin_at, side)


def round_inset(name, body, center, side, radius, depth, dark, trim):
    out = Vector(surface_frame(side)[2])
    pos = Vector(center)
    tool = cylinder(name + ' bore tool', radius, depth + 2, (0, 0, 0), None, sides=24, edge=0)
    recess(body, on_surface(tool, pos + out * (1 - depth / 2), side))
    for r, thickness, at, mat in ((radius + 0.05, 1.1, depth - 0.15, trim),
                                  (radius - 0.26, 0.44, depth - 0.78, dark)):
        obj = cylinder(name + ' machined seat', r, thickness, (0, 0, 0), mat, sides=24, edge=0.08)
        on_surface(obj, pos - out * at, side)


def stamp(name, text, size, center, side, mat, *, pitch=0):
    font = bpy.data.curves.new(name, 'FONT')
    font.body, font.align_x, font.align_y = text, 'CENTER', 'CENTER'
    font.size = size * 0.001
    font.resolution_u = 3
    font.extrude = 0.000045
    obj = bpy.data.objects.new(name, font)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    on_surface(obj, center, side)
    obj.rotation_euler.x += pitch
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.convert(target='MESH')
    return bpy.context.object


def emblem(center, side, width, mat):
    # Hand-authored outline for the device's polished maker mark.
    contour = [(-.45, .12), (-.45, .24), (-.37, .35), (-.24, .39), (-.07, .34),
               (.03, .36), (.16, .39), (.31, .34), (.39, .27), (.31, .21), (.27, .13),
               (.28, .04), (.34, -.04), (.44, -.09), (.38, -.22), (.28, -.36),
               (.17, -.41), (.04, -.37), (-.05, -.35), (-.18, -.40), (-.28, -.38),
               (-.38, -.25), (-.44, -.10), (-.47, .02)]
    leaf = [(-.01, .40), (.01, .50), (.09, .59), (.24, .64), (.22, .55), (.15, .46), (.06, .41)]
    for name, source in (('Maker inlay', contour), ('Maker inlay leaf', leaf)):
        points = []
        for i, a in enumerate(source):
            p0, p1, p2, p3 = (Vector(source[(i + delta) % len(source)]) for delta in (-1, 0, 1, 2))
            for j in range(3):
                t = j / 3
                p = .5 * (2*p1 + (p2-p0)*t + (2*p0-5*p1+4*p2-p3)*t*t
                          + (3*p1-p0-3*p2+p3)*t*t*t)
                points.append((p.x * width, p.y * width))
        if sum(x * points[(i+1) % len(points)][1] - y * points[(i+1) % len(points)][0]
               for i, (x, y) in enumerate(points)) < 0:
            points.reverse()
        on_surface(polygon_prism(name, points, -0.06, 0.035, mat), center, side)


def optical_stack(name, x, y, z, radius, height, rim, grip, black, glass, pupil, *, tele=False):
    """Raised external ring, black recess and multi-surface optical element facing +Y."""
    from geometry import lathe
    def layer(suffix, profile, mat, *, annular=False):
        label = name + ' · ' + suffix
        sides = 28
        if annular:
            vertices = [(r*radius*math.cos(math.tau*i/sides), r*radius*math.sin(math.tau*i/sides), d*height)
                        for r,d in profile for i in range(sides)]
            faces = []
            for j in range(len(profile)):
                a, b = j*sides, ((j+1) % len(profile))*sides
                faces.extend((a+i,a+(i+1)%sides,b+(i+1)%sides,b+i) for i in range(sides))
            obj = mesh(label, vertices, faces, mat, smooth=True)
        else:
            obj = lathe(label, [(r*radius,d*height) for r,d in profile], mat, sides=sides)
        return on_surface(obj, (x,y,z), 'rear')
    layer('machined open rim', [(.87,-.09),(1,.15),(1,.60),(.98,.83),(.91,.97),(.86,.87),(.84,.25),(.80,-.08)],
          rim, annular=True)
    layer('black compression seal', [(.90,.59),(.89,.80),(.84,.90),(.78,.82),(.76,.63),(.80,.56)],
          grip, annular=True)
    layer('recessed optical barrel', [(.79,.48),(.79,.80),(.72,.77),(.62,.60),(.58,.49)],
          black, annular=True)
    layer('convex coated lens', [(.70,.48),(.69,.60),(.63,.69),(.49,.76),(.29,.79),(.04,.798)], glass)
    if tele:
        shape = round_box(name + ' · periscope pupil', (radius*.86, radius*.65, .16), (0,0,0), pupil,
                          radius*.10, .028, arc=4)
        on_surface(shape, (x, y + height*.80, z), 'rear')
    else:
        layer('inner optical aperture', [(.35,.746),(.33,.796),(.20,.810),(.045,.815)], pupil)


def display(name, width, height, radius, center, galaxy):
    """An original, vertex-colored wallpaper in the glass opening. No image dependency."""
    from mathutils.geometry import delaunay_2d_cdt

    ring = outline(width, height, radius, 12)
    samples = [Vector(xy) for xy in ring]
    for row in range(1, 49):
        for col in range(1, 27):
            x, y = width*(col/27-.5), height*(row/49-.5)
            dx = max(0, abs(x)-width/2+radius)
            dy = max(0, abs(y)-height/2+radius)
            if dx*dx + dy*dy < radius*radius:
                samples.append(Vector((x,y)))
    points, _, faces, *_ = delaunay_2d_cdt(samples, [], [list(range(len(ring)))], 1, .00001)
    vertices = [(p.x,p.y,0) for p in points]
    mat = material(name, 'FFFFFF', 0.33 if galaxy else 0.25, coat=0.30)
    node = mat.node_tree.nodes.new('ShaderNodeVertexColor')
    node.layer_name = 'Wallpaper'
    shader = mat.node_tree.nodes.get('Principled BSDF')
    mat.node_tree.links.new(node.outputs['Color'], shader.inputs['Base Color'])
    obj = on_surface(mesh(name, vertices, faces, mat), center, 'front')
    tint = obj.data.color_attributes.new(name='Wallpaper', type='FLOAT_COLOR', domain='POINT')
    obj.data.color_attributes.active_color = tint
    palette = ('18223C', '365285', '6D89B8', 'A3C8D3', 'DFECEB') if galaxy else (
               '1B1E28', '323A4C', '5C6170', 'A3917F', 'DFCBB2')
    colors = [tuple(linear(int(c[i:i + 2], 16) / 255) for i in (0, 2, 4)) for c in palette]
    for i, (x, y, _) in enumerate(vertices):
        u, v = x / width, y / height
        if galaxy:
            wave = math.cos(7.4 * (0.8*u + v) + 2.2 * (v-u)**2)
            value = .39 + .28 * wave + .37 * math.exp(-12 * (v + u*.62 - .18)**2)
        else:
            # Soft diagonal titanium silk wave (cleaner than harsh concentric bullseye rings).
            ribbon = math.sin(4.2 * (v + 0.55 * u) + 1.4 * math.sin(3.0 * u))
            sweep = math.exp(-7.5 * (v - 0.35 * u + 0.08) ** 2)
            value = .32 + .26 * ribbon + .36 * sweep + .14 * (u + .5)
        scaled = max(0, min(3.999, value*4))
        low = int(scaled)
        f = scaled - low
        tint.data[i].color = (*(a*(1-f)+b*f for a,b in zip(colors[low],colors[low+1])), 1)
    return obj

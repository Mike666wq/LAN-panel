"""Low-poly detail tooling for the seven reference-matched devices (millimetres)."""
import math

from mathutils import Vector

from geometry import box, mesh, outline, recess


def plane(u, v, h, axis='Y'):
    """Right-handed face coordinates; positive h faces out on the front (-Y)."""
    if axis == 'Y':
        return u, -h, v
    if axis == 'X':
        return h, u, v
    return u, v, h


def skin(name, layers, mat, *, axis='Y', arc=2, caps=True, smooth=False):
    """Rounded-square section loft. Layers: width, height, corner, u, v, h."""
    n = 4 * (arc + 1)
    verts = [plane(cx + u, cy + v, h, axis)
             for w, d, r, cx, cy, h in layers for u, v in outline(w, d, r, arc)]
    faces = [(base + i, base + (i + 1) % n, base + (i + 1) % n + n, base + i + n)
             for base in range(0, len(verts) - n, n) for i in range(n)]
    if caps:
        faces += [tuple(reversed(range(n))), tuple(range(len(verts) - n, len(verts)))]
    else:
        end = len(verts) - n
        faces += [(end + i, end + (i + 1) % n, (i + 1) % n, i) for i in range(n)]
    result = mesh(name, verts, faces, mat, smooth=smooth)
    if caps and smooth:
        for face in list(result.data.polygons)[-2:]:
            face.use_smooth = False
    return result


def annulus(name, profile, mat, sides):
    """Turn a closed ring section, leaving the center unfilled."""
    vertices = [(r * math.cos(math.tau * i / sides), r * math.sin(math.tau * i / sides), z)
                for r, z in profile for i in range(sides)]
    faces = []
    for layer in range(len(profile)):
        a, b = layer * sides, (layer + 1) % len(profile) * sides
        for i in range(sides):
            j = (i + 1) % sides
            faces.append((a + i, a + j, b + j, b + i))
    return mesh(name, vertices, faces, mat, smooth=True)


def frame(name, w, d, corner, rim, uvh, thickness, mat, *, axis='Y', arc=3):
    u, v, h = uvh
    return skin(name, [(w, d, corner, u, v, h - thickness), (w, d, corner, u, v, h),
                       (w - 2 * rim, d - 2 * rim, max(.25, corner - rim), u, v, h),
                       (w - 2 * rim, d - 2 * rim, max(.25, corner - rim), u, v, h - thickness)],
                mat, axis=axis, arc=arc, caps=False)


def plate(name, size, uvh, mat, *, axis='Y', edge=0):
    """Flat box, using face coordinates for width, height, thickness and center."""
    w, d, t = size
    dims = {'X': (t, w, d), 'Y': (w, t, d), 'Z': (w, d, t)}[axis]
    return box(name, dims, plane(*uvh, axis), mat, edge, 1)


def pocket(name, body, uvh, size, depth, mat, *, axis='Y', inward=-1, pin=None, through=()):
    u, v, h = uvh
    w, d = size
    cutter = plate(name + ' pocket tool', (w, d, depth + 2),
                   (u, v, h + inward * (depth - 2) / 2), None, axis=axis)
    for piece in (body, *through):
        recess(piece, cutter)
    plate(name + ' interior', (w + .06, d + .06, .5), (u, v, h + inward * (depth + .15)), mat, axis=axis)
    if pin:
        plate(name + ' tongue', (w * .76, min(d * .3, 1.3), depth * .73),
              (u, v - d * .13, h + inward * depth * .65), pin, axis=axis)


def perforate(name, size, count, uvh, mat, *, axis='Y', openness=.71, skew=.09, diamond=False):
    """One thin punched sheet. Coarse four-edge holes are used away from the front."""
    w, d = size
    nx, ny = count
    u, v, h = uvh
    dx, dy = w / nx, d / ny
    verts, faces = [], []
    shell = ((.5, .5), (0, .5), (-.5, .5), (-.5, -.5), (0, -.5), (.5, -.5))
    hole = ((.49, 0), (.24, .43), (-.24, .43), (-.49, 0), (-.24, -.43), (.24, -.43))
    if diamond:
        shell = ((.5, .5), (-.5, .5), (-.5, -.5), (.5, -.5))
        hole = ((.45, .04), (-.04, .45), (-.45, -.04), (.04, -.45))
    sides = len(shell)
    for row in range(ny):
        for col in range(nx):
            x, y = u - w / 2 + (col + .5) * dx, v - d / 2 + (row + .5) * dy
            k = len(verts)
            verts += [plane(x + a * dx, y + b * dy, h, axis) for a, b in shell]
            verts += [plane(x + (a * openness + skew * (-1)**row) * dx,
                            y + b * openness * dy, h, axis) for a, b in hole]
            faces.extend((k + i, k + (i + 1) % sides, k + (i + 1) % sides + sides, k + i + sides)
                         for i in range(sides))
    # Share grid-border vertices before exporting, rather than six duplicate vertices per cell.
    unique, lookup, remap = [], {}, []
    for vertex in verts:
        key = tuple(round(v, 6) for v in vertex)
        if key not in lookup:
            lookup[key] = len(unique)
            unique.append(vertex)
        remap.append(lookup[key])
    return mesh(name, unique, [tuple(remap[i] for i in face) for face in faces], mat)


def curved_cord(name, path, radius, mat, sides=10):
    path = list(map(Vector, path))
    verts, faces = [], []
    for i, pos in enumerate(path):
        line = (path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]).normalized()
        horizontal = Vector((0, 0, 1)).cross(line).normalized()
        vertical = line.cross(horizontal)
        for side in range(sides):
            phase = math.tau * side / sides
            verts.append(pos + radius * (math.cos(phase) * horizontal + math.sin(phase) * vertical))
    for base in range(0, len(verts) - sides, sides):
        for i in range(sides):
            a, b = base + i, base + (i + 1) % sides
            faces.append((a, b, b + sides, a + sides))
    faces.extend((tuple(reversed(range(sides))), tuple(range(len(verts) - sides, len(verts)))))
    return mesh(name, verts, faces, mat, smooth=True)


# Simple authored strokes; used for tiny molded/printed marks without font or texture files.
_GRID = ((0, 1), (.5, 1), (1, 1), (0, .5), (.5, .5), (1, .5), (0, 0), (.5, 0), (1, 0))
_GLYPHS = dict(zip('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+-./', (
    'GACIG DF', 'GACFEI G DE', 'CAGI', 'GABFIG', 'CAGI DE', 'CAG DF', 'CAGIFEF', 'AG CI DF',
    'AC BH GI', 'BCFIHG', 'AG CEI', 'AGI', 'GAECI', 'GAIC', 'ACIGA', 'GACFDA', 'ACIGA EI',
    'GACFDA EI', 'CADFIG', 'AC BH', 'AGIC', 'AHC', 'AGEIC', 'AI CG', 'AECH EH', 'ACGI',
    'ACIGA AEI', 'DBH GI', 'ACFGI', 'ACFIG DF', 'ADFC FI', 'CA DAFIG', 'CAGIFD', 'ACH',
    'ACIGA DF', 'IFCADF', 'DF BH', 'DF', 'GH', 'CG',
)))


def marks(name, entries, h, mat, *, axis='Z', weight=.095):
    """Entries are (text, left, bottom, cap height); all strokes share one mesh."""
    verts, faces = [], []
    for text, x, y, size in entries:
        for char in text.upper():
            for chain in _GLYPHS.get(char, '').split():
                for a, b in zip(chain, chain[1:]):
                    u, v = _GRID[ord(a) - 65]
                    s, t = _GRID[ord(b) - 65]
                    u, v, s, t = u * size * .57, v * size, s * size * .57, t * size
                    length = math.hypot(s - u, t - v)
                    if not length:
                        continue
                    dx, dy = -(t - v) / length * weight * size / 2, (s - u) / length * weight * size / 2
                    k = len(verts)
                    verts += [plane(x + p, y + q, h, axis)
                              for p, q in ((u + dx, v + dy), (u - dx, v - dy), (s - dx, t - dy), (s + dx, t + dy))]
                    faces.append((k, k + 1, k + 2, k + 3))
            x += size * .77
    return mesh(name, verts, faces, mat)

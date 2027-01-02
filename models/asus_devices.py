"""ASUS Tianxuan 5 Pro and ASUS Vivobook 13.3 2-in-1 (Linux Mint) models.

Construction dimensions are in millimetres. Blender front is -Y and up is +Z.
Both models stay strictly under the existing 10,000-triangle default budget
and avoid image textures (abstract procedural wallpapers use vertex colors).

No sub-model numbers, unverified stickers, or OS version numbers are fabricated.
"""
import math

import bpy
from mathutils import Matrix, Vector

from detail_geometry import plate, skin
from geometry import assign, box, cylinder, linear, material, mesh, meters, outline, round_box


# ---------------------------------------------------------------------------
# Shared low-poly helpers
# ---------------------------------------------------------------------------

def _hex_linear(hex_color):
    return tuple(linear(int(hex_color[i:i + 2], 16) / 255) for i in (0, 2, 4))


def _satin(name, hex_color, roughness, metal=0.0, *, coat=0.0, grain=0.012):
    """Portable PBR satin finish with fine procedural micro-bump for Cycles PNGs."""
    mat = material(name, hex_color, roughness, metal, coat=coat)
    if grain:
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        coords = nodes.new('ShaderNodeTexCoord')
        noise = nodes.new('ShaderNodeTexNoise')
        noise.inputs['Scale'].default_value = 3200.0
        noise.inputs['Detail'].default_value = 1.4
        bump = nodes.new('ShaderNodeBump')
        bump.inputs['Distance'].default_value = grain * 0.001
        bump.inputs['Strength'].default_value = 0.16
        links.new(coords.outputs['Object'], noise.inputs['Vector'])
        links.new(noise.outputs['Fac'], bump.inputs['Height'])
        links.new(bump.outputs['Normal'], nodes.get('Principled BSDF').inputs['Normal'])
    return mat


def _append_frustum_box(verts, faces, cx, cy, z0, z1, w0, d0, w1, d1):
    """Append a crisp 8-vertex tapered keycap frustum (12 triangles) to batched lists."""
    k = len(verts)
    hw0, hd0 = w0 * 0.5, d0 * 0.5
    hw1, hd1 = w1 * 0.5, d1 * 0.5
    verts.extend([
        (cx - hw0, cy - hd0, z0), (cx + hw0, cy - hd0, z0),
        (cx + hw0, cy + hd0, z0), (cx - hw0, cy + hd0, z0),
        (cx - hw1, cy - hd1, z1), (cx + hw1, cy - hd1, z1),
        (cx + hw1, cy + hd1, z1), (cx - hw1, cy + hd1, z1),
    ])
    faces.extend([
        (k + 0, k + 3, k + 2, k + 1),  # bottom
        (k + 4, k + 5, k + 6, k + 7),  # top
        (k + 0, k + 1, k + 5, k + 4),  # front
        (k + 1, k + 2, k + 6, k + 5),  # right
        (k + 2, k + 3, k + 7, k + 6),  # rear
        (k + 3, k + 0, k + 4, k + 7),  # left
    ])


def _append_poly_prism_xz(verts, faces, pts_xz, y0, y1):
    """Append an extruded 2D polygon in the XZ plane along Y (y0..y1)."""
    n = len(pts_xz)
    # Ensure positive winding in XZ
    area = sum(pts_xz[i][0] * pts_xz[(i + 1) % n][1] - pts_xz[(i + 1) % n][0] * pts_xz[i][1]
               for i in range(n))
    pts = list(pts_xz) if area >= 0 else list(reversed(pts_xz))
    k = len(verts)
    verts.extend((x, y0, z) for x, z in pts)
    verts.extend((x, y1, z) for x, z in pts)
    faces.append(tuple(k + i for i in range(n)))
    faces.append(tuple(k + n + i for i in reversed(range(n))))
    for i in range(n):
        j = (i + 1) % n
        faces.append((k + i, k + n + i, k + n + j, k + j))


def _quad_grid_display(name, width, height, center_xz, face_y, nx, ny, color_fn, *,
                       roughness=0.22, coat=0.45, glow=0.0):
    """Regular quad grid facing -Y with vertex-colored abstract wallpaper (no textures)."""
    cx, cz = center_xz
    verts = []
    faces = []
    for j in range(ny + 1):
        v = j / ny
        z = cz + (v - 0.5) * height
        for i in range(nx + 1):
            u = i / nx
            x = cx + (u - 0.5) * width
            verts.append((x, face_y, z))
    row = nx + 1
    for j in range(ny):
        for i in range(nx):
            a = j * row + i
            faces.append((a, a + 1, a + row + 1, a + row))

    mat = material(name, 'FFFFFF', roughness, 0.0, coat=coat)
    node = mat.node_tree.nodes.new('ShaderNodeVertexColor')
    node.layer_name = 'Wallpaper'
    shader = mat.node_tree.nodes.get('Principled BSDF')
    mat.node_tree.links.new(node.outputs['Color'], shader.inputs['Base Color'])
    if glow > 0:
        mat.node_tree.links.new(node.outputs['Color'], shader.inputs['Emission Color'])
        shader.inputs['Emission Strength'].default_value = glow

    obj = mesh(name, verts, faces, mat, smooth=False)
    tint = obj.data.color_attributes.new(name='Wallpaper', type='FLOAT_COLOR', domain='POINT')
    obj.data.color_attributes.active_color = tint
    for idx in range(len(verts)):
        j, i = divmod(idx, row)
        u, v = i / nx, j / ny
        r, g, b = color_fn(u, v)
        tint.data[idx].color = (r, g, b, 1.0)
    return obj


def _lerp_palette(palette, t):
    scaled = max(0.0, min(len(palette) - 1.0001, t * (len(palette) - 1)))
    lo = int(scaled)
    f = scaled - lo
    return tuple(a * (1.0 - f) + b * f for a, b in zip(palette[lo], palette[lo + 1]))


def _key_row_mesh(name, rows, x_origin, z_seat, key_h, mat, *, taper=0.88,
                  highlight_fn=None, highlight_mat=None):
    """Build all keys in a single batched mesh (and optional highlight mesh for WASD)."""
    verts, faces = [], []
    h_verts, h_faces = [], []
    for y_center, cap_d, items, pitch_x, gap_x in rows:
        x = x_origin
        for label, units in items:
            step = pitch_x * units
            if label == '__GAP__':
                x += step
                continue
            w = step - gap_x
            cx = x + step * 0.5
            x += step
            is_hi = highlight_fn is not None and highlight_fn(label, y_center, cx)
            tv, tf = (h_verts, h_faces) if is_hi else (verts, faces)
            _append_frustum_box(
                tv, tf, cx, y_center,
                z_seat, z_seat + key_h,
                w, cap_d,
                w * taper, cap_d * taper,
            )
    objs = []
    if verts:
        objs.append(mesh(name, verts, faces, mat, smooth=False))
    if h_verts and highlight_mat is not None:
        objs.append(mesh(name + ' · cyan WASD', h_verts, h_faces, highlight_mat, smooth=False))
    return objs


def _append_stroke_box(verts, faces, p0, p1, half_w, y0, y1):
    """Append a rotated 3D bar in the XZ plane extruded across Y (y0..y1)."""
    x0, z0 = p0
    x1, z1 = p1
    dx, dz = x1 - x0, z1 - z0
    length = math.hypot(dx, dz)
    if length < 1e-4:
        return
    nx, nz = -dz / length * half_w, dx / length * half_w
    pts = [
        (x0 + nx, z0 + nz),
        (x0 - nx, z0 - nz),
        (x1 - nx, z1 - nz),
        (x1 + nx, z1 + nz),
    ]
    _append_poly_prism_xz(verts, faces, pts, y0, y1)


# ---------------------------------------------------------------------------
# 1. ASUS Tianxuan 5 Pro (华硕天选 5 Pro)
# ---------------------------------------------------------------------------

def _tianxuan_wallpaper(u, v):
    """Refined dark-slate/cyan geometric tech wallpaper (zero washout, zero aliasing)."""
    abyss = _hex_linear('040910')
    slate = _hex_linear('091A26')
    deep_teal = _hex_linear('0B3744')
    teal = _hex_linear('0E6573')
    cyan = _hex_linear('17A6B5')

    def smoothstep(edge0, edge1, x):
        t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
        return t * t * (3.0 - 2.0 * t)

    # Wide smooth lower transition (no stair-step aliasing!)
    in_screen = smoothstep(0.10, 0.28, v)

    # Controlled diagonal energy ribbons across a deep slate field (never blows out)
    rib1 = math.exp(-18.0 * (v - 0.56 - 0.34 * (u - 0.45)) ** 2)
    rib2 = math.exp(-22.0 * (v - 0.46 + 0.42 * (u - 0.52)) ** 2)
    rib3 = math.exp(-28.0 * (v - 0.74 + 0.22 * (u - 0.30)) ** 2)
    glow = math.exp(-5.8 * ((u - 0.50) ** 2 + (v - 0.56) ** 2))
    vignette = 1.0 - 0.58 * ((u - 0.5) ** 2 * 2.1 + (v - 0.54) ** 2 * 1.7)

    energy = 0.14 + 0.26 * glow + 0.28 * rib1 + 0.18 * rib2 + 0.12 * rib3
    t = max(0.0, min(0.88, energy * max(0.24, vignette)))
    field_col = _lerp_palette((abyss, slate, deep_teal, teal, cyan), t)
    col = tuple(abyss[i] * (1.0 - in_screen) + field_col[i] * in_screen for i in range(3))
    return tuple(max(0.0, min(1.0, c)) for c in col)


def _tx_medallion(name, center_x, center_z, face_y, radius, mat_outer, mat_accent):
    """Stylized circular TX-inspired embossed metallic medallion on the A-lid."""
    # Outer raised ring
    sides = 24
    r_in = radius * 0.82
    r_out = radius
    verts, faces = [], []
    y0, y1 = face_y - 0.35, face_y + 0.55
    for r in (r_in, r_out):
        for y in (y0, y1):
            for i in range(sides):
                a = math.tau * i / sides
                verts.append((center_x + r * math.cos(a), y, center_z + r * math.sin(a)))
    # Ring layout: 0=in,y0; 1=in,y1; 2=out,y0; 3=out,y1
    for i in range(sides):
        j = (i + 1) % sides
        # outer wall
        faces.append((2 * sides + i, 2 * sides + j, 3 * sides + j, 3 * sides + i))
        # inner wall
        faces.append((sides + i, sides + j, j, i))
        # rear outer cap (+Y)
        faces.append((sides + i, 3 * sides + i, 3 * sides + j, sides + j))
        # front base cap (-Y)
        faces.append((i, j, 2 * sides + j, 2 * sides + i))
    ring = mesh(name + ' · ring', verts, faces, mat_outer, smooth=True)

    # Stylized angular inner strokes forming a clean geometric TX mark (viewed from rear +Y looking -Y: +X is viewer's LEFT!)
    sv, sf = [], []
    y_back = face_y + 0.52
    y_base = face_y - 0.30
    hw = radius * 0.105
    # 'T' crossbar & stem (viewer's left = +X)
    _append_stroke_box(sv, sf, (center_x + radius * 0.44, center_z + radius * 0.28),
                       (center_x - radius * 0.10, center_z + radius * 0.28), hw, y_base, y_back)
    _append_stroke_box(sv, sf, (center_x + radius * 0.16, center_z + radius * 0.28),
                       (center_x + radius * 0.28, center_z - radius * 0.40), hw, y_base, y_back)
    # 'X' / dynamic slash diagonals (viewer's right = -X)
    _append_stroke_box(sv, sf, (center_x - radius * 0.02, center_z + radius * 0.42),
                       (center_x - radius * 0.42, center_z - radius * 0.40), hw * 0.9, y_base, y_back)
    _append_stroke_box(sv, sf, (center_x - radius * 0.48, center_z + radius * 0.16),
                       (center_x + radius * 0.06, center_z - radius * 0.26), hw * 0.82, y_base, y_back)
    mark = mesh(name + ' · TX emblem', sv, sf, mat_accent, smooth=False)
    return ring, mark


def tianxuan_5_pro(_palette=None):
    """ASUS Tianxuan 5 Pro — gunmetal A-lid, camera bump, dual hinges, rear vents, numpad, cyan WASD."""
    # Materials tuned for crisp metallic contrast in dark & light modes (AgX & Three.js Neutral)
    lid_gray = _satin('Tianxuan · metallic gray A-lid', '929BA8', 0.24, 0.82, grain=0.011)
    lid_bevel = _satin('Tianxuan · machined lid chamfer', 'B0B9C6', 0.20, 0.88, grain=0.006)
    emblem_silver = material('Tianxuan · embossed TX silver', 'D4DCE6', 0.20, 0.90)
    deck_dark = _satin('Tianxuan · matte charcoal deck', '181C22', 0.42, 0.18, grain=0.016)
    chassis_dark = _satin('Tianxuan · graphite lower chassis', '4A525F', 0.24, 0.82, grain=0.012)
    exhaust_dark = material('Tianxuan · rear exhaust armor', '272D36', 0.36, 0.46)
    void_mat = material('Tianxuan · deep vent recess', '0B0E12', 0.74)
    bezel_mat = material('Tianxuan · matte black bezel', '13171D', 0.40, 0.12)
    key_mat = material('Tianxuan · dark concave keycap', '13171D', 0.38, 0.08)
    key_bed_glow = material('Tianxuan · cyan backlight bed', '20E2F5', 0.30, glow=1.35)
    wasd_cyan = material('Tianxuan · cyan WASD keycaps', '4CEEF5', 0.22, coat=0.40, glow=0.72)
    touchpad_mat = material('Tianxuan · satin touchpad', '272D36', 0.28, 0.28)
    hinge_mat = material('Tianxuan · dual hinge alloy', '606978', 0.26, 0.82)
    rubber_mat = material('Tianxuan · elastomer foot', '14171B', 0.78)
    led_cyan = material('Tianxuan · status indicator X', '34E8E6', 0.20, glow=0.95)
    lens_mat = material('Tianxuan · webcam glass', '183344', 0.16, coat=0.70)
    port_trim = material('Tianxuan · subtle port shield', '7C8694', 0.28, 0.84)

    # Chassis footprint (mm): 354 x 251, rubber feet elevate bottom cleanly from z=0
    W, D = 354.0, 251.0
    foot_h = 2.6
    # Center base around y=0; front lip at -125.5, rear exhaust extends to +125.5
    front_y = -D * 0.5         # -125.5
    rear_y = D * 0.5           # +125.5
    hinge_y = 95.0             # hinges sit ~30.5 mm forward of rear exhaust edge
    deck_z = 21.8

    # 1. Rubber feet / rear long skid bar (grounded at z = 0)
    for sx in (-132.0, 132.0):
        box('Tianxuan · front rubber foot', (34.0, 8.0, foot_h + 1.0), (sx, -104.0, (foot_h + 1.0) * 0.5),
            rubber_mat, 0.4, 1)
    box('Tianxuan · rear rubber skid bar', (264.0, 9.0, foot_h + 1.0), (0.0, 92.0, (foot_h + 1.0) * 0.5),
        rubber_mat, 0.5, 1)

    # 2. Lower tapered wedge chassis body (front thinner than rear)
    chassis_layers = [
        (W - 14.0, D - 26.0, 6.0, 0.0, -2.0, foot_h),
        (W - 2.0, D - 18.0, 5.0, 0.0, 0.0, foot_h + 5.8),
        (W, D - 16.0, 4.5, 0.0, 1.0, deck_z - 3.6),
        (W - 2.0, D - 18.0, 4.5, 0.0, 1.0, deck_z - 1.2),
    ]
    skin('Tianxuan · tapered lower chassis', chassis_layers, chassis_dark, axis='Z', arc=2, smooth=False)

    # Upper C-deck (flat charcoal palmrest & keyboard deck)
    skin('Tianxuan · charcoal C-deck', [
        (W - 1.0, D - 17.0, 4.5, 0.0, 1.0, deck_z - 1.5),
        (W - 2.0, D - 18.0, 4.5, 0.0, 1.0, deck_z),
    ], deck_dark, axis='Z', arc=2, smooth=False)

    # 3. Protruding rear exhaust housing behind the dual hinges (signature gaming silhouette!)
    ex_y0, ex_y1 = 92.0, rear_y
    ex_d = ex_y1 - ex_y0
    ex_cy = (ex_y0 + ex_y1) * 0.5
    # Stepped dark exhaust cowling spanning full rear width with subtle chamfered side shoulders
    skin('Tianxuan · rear exhaust cowling', [
        (W - 18.0, ex_d, 3.0, 0.0, ex_cy, foot_h + 1.5),
        (W - 6.0, ex_d + 1.5, 3.0, 0.0, ex_cy, foot_h + 6.5),
        (W - 4.0, ex_d, 3.0, 0.0, ex_cy, deck_z + 1.2),
        (W - 16.0, ex_d - 4.0, 3.0, 0.0, ex_cy - 1.0, deck_z + 2.6),
    ], exhaust_dark, axis='Z', arc=2, smooth=False)

    # Deep recessed vent bays left & right + solid center status bridge
    for sign in (-1, 1):
        bx = sign * 102.0
        box('Tianxuan · rear vent recess', (118.0, 8.0, 13.0), (bx, rear_y - 2.5, 13.0), void_mat)
        # Vertical cooling fins inside rear exhaust (10 crisp fins per side = super legible!)
        fv, ff = [], []
        for idx in range(10):
            fx = sign * (49.0 + idx * 11.6)
            _append_frustum_box(fv, ff, fx, rear_y - 0.8, 7.0, 19.0, 2.2, 7.8, 1.8, 6.2)
        mesh(f'Tianxuan · rear exhaust fins {"R" if sign > 0 else "L"}', fv, ff, hinge_mat)

    # Center bridge rear subtle X-status indicator (visible from rear low angle, matches photo 1!)
    box('Tianxuan · rear center exhaust bridge', (64.0, 8.0, 14.0), (0.0, rear_y - 2.2, 13.2), exhaust_dark)
    xv, xf = [], []
    _append_stroke_box(xv, xf, (-3.6, 17.5), (3.6, 11.5), 0.72, rear_y - 0.5, rear_y + 1.1)
    _append_stroke_box(xv, xf, (3.6, 17.5), (-3.6, 11.5), 0.72, rear_y - 0.5, rear_y + 1.1)
    mesh('Tianxuan · rear bridge X mark', xv, xf, led_cyan)

    # Left & right side exhaust louvers near rear + understated recessed side I/O slots
    for sign in (-1, 1):
        sx = sign * (W * 0.5 - 0.6)
        # Side exhaust vent recess & slats near rear corner (prominent on left side in photo 1!)
        box('Tianxuan · side exhaust recess', (3.6, 62.0, 9.6), (sx - sign * 0.8, 62.0, 12.6), void_mat)
        sv, sf = [], []
        for idx in range(6):
            vy = 37.0 + idx * 10.0
            _append_frustum_box(sv, sf, sx - sign * 0.2, vy, 8.4, 16.8, 3.2, 2.4, 2.8, 2.0)
        mesh(f'Tianxuan · side exhaust fins {"R" if sign > 0 else "L"}', sv, sf, exhaust_dark)
        # Minimal recessed port silhouettes (USB / audio / power cues, no unverified labeling)
        for py, pw, ph in ((14.0, 13.0, 5.2), (-6.0, 10.0, 3.8), (-24.0, 9.0, 3.6)):
            box('Tianxuan · side port recess', (2.6, pw, ph), (sx - sign * 0.4, py, 13.4), void_mat)
            box('Tianxuan · side port trim', (1.2, pw + 1.2, ph + 1.0), (sx - sign * 0.1, py, 13.4), port_trim)

    # 4. Recessed dark keyboard well + two tight cyan backlight plates (leaves num_gap & outer margin DARK!)
    kb_w, kb_d = 324.0, 108.0
    kb_cy = 18.0
    box('Tianxuan · keyboard well recess', (kb_w + 2.0, kb_d + 2.0, 1.4), (0.0, kb_cy, deck_z - 0.1), void_mat)
    # Main alpha block backlight (x from -158.0 to +72.5 -> width 230.5, center -42.75)
    box('Tianxuan · main keyboard backlight', (230.5, kb_d - 10.0, 1.1), (-42.75, kb_cy + 1.8, deck_z + 0.16), key_bed_glow)
    # Numeric keypad backlight (x from +83.5 to +146.0 -> width 62.5, center +114.75)
    box('Tianxuan · numpad backlight', (62.5, kb_d - 10.0, 1.1), (114.75, kb_cy + 1.8, deck_z + 0.16), key_bed_glow)

    # Layout: main 15-unit block (left) + crisp 4-mm gap + 4-unit numeric keypad (right!)
    # Total ~19.5 units across 318 mm -> pitch_x ≈ 16.3 mm
    pitch = 16.2
    x0 = -kb_w * 0.5 + 3.0
    gap = 1.9
    num_gap = ('__GAP__', 0.52)

    rows = (
        # Function row (half height)
        (kb_cy + 44.5, 9.6, [
            ('ESC', 1.0), ('F1', 1.0), ('F2', 1.0), ('F3', 1.0), ('F4', 1.0),
            ('F5', 1.0), ('F6', 1.0), ('F7', 1.0), ('F8', 1.0), ('F9', 1.0),
            ('F10', 1.0), ('F11', 1.0), ('F12', 1.0), ('DEL', 1.4), ('__GAP__', 0.52),
            ('NP1', 1.0), ('NP2', 1.0), ('NP3', 1.0), ('NP4', 1.0),
        ], pitch, gap),
        # Number row
        (kb_cy + 27.6, 14.4, [
            ('~', 1.0), ('1', 1.0), ('2', 1.0), ('3', 1.0), ('4', 1.0), ('5', 1.0),
            ('6', 1.0), ('7', 1.0), ('8', 1.0), ('9', 1.0), ('0', 1.0), ('-', 1.0),
            ('=', 1.0), ('BSP', 1.4), num_gap,
            ('NL', 1.0), ('/', 1.0), ('*', 1.0), ('N-', 1.0),
        ], pitch, gap),
        # QWERTY row — W is cyan!
        (kb_cy + 10.6, 14.4, [
            ('TAB', 1.4), ('Q', 1.0), ('W', 1.0), ('E', 1.0), ('R', 1.0), ('T', 1.0),
            ('Y', 1.0), ('U', 1.0), ('I', 1.0), ('O', 1.0), ('P', 1.0), ('[', 1.0),
            (']', 1.0), ('\\', 1.0), num_gap,
            ('7', 1.0), ('8', 1.0), ('9', 1.0), ('N+', 1.0),
        ], pitch, gap),
        # Home row — A, S, D are cyan!
        (kb_cy - 6.4, 14.4, [
            ('CAP', 1.65), ('A', 1.0), ('S', 1.0), ('D', 1.0), ('F', 1.0), ('G', 1.0),
            ('H', 1.0), ('J', 1.0), ('K', 1.0), ('L', 1.0), (';', 1.0), ("'", 1.0),
            ('ENT', 1.75), num_gap,
            ('4', 1.0), ('5', 1.0), ('6', 1.0), ('N+2', 1.0),
        ], pitch, gap),
        # Shift row
        (kb_cy - 23.4, 14.4, [
            ('LSH', 2.0), ('Z', 1.0), ('X', 1.0), ('C', 1.0), ('V', 1.0), ('B', 1.0),
            ('N', 1.0), ('M', 1.0), (',', 1.0), ('.', 1.0), ('/', 1.0), ('RSH', 2.4),
            num_gap,
            ('1', 1.0), ('2', 1.0), ('3', 1.0), ('NEN', 1.0),
        ], pitch, gap),
        # Bottom row (spacebar + arrow cluster + numpad 0 / .)
        (kb_cy - 40.4, 14.4, [
            ('CT', 1.25), ('FN', 1.0), ('WN', 1.0), ('AL', 1.05), ('SP', 5.05),
            ('RA', 1.05), ('RC', 1.0), ('LA', 1.0), ('UA', 1.0), ('DA', 1.0),
            num_gap,
            ('0', 2.0), ('.', 1.0), ('NEN2', 1.0),
        ], pitch, gap),
    )

    def _is_wasd(label, _y, cx):
        return label in {'W', 'A', 'S', 'D'} and cx < 0.0

    _key_row_mesh(
        'Tianxuan · full keyboard with numpad',
        rows, x0, deck_z + 0.5, 1.95, key_mat,
        taper=0.87, highlight_fn=_is_wasd, highlight_mat=wasd_cyan,
    )

    # Diagonal deck vent / styling slashes right-rear of keyboard (matches photo 2!)
    dv, df = [], []
    for i in range(6):
        dx = 64.0 + i * 11.5
        _append_stroke_box(dv, df, (dx, 78.0), (dx - 11.0, 91.0), 1.05, deck_z - 0.1, deck_z + 0.6)
    # Transform XZ strokes onto XY deck plane by swapping Y/Z
    for idx in range(len(dv)):
        x, y, z = dv[idx]
        dv[idx] = (x, z, y)
    mesh('Tianxuan · upper deck diagonal slashes', dv, df, exhaust_dark)

    # Glowing cyan X-status indicator on the center deck right between hinges (matches photo 2!)
    cxv, cxf = [], []
    for p0, p1 in (((-4.2, 83.5), (4.2, 91.5)), ((4.2, 83.5), (-4.2, 91.5))):
        _append_stroke_box(cxv, cxf, p0, p1, 0.85, deck_z - 0.1, deck_z + 0.8)
    for idx in range(len(cxv)):
        x, y, z = cxv[idx]
        cxv[idx] = (x, z, y)
    mesh('Tianxuan · deck center X indicator', cxv, cxf, led_cyan)

    # Large touchpad aligned under the main alpha block (shifted left of chassis center!)
    tp_x, tp_y, tp_w, tp_d = -34.0, -76.5, 126.0, 72.0
    box('Tianxuan · touchpad seam border', (tp_w + 2.4, tp_d + 2.4, 0.65),
        (tp_x, tp_y, deck_z - 0.12), lid_bevel)
    box('Tianxuan · satin touchpad plate', (tp_w, tp_d, 0.72),
        (tp_x, tp_y, deck_z + 0.05), touchpad_mat, 0.4, 1)

    # Dedicated dual stepped hinges inset from outer corners (leaving open center notch!)
    for sign in (-1, 1):
        hx = sign * 114.0
        cylinder('Tianxuan · dual hinge barrel', 6.4, 34.0, (hx, hinge_y, deck_z + 1.4),
                 hinge_mat, axis='X', sides=16, edge=0.25)
        box('Tianxuan · dual hinge saddle', (34.0, 14.0, 7.6), (hx, hinge_y - 2.0, deck_z + 0.2),
            hinge_mat, 0.4, 1)

    # -----------------------------------------------------------------------
    # 5. Open Display Assembly (lid local space -> hinged around (0, hinge_y, deck_z + 1.4))
    # -----------------------------------------------------------------------
    lid_w, lid_h, lid_t = 352.0, 240.0, 6.2
    lid_objects = []

    # Main metallic cool-gray A-lid shell (rear face at +lid_t/2, front bezel faces -Y)
    lid_shell = skin('Tianxuan · metallic gray lid shell', [
        (lid_w - 6.0, lid_h - 4.0, 3.0, 0.0, lid_h * 0.5, -lid_t * 0.5 - 0.5),
        (lid_w, lid_h, 3.0, 0.0, lid_h * 0.5, -lid_t * 0.5 + 0.8),
        (lid_w - 2.0, lid_h - 2.0, 3.0, 0.0, lid_h * 0.5, lid_t * 0.5 - 1.2),
        (lid_w - 14.0, lid_h - 10.0, 2.5, 0.0, lid_h * 0.5, lid_t * 0.5),
    ], lid_gray, axis='Y', arc=2, smooth=False)
    lid_objects.append(lid_shell)

    # Subtle outer metallic frame shoulder visible from rear 3/4 (matches photo 1's border band!)
    bv, bf = [], []
    # Four corner diagonal etched slash ticks on the A-lid (matching photo 1!)
    rear_face_y = lid_t * 0.5
    for sx in (-1, 1):
        # Top corner tick
        _append_stroke_box(bv, bf, (sx * 161.0, lid_h - 14.0), (sx * 149.0, lid_h - 26.0),
                           0.75, -rear_face_y - 0.55, -rear_face_y + 0.3)
        # Bottom corner tick
        _append_stroke_box(bv, bf, (sx * 161.0, 18.0), (sx * 149.0, 30.0),
                           0.75, -rear_face_y - 0.55, -rear_face_y + 0.3)
    # Center-lower A-lid chamfer accent wing
    lid_objects.append(mesh('Tianxuan · A-lid corner accent ticks', bv, bf, emblem_silver))

    # NOTE: In detail_geometry.plane(u, v, h, 'Y'), world y = -h!
    # So lid_shell spans y from -lid_t/2 (rear, -3.1 -> WAIT! Let's check sign!)
    # CHECK: plane(u, v, h, 'Y') = (u, -h, v).
    # In lid_shell layers above:
    #   h = -lid_t/2 - 0.5 = -3.6  -> y = +3.6 (REAR +Y side!)
    #   h = +lid_t/2 = +3.1        -> y = -3.1 (FRONT -Y side!)
    # So: FRONT bezel/screen side is y ≈ -3.1 (more negative Y)
    #     REAR metallic gray A-lid side is y ≈ +3.6 (more positive Y)!
    rear_y_lid = lid_t * 0.5 + 0.5     # +3.6 (facing +Y rear)
    front_y_lid = -lid_t * 0.5         # -3.1 (facing -Y front)

    # Fix corner accent ticks to sit cleanly on the REAR (+Y) metallic gray A-lid!
    tick_obj = lid_objects[-1]
    for v in tick_obj.data.vertices:
        v.co.y = (rear_y_lid + 0.15 if v.co.y < -0.0031 else rear_y_lid - 0.65) * 0.001
    tick_obj.data.update()

    # Circular embossed TX medallion centered near upper middle of the A-lid (+Y rear face!)
    med_ring, med_mark = _tx_medallion(
        'Tianxuan · A-lid medallion', 0.0, lid_h - 46.0, rear_y_lid + 0.02,
        15.5, lid_bevel, emblem_silver,
    )
    lid_objects.extend([med_ring, med_mark])

    # Top protruding camera bump/tab (raised trapezoid visible from BOTH front & back!)
    bump_pts = [(-44.0, lid_h - 2.0), (44.0, lid_h - 2.0), (36.0, lid_h + 7.2), (-36.0, lid_h + 7.2)]
    bump_v, bump_f = [], []
    _append_poly_prism_xz(bump_v, bump_f, bump_pts, front_y_lid - 0.6, rear_y_lid - 0.1)
    lid_objects.append(mesh('Tianxuan · top camera bump', bump_v, bump_f, bezel_mat))
    # Rear metallic gray lip on the camera bump (subtle contour seen in photo 1)
    bump_rv, bump_rf = [], []
    bump_rpts = [(-41.0, lid_h - 2.0), (41.0, lid_h - 2.0), (34.0, lid_h + 5.8), (-34.0, lid_h + 5.8)]
    _append_poly_prism_xz(bump_rv, bump_rf, bump_rpts, rear_y_lid - 0.8, rear_y_lid + 0.1)
    lid_objects.append(mesh('Tianxuan · camera bump rear cap', bump_rv, bump_rf, lid_gray))

    # Front bezel frame + dark chin + webcam lens on camera bump (-Y front face!)
    lid_objects.append(plate('Tianxuan · front dark B-bezel', (lid_w - 4.0, lid_h - 4.0, 1.8),
                             (0.0, lid_h * 0.5, -front_y_lid + 0.2), bezel_mat, axis='Y'))
    # Subtle taller lower chin trapezoidal highlight blocks (matches photo 2!)
    for sign in (-1, 1):
        cv, cf = [], []
        cpts = [
            (sign * 102.0, 2.0), (sign * 172.0, 2.0),
            (sign * 172.0, 24.0), (sign * 118.0, 16.0),
        ]
        _append_poly_prism_xz(cv, cf, cpts, front_y_lid - 1.35, front_y_lid - 0.2)
        lid_objects.append(mesh(f'Tianxuan · chin bevel {"R" if sign > 0 else "L"}', cv, cf, chassis_dark))

    # Webcam optical element + tiny mic dots in the protruding top bump
    lid_objects.append(cylinder('Tianxuan · webcam lens', 2.0, 1.2, (0.0, front_y_lid - 0.7, lid_h + 2.4),
                                lens_mat, axis='Y', sides=14, edge=0.1))
    for mx in (-11.5, 11.5):
        lid_objects.append(cylinder('Tianxuan · webcam mic', 0.7, 0.8, (mx, front_y_lid - 0.65, lid_h + 2.4),
                                    hinge_mat, axis='Y', sides=8, edge=0.0))

    # 16:10 Self-made abstract dark-slate/cyan screen panel (46x28 regular grid = 2,576 tris)
    scr_w, scr_h = 338.0, 206.0
    scr_cz = lid_h * 0.5 + 11.0
    lid_objects.append(_quad_grid_display(
        'Tianxuan · abstract cyan wallpaper',
        scr_w, scr_h, (0.0, scr_cz), front_y_lid - 1.15,
        46, 28, _tianxuan_wallpaper,
        roughness=0.18, coat=0.12, glow=0.72,
    ))
    # Crisp dark angled lower graphic framing strip (geometry overlay -> razor sharp, zero stair-step!)
    scr_bot = scr_cz - scr_h * 0.5
    fv_band, ff_band = [], []
    band_pts = [
        (-scr_w * 0.5, scr_bot), (scr_w * 0.5, scr_bot),
        (scr_w * 0.5, scr_bot + 52.0), (scr_w * 0.5 - 52.0, scr_bot + 26.0),
        (-scr_w * 0.5 + 52.0, scr_bot + 26.0), (-scr_w * 0.5, scr_bot + 52.0),
    ]
    _append_poly_prism_xz(fv_band, ff_band, band_pts, front_y_lid - 1.38, front_y_lid - 1.02)
    lid_objects.append(mesh('Tianxuan · screen lower framing band', fv_band, ff_band, bezel_mat))

    # Crisp geometric emblem accent on upper-right & lower diagonal graphic accent (zero aliasing!)
    ev, ef = [], []
    # Glowing cyan horizon border line along the angled lower band
    _append_stroke_box(ev, ef, (-scr_w * 0.5 + 2.0, scr_bot + 52.0), (-scr_w * 0.5 + 52.0, scr_bot + 26.5),
                       1.1, front_y_lid - 1.52, front_y_lid - 1.02)
    _append_stroke_box(ev, ef, (-scr_w * 0.5 + 52.0, scr_bot + 26.5), (scr_w * 0.5 - 52.0, scr_bot + 26.5),
                       1.1, front_y_lid - 1.52, front_y_lid - 1.02)
    _append_stroke_box(ev, ef, (scr_w * 0.5 - 52.0, scr_bot + 26.5), (scr_w * 0.5 - 2.0, scr_bot + 52.0),
                       1.1, front_y_lid - 1.52, front_y_lid - 1.02)
    # Diagonal bright cyan energy chevron floating flush on lower-right dark strip
    for i in range(4):
        cx0 = 96.0 + i * 16.0
        _append_stroke_box(ev, ef, (cx0, 40.0), (cx0 + 8.0, 48.0), 1.3, front_y_lid - 1.55, front_y_lid - 1.02)
        _append_stroke_box(ev, ef, (cx0 + 8.0, 48.0), (cx0 + 16.0, 40.0), 1.3, front_y_lid - 1.55, front_y_lid - 1.02)
    # Clean central abstract geometric diamond frame + inner reticle lines
    _append_stroke_box(ev, ef, (0.0, scr_cz + 52.0), (54.0, scr_cz), 2.0, front_y_lid - 1.55, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (54.0, scr_cz), (0.0, scr_cz - 42.0), 2.0, front_y_lid - 1.55, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (0.0, scr_cz - 42.0), (-54.0, scr_cz), 2.0, front_y_lid - 1.55, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (-54.0, scr_cz), (0.0, scr_cz + 52.0), 2.0, front_y_lid - 1.55, front_y_lid - 1.05)
    # Secondary outer tech diamond frame (clean precision motif)
    _append_stroke_box(ev, ef, (0.0, scr_cz + 68.0), (72.0, scr_cz), 0.9, front_y_lid - 1.52, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (72.0, scr_cz), (0.0, scr_cz - 56.0), 0.9, front_y_lid - 1.52, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (0.0, scr_cz - 56.0), (-72.0, scr_cz), 0.9, front_y_lid - 1.52, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (-72.0, scr_cz), (0.0, scr_cz + 68.0), 0.9, front_y_lid - 1.52, front_y_lid - 1.05)
    # Inner offset diagonal slash + subtle wing ticks
    _append_stroke_box(ev, ef, (-32.0, scr_cz - 14.0), (32.0, scr_cz + 26.0), 1.7, front_y_lid - 1.55, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (-128.0, scr_cz + 12.0), (-82.0, scr_cz + 12.0), 1.0, front_y_lid - 1.52, front_y_lid - 1.05)
    _append_stroke_box(ev, ef, (82.0, scr_cz + 12.0), (128.0, scr_cz + 12.0), 1.0, front_y_lid - 1.52, front_y_lid - 1.05)
    lid_objects.append(mesh('Tianxuan · screen geometric motif', ev, ef, led_cyan))

    # Tilt open lid backward ~112 deg (22 deg past vertical) seated directly on the dual hinges
    bpy.context.view_layer.update()
    mount = Matrix.Translation(meters((0.0, hinge_y, deck_z + 1.4))) @ Matrix.Rotation(math.radians(-22.0), 4, 'X')
    for obj in lid_objects:
        obj.matrix_world = mount @ obj.matrix_world


# ---------------------------------------------------------------------------
# 2. ASUS Vivobook 13.3" 2-in-1 Tablet + Detachable Keyboard (Linux Mint)
# ---------------------------------------------------------------------------

def _vivobook_mint_wallpaper(u, v):
    """Vivid emerald Linux Mint abstract wallpaper (rich contrast, zero milky washout)."""
    deep_slate = _hex_linear('04100D')
    emerald_dark = _hex_linear('072B21')
    mint_mid = _hex_linear('0E6644')
    mint_bright = _hex_linear('1DA662')
    soft_mint = _hex_linear('52DC8D')

    wave_a = math.sin(3.4 * u + 1.1 * math.sin(2.4 * v)) * 0.14
    band1 = math.exp(-14.0 * (v - 0.52 - wave_a) ** 2)
    band2 = math.exp(-20.0 * (v - 0.30 + 0.26 * (u - 0.5)) ** 2)
    band3 = math.exp(-24.0 * (v - 0.78 - 0.18 * (u - 0.5)) ** 2)
    glow = math.exp(-5.4 * ((u - 0.50) ** 2 + (v - 0.52) ** 2))
    vignette = 1.0 - 0.52 * ((u - 0.5) ** 2 * 2.1 + (v - 0.5) ** 2 * 1.9)
    t = max(0.0, min(0.92, (0.12 + 0.28 * glow + 0.30 * band1 + 0.18 * band2 + 0.12 * band3) * max(0.24, vignette)))
    return _lerp_palette((deep_slate, emerald_dark, mint_mid, mint_bright, soft_mint), t)


def vivobook_2in1(_palette=None):
    """ASUS Vivobook 13.3" 2-in-1 — ultra-thin slate, bright gunmetal chamfer, emerald Mint desktop.

    Back is a clean unbranded schematic kickstand shell (unknown rear photo).
    No sub-model numbers or OS version labels are fabricated.
    """
    slate_frame = _satin('Vivobook · metallic slate frame', '808A9A', 0.24, 0.86, grain=0.008)
    tablet_back = _satin('Vivobook · matte charcoal tablet back', '3A414D', 0.36, 0.52, grain=0.012)
    kickstand_mat = _satin('Vivobook · schematic kickstand flap', '454E5C', 0.34, 0.58, grain=0.014)
    bezel_glass = material('Vivobook · narrow dark glass bezel', '10141A', 0.14, coat=0.66)
    folio_mat = _satin('Vivobook · soft-touch folio cover', '242933', 0.52, 0.12, grain=0.018)
    folio_edge = material('Vivobook · folio perimeter rim', '758090', 0.26, 0.80)
    spine_mat = material('Vivobook · magnetic dock spine', '5E6878', 0.28, 0.72)
    seam_mat = material('Vivobook · detachable seam line', '12161B', 0.68)
    key_mat = material('Vivobook · slim island keycap', '161A21', 0.36, 0.10)
    kb_trim_mat = material('Vivobook · keyboard well chamfer', '596372', 0.28, 0.74)
    touchpad_mat = material('Vivobook · wide thin touchpad', '3E4756', 0.24, 0.38)
    tp_trim_mat = material('Vivobook · touchpad chamfer border', '788292', 0.24, 0.82)
    hinge_metal = material('Vivobook · kickstand hinge metal', '98A2B2', 0.22, 0.88)
    pogo_gold = material('Vivobook · dock pogo contact', 'D8AF5E', 0.26, 0.86)
    lens_mat = material('Vivobook · camera optical glass', '1E384B', 0.16, coat=0.68)
    void_mat = material('Vivobook · recessed slot', '0C0F14', 0.72)
    mint_badge_mat = material('Vivobook · screen Mint emblem', 'D0FFE4', 0.20, glow=1.05)
    taskbar_mat = material('Vivobook · desktop panel bar', '0C1314', 0.22, coat=0.18)
    taskbar_accent = material('Vivobook · desktop menu accent', '46E08E', 0.22, glow=1.15)

    # 13.3" 16:9 tablet proportions (mm): 310 × 190 × 7.9 mm (super thin!)
    W = 310.0
    KB_D = 226.0
    KB_H = 5.4     # Ultra-thin detachable folio keyboard slab!
    tab_h = 190.0
    tab_t = 7.9
    spine_y = 95.0  # Magnetic dock spine sits right under the tablet base

    # 1. Detachable ultra-thin folio keyboard cover resting flat on z = 0
    front_edge_y = spine_y - KB_D  # -131.0
    kb_cy = (front_edge_y + spine_y) * 0.5  # -18.0
    # Lower soft-touch folio base (slightly wider overhang rim matches photo 3!)
    skin('Vivobook · detachable folio base', [
        (W - 1.5, KB_D - 1.5, 4.5, 0.0, kb_cy, 0.0),
        (W + 3.0, KB_D + 3.0, 5.0, 0.0, kb_cy, 1.8),
        (W + 1.5, KB_D + 1.5, 4.5, 0.0, kb_cy, KB_H - 0.8),
        (W - 1.0, KB_D - 1.0, 4.0, 0.0, kb_cy, KB_H),
    ], folio_mat, axis='Z', arc=3, smooth=False)

    # Subtle slim folio perimeter rim highlight
    skin('Vivobook · folio tapered lip', [
        (W + 3.2, KB_D + 3.2, 5.0, 0.0, kb_cy, 1.6),
        (W + 2.8, KB_D + 2.8, 4.8, 0.0, kb_cy, 2.5),
    ], folio_edge, axis='Z', arc=3, smooth=False)

    # Compact recessed well + tenkeyless (no numpad!) low-profile island keyboard
    kb_w, kb_d = 276.0, 108.0
    kb_well_y = 22.0
    box('Vivobook · keyboard well chamfer', (kb_w + 4.4, kb_d + 4.4, 0.48),
        (0.0, kb_well_y, KB_H - 0.14), kb_trim_mat)
    box('Vivobook · keyboard well seam', (kb_w + 2.2, kb_d + 2.2, 0.58),
        (0.0, kb_well_y, KB_H - 0.10), seam_mat)

    pitch = 18.0
    x0 = -kb_w * 0.5 + 3.0
    gap = 2.0
    kb_rows = (
        # Compact F-row
        (kb_well_y + 44.5, 10.2, [
            ('ESC', 1.0), ('F1', 1.0), ('F2', 1.0), ('F3', 1.0), ('F4', 1.0),
            ('F5', 1.0), ('F6', 1.0), ('F7', 1.0), ('F8', 1.0), ('F9', 1.0),
            ('F10', 1.0), ('F11', 1.0), ('F12', 1.0), ('INS', 1.0), ('DEL', 1.0),
        ], pitch, gap),
        # Number row
        (kb_well_y + 27.6, 14.8, [
            ('~', 1.0), ('1', 1.0), ('2', 1.0), ('3', 1.0), ('4', 1.0), ('5', 1.0),
            ('6', 1.0), ('7', 1.0), ('8', 1.0), ('9', 1.0), ('0', 1.0), ('-', 1.0),
            ('=', 1.0), ('BSP', 2.0),
        ], pitch, gap),
        # QWERTY row
        (kb_well_y + 10.4, 14.8, [
            ('TAB', 1.45), ('Q', 1.0), ('W', 1.0), ('E', 1.0), ('R', 1.0), ('T', 1.0),
            ('Y', 1.0), ('U', 1.0), ('I', 1.0), ('O', 1.0), ('P', 1.0), ('[', 1.0),
            (']', 1.0), ('\\', 1.55),
        ], pitch, gap),
        # Home row
        (kb_well_y - 6.8, 14.8, [
            ('CAP', 1.75), ('A', 1.0), ('S', 1.0), ('D', 1.0), ('F', 1.0), ('G', 1.0),
            ('H', 1.0), ('J', 1.0), ('K', 1.0), ('L', 1.0), (';', 1.0), ("'", 1.0),
            ('ENT', 2.25),
        ], pitch, gap),
        # Shift row
        (kb_well_y - 24.0, 14.8, [
            ('LSH', 2.15), ('Z', 1.0), ('X', 1.0), ('C', 1.0), ('V', 1.0), ('B', 1.0),
            ('N', 1.0), ('M', 1.0), (',', 1.0), ('.', 1.0), ('/', 1.0), ('RSH', 2.85),
        ], pitch, gap),
        # Bottom row (spacebar + arrow keys)
        (kb_well_y - 41.2, 14.8, [
            ('CT', 1.25), ('FN', 1.0), ('WN', 1.0), ('AL', 1.15), ('SP', 5.6),
            ('RA', 1.15), ('RC', 0.85), ('LA', 1.0), ('UA', 1.0), ('DA', 1.0),
        ], pitch, gap),
    )
    _key_row_mesh(
        'Vivobook · tenkeyless slim keycaps',
        kb_rows, x0, KB_H - 0.1, 1.35, key_mat, taper=0.90,
    )

    # Wide, super-thin touchpad centered in the slim palmrest with anodized chamfer border
    tp_w, tp_d = 128.0, 62.0
    tp_y = -76.5
    box('Vivobook · thin touchpad border', (tp_w + 2.8, tp_d + 2.8, 0.40),
        (0.0, tp_y, KB_H - 0.06), tp_trim_mat)
    box('Vivobook · wide thin touchpad', (tp_w, tp_d, 0.48),
        (0.0, tp_y, KB_H + 0.06), touchpad_mat, 0.25, 1)

    # Raised magnetic connector spine bar — clearly separates tablet body from detachable keyboard!
    spine_h = 8.4
    spine_d = 12.6
    box('Vivobook · magnetic dock spine', (W - 6.0, spine_d, spine_h),
        (0.0, spine_y - 4.0, KB_H + spine_h * 0.5 - 1.2), spine_mat, 1.0, 1)
    # Recessed dark detachable seam line between spine and tablet lower edge
    box('Vivobook · tablet-keyboard seam groove', (W - 4.0, 10.0, 1.4),
        (0.0, spine_y - 4.0, KB_H + spine_h - 1.6), seam_mat)
    # Tiny metallic pogo alignment hints recessed along top of spine (inside seam)
    for px in (-18.0, -9.0, 0.0, 9.0, 18.0):
        box('Vivobook · dock contact pin', (1.8, 1.4, 1.8),
            (px, spine_y - 4.0, KB_H + spine_h - 1.1), pogo_gold)

    # -----------------------------------------------------------------------
    # 2. Detachable 13.3" Ultra-Thin Tablet Slate Body
    # -----------------------------------------------------------------------
    tab_tilt = math.radians(-18.0)  # natural ergonomic viewing angle
    tab_base_z = KB_H + spine_h - 2.0  # rests snugly inside the magnetic spine groove
    tab_base_y = spine_y - 3.5
    tab_objs = []

    # Outer metallic slate chamfered frame (clearly distinguishes rigid tablet slab!)
    tab_body = skin('Vivobook · thin tablet aluminum shell', [
        (W - 1.6, tab_h - 1.6, 6.2, 0.0, tab_h * 0.5, -tab_t * 0.5),
        (W, tab_h, 6.8, 0.0, tab_h * 0.5, -tab_t * 0.5 + 1.4),
        (W, tab_h, 6.8, 0.0, tab_h * 0.5, tab_t * 0.5 - 1.2),
        (W - 1.4, tab_h - 1.4, 6.2, 0.0, tab_h * 0.5, tab_t * 0.5),
    ], slate_frame, axis='Y', arc=3, smooth=False)
    tab_objs.append(tab_body)

    # Remember: plane(u, v, h, 'Y') = (u, -h, v)
    # h = +tab_t/2 -> y = -tab_t/2 (FRONT -Y display side)
    # h = -tab_t/2 -> y = +tab_t/2 (REAR +Y tablet back)
    front_y = -tab_t * 0.5
    rear_y = tab_t * 0.5

    # Matte charcoal rear panel inlay on the tablet back (upper half above kickstand seam)
    tab_objs.append(skin('Vivobook · tablet rear upper panel', [
        (W - 5.0, tab_h - 5.0, 5.4, 0.0, tab_h * 0.5, -rear_y + 0.4),
        (W - 6.0, tab_h - 6.0, 5.2, 0.0, tab_h * 0.5, -rear_y - 0.5),
    ], tablet_back, axis='Y', arc=3, smooth=False))

    # Minimalist unbranded schematic rear camera pill (upper-right when viewed from rear)
    cam_x, cam_z = -124.0, tab_h - 24.0
    tab_objs.append(round_box('Vivobook · rear camera pill', (22.0, 12.0, 1.8),
                              (cam_x, rear_y + 0.8, cam_z), spine_mat, 5.6, 0.25, axis='Y', arc=4))
    tab_objs.append(cylinder('Vivobook · rear camera lens', 3.4, 1.2,
                             (cam_x - 4.5, rear_y + 1.5, cam_z), lens_mat, axis='Y', sides=16, edge=0.1))
    tab_objs.append(cylinder('Vivobook · rear camera dot', 1.6, 0.9,
                             (cam_x + 5.2, rear_y + 1.4, cam_z), void_mat, axis='Y', sides=10, edge=0.0))

    # Subtle side buttons & thin USB-C port slots on the tablet slab rim (proves tablet independence!)
    for sign in (-1, 1):
        sx = sign * (W * 0.5)
        if sign < 0:
            # Left tablet edge: two slim USB-C slots + audio jack hint
            for cz in (58.0, 82.0):
                tab_objs.append(box('Vivobook · tablet USB-C slot', (1.8, 3.0, 8.8),
                                    (sx + 0.4, 0.0, cz), void_mat))
        else:
            # Right tablet edge: slim power + volume rocker
            tab_objs.append(box('Vivobook · tablet volume rocker', (1.4, 3.0, 22.0),
                                (sx + 0.3, 0.0, 146.0), hinge_metal, 0.3, 1))
            tab_objs.append(box('Vivobook · tablet power button', (1.4, 3.0, 9.0),
                                (sx + 0.3, 0.0, 168.0), hinge_metal, 0.3, 1))

    # Narrow uniform dark glass front bezel covering entire front face (matches photo 3!)
    tab_objs.append(skin('Vivobook · front narrow glass bezel', [
        (W - 3.6, tab_h - 3.6, 5.6, 0.0, tab_h * 0.5, -front_y - 0.1),
        (W - 4.2, tab_h - 4.2, 5.4, 0.0, tab_h * 0.5, -front_y + 0.8),
    ], bezel_glass, axis='Y', arc=3, smooth=False))

    # Subtle front webcam pinhole & sensor dots centered in slim top bezel
    tab_objs.append(cylinder('Vivobook · front webcam pinhole', 1.4, 0.9,
                             (0.0, front_y - 0.65, tab_h - 6.0), lens_mat, axis='Y', sides=12, edge=0.0))
    for sx in (-9.0, 9.0):
        tab_objs.append(cylinder('Vivobook · front sensor dot', 0.7, 0.7,
                                 (sx, front_y - 0.60, tab_h - 6.0), spine_mat, axis='Y', sides=8, edge=0.0))

    # 13.3" 16:9 narrow-bezel screen with vivid emerald Linux Mint desktop UI
    scr_w, scr_h = 294.0, 165.5
    scr_cz = tab_h * 0.5 + 1.5
    tab_objs.append(_quad_grid_display(
        'Vivobook · Linux Mint abstract wallpaper',
        scr_w, scr_h, (0.0, scr_cz), front_y - 0.95,
        36, 22, _vivobook_mint_wallpaper,
        roughness=0.18, coat=0.14, glow=0.80,
    ))
    # Subtle stylized desktop taskbar strip along the bottom edge (no version numbers or text!)
    scr_bot = scr_cz - scr_h * 0.5
    panel_h = 10.5
    pv, pf = [], []
    _append_poly_prism_xz(pv, pf, [
        (-scr_w * 0.5, scr_bot), (scr_w * 0.5, scr_bot),
        (scr_w * 0.5, scr_bot + panel_h), (-scr_w * 0.5, scr_bot + panel_h),
    ], front_y - 1.24, front_y - 0.88)
    tab_objs.append(mesh('Vivobook · desktop panel bar', pv, pf, taskbar_mat))
    # Mint menu indicator on left + slim app/status pips on taskbar
    av, af = [], []
    _append_stroke_box(av, af, (-scr_w * 0.5 + 7.5, scr_bot + panel_h * 0.5),
                       (-scr_w * 0.5 + 15.5, scr_bot + panel_h * 0.5), 2.5, front_y - 1.38, front_y - 1.0)
    for tx in (scr_w * 0.5 - 32.0, scr_w * 0.5 - 22.0, scr_w * 0.5 - 12.0):
        _append_stroke_box(av, af, (tx - 2.0, scr_bot + panel_h * 0.5),
                           (tx + 2.0, scr_bot + panel_h * 0.5), 1.4, front_y - 1.36, front_y - 1.0)
    tab_objs.append(mesh('Vivobook · desktop panel accents', av, af, taskbar_accent))
    # Razor-sharp geometric Linux Mint-inspired circular emblem (outer ring + stylized 'm' bars)
    mv, mf = [], []
    sides = 32
    r_out, r_in = 28.0, 24.4
    ey0, ey1 = front_y - 1.35, front_y - 0.85
    for r in (r_in, r_out):
        for y in (ey0, ey1):
            for i in range(sides):
                a = math.tau * i / sides
                mv.append((r * math.cos(a), y, scr_cz + r * math.sin(a)))
    for i in range(sides):
        j = (i + 1) % sides
        mf.append((2 * sides + i, 2 * sides + j, 3 * sides + j, 3 * sides + i))
        mf.append((sides + i, sides + j, j, i))
        mf.append((sides + i, 3 * sides + i, 3 * sides + j, sides + j))
        mf.append((i, j, 2 * sides + j, 2 * sides + i))
    # Minimalist crisp stylized 'm' inside ring (honors Linux Mint with zero version numbers!)
    hw = 2.0
    _append_stroke_box(mv, mf, (-11.0, scr_cz + 10.5), (-11.0, scr_cz - 8.5), hw, ey0, ey1)
    _append_stroke_box(mv, mf, (-11.0, scr_cz - 8.5), (10.5, scr_cz - 8.5), hw, ey0, ey1)
    _append_stroke_box(mv, mf, (-2.5, scr_cz + 6.0), (-2.5, scr_cz - 3.5), hw, ey0, ey1)
    _append_stroke_box(mv, mf, (4.5, scr_cz + 6.0), (4.5, scr_cz - 3.5), hw, ey0, ey1)
    _append_stroke_box(mv, mf, (-2.5, scr_cz + 6.0), (10.5, scr_cz + 6.0), hw, ey0, ey1)
    _append_stroke_box(mv, mf, (10.5, scr_cz + 6.0), (10.5, scr_cz - 8.5), hw, ey0, ey1)
    tab_objs.append(mesh('Vivobook · screen Mint emblem', mv, mf, mint_badge_mat))

    # Apply tablet tilt transformation seated snugly onto magnetic dock spine
    bpy.context.view_layer.update()
    mount = Matrix.Translation(meters((0.0, tab_base_y, tab_base_z))) @ Matrix.Rotation(tab_tilt, 4, 'X')
    for obj in tab_objs:
        obj.matrix_world = mount @ obj.matrix_world

    # -----------------------------------------------------------------------
    # 3. Schematic Integrated Rear Kickstand (deployed back, grounded at z = 0!)
    # -----------------------------------------------------------------------
    # Compute exact world-space hinge line on the tablet back at local z = 96 mm (~50% height)
    hinge_local = Vector((0.0, rear_y + 0.4, 96.0)) * 0.001
    hinge_world_mm = (mount @ hinge_local) * 1000.0
    hy_mm, hz_mm = hinge_world_mm.y, hinge_world_mm.z

    # Kickstand bottom rests cleanly on desk z = 0 behind the keyboard spine (+Y)
    # Foot sits at y ≈ hy + 68 mm so stance forms a natural, stable 2-in-1 triangle!
    foot_y = hy_mm + 68.0
    stand_vec = Vector((0.0, foot_y - hy_mm, -hz_mm))
    stand_len = stand_vec.length
    stand_w = W - 10.0
    stand_t = 3.2

    # Build horizontal hinge strip & two crisp metallic hinge barrels connecting to tablet back
    box('Vivobook · kickstand hinge bar', (stand_w, 4.8, 4.6),
        (0.0, hy_mm, hz_mm), seam_mat, 0.4, 1)
    for hx in (-108.0, 108.0):
        cylinder('Vivobook · kickstand hinge barrel', 3.0, 22.0,
                 (hx, hy_mm + 0.4, hz_mm), hinge_metal, axis='X', sides=12, edge=0.15)

    # Build schematic kickstand panel DIRECTLY from exact world-space corner vertices
    # (guaranteed physically embedded in hinge bar at top and grounded at z = 0 at bottom!)
    top_y, top_z = hy_mm + 0.2, hz_mm + 0.6
    bot_y, bot_z = foot_y, 0.0
    dy_s, dz_s = bot_y - top_y, bot_z - top_z
    inv_len = 1.0 / math.hypot(dy_s, dz_s)
    # Outward normal pointing toward +Y/+Z rear face
    ny_n, nz_n = -dz_s * inv_len, dy_s * inv_len
    if ny_n < 0:
        ny_n, nz_n = -ny_n, -nz_n
    hw_top = stand_w * 0.5
    hw_bot = stand_w * 0.5 - 1.5
    t_front, t_back = -1.6, 1.8
    kv = [
        # front-facing inner surface (-normal)
        (-hw_top, top_y + ny_n * t_front, top_z + nz_n * t_front),
        (hw_top, top_y + ny_n * t_front, top_z + nz_n * t_front),
        (hw_bot, bot_y + ny_n * t_front, bot_z + nz_n * t_front),
        (-hw_bot, bot_y + ny_n * t_front, bot_z + nz_n * t_front),
        # rear outer surface (+normal)
        (-hw_top, top_y + ny_n * t_back, top_z + nz_n * t_back),
        (hw_top, top_y + ny_n * t_back, top_z + nz_n * t_back),
        (hw_bot, bot_y + ny_n * t_back, bot_z + nz_n * t_back),
        (-hw_bot, bot_y + ny_n * t_back, bot_z + nz_n * t_back),
    ]
    kf = [
        (0, 3, 2, 1),  # inner face
        (4, 5, 6, 7),  # outer face
        (0, 1, 5, 4),  # top hinge edge
        (1, 2, 6, 5),  # right edge
        (2, 3, 7, 6),  # bottom ground edge
        (3, 0, 4, 7),  # left edge
    ]
    mesh('Vivobook · schematic rear kickstand', kv, kf, kickstand_mat, smooth=False)

    # Subtle grounded elastomer foot edge welded directly along kickstand bottom edge
    box('Vivobook · kickstand ground lip', (stand_w - 6.0, 5.2, 2.4),
        (0.0, bot_y, 1.2), seam_mat, 0.3, 1)


ASUS_BUILDERS = {
    'asus-tianxuan-5-pro': tianxuan_5_pro,
    'asus-vivobook-2in1': vivobook_2in1,
}

ASUS_HERO_VIEWS = {
    'asus-tianxuan-5-pro': (0.48, -0.84, 0.44),
    'asus-vivobook-2in1': (0.56, -0.78, 0.36),
}

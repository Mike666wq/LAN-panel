"""Apple MacBook Air M1 (13.3-inch wedge unibody) model.

Construction dimensions are in millimetres. Blender front is -Y and up is +Z.
Viewer facing the screen (-Y -> +Y) sees user's left at -X (2x USB-C/Thunderbolt)
and user's right at +X (3.5 mm headphone jack).

Stays well under the 10,000-triangle default budget with zero external image
textures (abstract procedural macOS aurora wallpaper and dock icons use vertex
colors).
"""
import math

import bpy
from mathutils import Matrix, Vector

from geometry import box, cylinder, linear, material, mesh, meters, round_box
from hero_geometry import emblem


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _hex_linear(hex_color):
    return tuple(linear(int(hex_color[i:i + 2], 16) / 255.0) for i in (0, 2, 4))


def _satin(name, hex_color, roughness, metal=0.0, *, coat=0.0, grain=0.010):
    """Portable PBR metallic/satin finish with subtle bead-blasted bump for Cycles PNGs."""
    mat = material(name, hex_color, roughness, metal, coat=coat)
    if grain:
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        coords = nodes.new('ShaderNodeTexCoord')
        noise = nodes.new('ShaderNodeTexNoise')
        noise.inputs['Scale'].default_value = 3800.0
        noise.inputs['Detail'].default_value = 1.2
        bump = nodes.new('ShaderNodeBump')
        bump.inputs['Distance'].default_value = grain * 0.001
        bump.inputs['Strength'].default_value = 0.14
        links.new(coords.outputs['Object'], noise.inputs['Vector'])
        links.new(noise.outputs['Fac'], bump.inputs['Height'])
        links.new(bump.outputs['Normal'], nodes.get('Principled BSDF').inputs['Normal'])
    return mat


def _lerp_palette(palette, t):
    scaled = max(0.0, min(len(palette) - 1.0001, t * (len(palette) - 1)))
    lo = int(scaled)
    f = scaled - lo
    return tuple(a * (1.0 - f) + b * f for a, b in zip(palette[lo], palette[lo + 1]))


def _outline_with_notch(width, depth, radius, arc=5, *, notch_half_w=24.0, notch_depth=0.0):
    """Rounded rectangle outline in XY with optional centered thumb cutout on front (-Y)."""
    radius = min(radius, width * 0.5 - 0.01, depth * 0.5 - 0.01)
    pts = []
    # Corners CCW: (+,+), (-,+), (-,-), (+,-)
    for corner in range(4):
        sx, sy = ((1, 1), (-1, 1), (-1, -1), (1, -1))[corner]
        cx, cy = sx * (width * 0.5 - radius), sy * (depth * 0.5 - radius)
        for step in range(arc + 1):
            a = (corner + step / arc) * math.pi * 0.5
            pts.append((cx + radius * math.cos(a), cy + radius * math.sin(a)))
        # Always emit the notch stations (even when notch_depth == 0) so loft rings share exact vertex count.
        if corner == 2:
            steps = 12
            for k in range(steps + 1):
                t = k / steps
                x = -notch_half_w + 2.0 * notch_half_w * t
                # Smooth raised cosine scoop into +Y (inward from front lip)
                y = -depth * 0.5 + notch_depth * (0.5 - 0.5 * math.cos(math.tau * t))
                pts.append((x, y))
    return pts


def _append_frustum_box(verts, faces, cx, cy, z0, z1, w0, d0, w1, d1):
    """Append an 8-vertex tapered keycap frustum (12 triangles)."""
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
        (k + 0, k + 3, k + 2, k + 1),
        (k + 4, k + 5, k + 6, k + 7),
        (k + 0, k + 1, k + 5, k + 4),
        (k + 1, k + 2, k + 6, k + 5),
        (k + 2, k + 3, k + 7, k + 6),
        (k + 3, k + 0, k + 4, k + 7),
    ])


def _append_rounded_quad(verts, faces, colors, cx, cz, y, w, h, r, color_rgb, arc=3):
    """Append a crisp flat rounded-rect tile facing -Y into a vertex-colored mesh."""
    hw, hh = w * 0.5, h * 0.5
    r = min(r, hw - 0.01, hh - 0.01)
    ring = []
    for corner in range(4):
        sx, sz = ((1, 1), (-1, 1), (-1, -1), (1, -1))[corner]
        px, pz = cx + sx * (hw - r), cz + sz * (hh - r)
        for step in range(arc + 1):
            a = (corner + step / arc) * math.pi * 0.5
            ring.append((px + r * math.cos(a), y, pz + r * math.sin(a)))
    k = len(verts)
    verts.extend(ring)
    colors.extend([color_rgb] * len(ring))
    # Winding so normal points toward -Y (front screen viewer)
    faces.append(tuple(k + i for i in reversed(range(len(ring)))))


def _wedge_unibody(name, width, depth, corner_r, z_bottom, z_deck_mid, slope, mat, *,
                   arc=5, notch_half_w=24.0, notch_depth=6.0):
    """Classic MacBook Air M1 tapered wedge unibody with sculpted front thumb notch."""
    def z_top(y):
        return z_deck_mid + y * slope

    # Four vertical stations: subtle bottom belly curve -> lower wall -> upper wall -> chamfered top lip
    # Keep bottom edge smoothly lifted at the very front so the Air lip looks razor sleek.
    stations = [
        # (inset, z_off_mode, notch_scale)
        (4.2, 'bottom_in', 0.0),
        (0.6, 'bottom_lip', 0.35),
        (0.0, 'top_shoulder', 1.0),
        (1.0, 'top_chamfer', 1.0),
    ]
    rings = []
    for inset, mode, n_scale in stations:
        pts_2d = _outline_with_notch(
            width - inset * 2.0,
            depth - inset * 2.0,
            max(1.5, corner_r - inset),
            arc=arc,
            notch_half_w=notch_half_w,
            notch_depth=notch_depth * n_scale,
        )
        ring = []
        for x, y in pts_2d:
            zt = z_top(y)
            # Lift front belly gently so the very front lip reads ultra-slim
            front_t = max(0.0, (-y - depth * 0.25) / (depth * 0.25))
            zb = z_bottom + 0.0 * front_t
            if mode == 'bottom_in':
                z = zb
            elif mode == 'bottom_lip':
                z = min(zt - 1.6, zb + 1.8 + 0.9 * front_t)
            elif mode == 'top_shoulder':
                z = zt - 0.85
            else:
                z = zt
            ring.append((x, y, z))
        rings.append(ring)

    n = len(rings[0])
    verts = sum(rings, [])
    faces = [tuple(reversed(range(n)))]  # bottom face
    for level in range(len(rings) - 1):
        a, b = level * n, (level + 1) * n
        for i in range(n):
            j = (i + 1) % n
            faces.append((a + i, a + j, b + j, b + i))
    faces.append(tuple(range((len(rings) - 1) * n, len(rings) * n)))  # top deck face
    obj = mesh(name, verts, faces, mat, smooth=True)
    obj.data.polygons[0].use_smooth = False
    obj.data.polygons[-1].use_smooth = False
    # Add weighted normals feel by keeping sharp bottom/top edges crisp via flat cap faces
    return obj


def _macos_wallpaper_color(u, v):
    """Deep, ink-black macOS dark aurora wallpaper tuned for AgX & glTF (no washout)."""
    void_black = _hex_linear('020308')
    deep_navy = _hex_linear('06091A')
    indigo = _hex_linear('13174A')
    violet = _hex_linear('3B0F7A')
    magenta = _hex_linear('A61872')
    teal = _hex_linear('065E7B')
    aurora = _hex_linear('1FB6CF')

    # Clean diagonal sweeping aurora ribbon across an inky dark midnight canvas
    c1 = 0.62 + 0.14 * math.sin(3.4 * u + 0.4) - 0.28 * (u - 0.42)
    rib1 = math.exp(-22.0 * (v - c1) ** 2)
    c2 = 0.36 + 0.12 * math.cos(3.0 * u - 0.3) + 0.24 * (u - 0.52)
    rib2 = math.exp(-20.0 * (v - c2) ** 2)
    core = math.exp(-38.0 * (v - (0.48 + 0.10 * math.sin(3.8 * u + 0.9))) ** 2)

    bloom_mag = math.exp(-9.0 * ((u - 0.24) ** 2 + (v - 0.68) ** 2))
    bloom_cyn = math.exp(-9.0 * ((u - 0.78) ** 2 + (v - 0.36) ** 2))
    vignette = max(0.18, 1.0 - 0.72 * ((u - 0.5) ** 2 * 1.4 + (v - 0.50) ** 2 * 1.35))

    base_t = max(0.0, min(1.0, 0.04 + 0.50 * rib1 + 0.42 * rib2 + 0.28 * bloom_mag)) * vignette
    col = list(_lerp_palette((void_black, deep_navy, indigo, violet), min(1.0, base_t * 1.30)))

    m_w = min(0.88, (0.62 * rib1 * (1.0 - 0.55 * u) + 0.55 * bloom_mag) * vignette)
    c_w = min(0.86, (0.58 * rib2 * (0.30 + 0.70 * u) + 0.50 * bloom_cyn) * vignette)
    hi_w = min(0.55, (0.42 * core * (1.0 - abs(u - 0.52) * 1.3) + 0.30 * rib1 * rib2 * 2.2) * vignette)

    for i in range(3):
        col[i] = col[i] * (1.0 - m_w) + magenta[i] * m_w
        col[i] = col[i] * (1.0 - c_w) + teal[i] * c_w
        col[i] = col[i] * (1.0 - hi_w) + aurora[i] * hi_w

    # Dark crisp translucent top menu bar (v >= 0.942)
    if v >= 0.942:
        for i in range(3):
            col[i] = col[i] * 0.16 + void_black[i] * 0.84 + 0.008

    return tuple(max(0.0, min(1.0, c)) for c in col)


def _quad_grid_display(name, width, height, center_xz, face_y, nx, ny, color_fn, *,
                       roughness=0.14, coat=0.72, glow=0.38):
    """Regular quad grid facing -Y with smooth vertex-colored macOS aurora wallpaper."""
    cx, cz = center_xz
    verts, faces = [], []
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

    obj = mesh(name, verts, faces, mat, smooth=True)
    tint = obj.data.color_attributes.new(name='Wallpaper', type='FLOAT_COLOR', domain='POINT')
    obj.data.color_attributes.active_color = tint
    for idx in range(len(verts)):
        j, i = divmod(idx, row)
        u, v = i / nx, j / ny
        r, g, b = color_fn(u, v)
        tint.data[idx].color = (r, g, b, 1.0)
    return obj


def _vcolor_tiles_mesh(name, tiles, *, roughness=0.26, coat=0.30, glow=0.45):
    """Single batched vertex-colored mesh for crisp macOS Dock app icons & menu bar glyphs."""
    verts, faces, colors = [], [], []
    for cx, cz, y, w, h, r, hex_col in tiles:
        _append_rounded_quad(verts, faces, colors, cx, cz, y, w, h, r, _hex_linear(hex_col), arc=2)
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
    for i, rgb in enumerate(colors):
        tint.data[i].color = (*rgb, 1.0)
    return obj


# ---------------------------------------------------------------------------
# MacBook Air M1 Builder
# ---------------------------------------------------------------------------

def macbook_m1(_palette=None):
    """Apple MacBook Air M1 — sleek CNC Space Gray aluminum wedge, Touch ID, aurora display."""
    alu_body = _satin('MacBook · anodized aluminum unibody', '9CA4AF', 0.22, 0.90, grain=0.008)
    emblem_dark = material('MacBook · glossy dark lid emblem', '1B1F26', 0.12, 0.88, coat=0.82)
    deck_well = material('MacBook · recessed keyboard well', '15181D', 0.56, 0.14)
    keycap_mat = material('MacBook · scissor keycaps', '1D2127', 0.42, 0.06)
    touch_id_ring = material('MacBook · Touch ID machined ring', '4C5562', 0.22, 0.88)
    touch_id_pad = material('MacBook · Touch ID glass sensor', '111419', 0.28, 0.12, coat=0.38)
    speaker_mat = material('MacBook · speaker grille micro-slats', '20252C', 0.58, 0.24)
    trackpad_mat = material('MacBook · Force Touch glass trackpad', '767E8A', 0.16, 0.52, coat=0.65)
    bezel_glass = material('MacBook · slim dark display glass bezel', '0E1116', 0.12, 0.06, coat=0.80)
    hinge_black = material('MacBook · concealed black clutch hinge', '14171C', 0.46, 0.10)
    rubber_foot = material('MacBook · dark elastomer foot', '171A1F', 0.78)
    port_trim = material('MacBook · port brushed steel collar', '8E97A4', 0.24, 0.88)
    port_void = material('MacBook · deep port cavity', '090B0E', 0.76)
    webcam_glass = material('MacBook · FaceTime HD optical lens', '1A3B4F', 0.14, coat=0.82)
    webcam_led = material('MacBook · camera privacy dot', '44E688', 0.24, glow=0.80)
    dock_glass = material('MacBook · frosted dark dock pill', '1B2234', 0.20, 0.14, coat=0.58)

    # Authentic MacBook Air M1 13.3" dimensions (mm)
    W, D = 304.1, 212.4
    R = 10.5
    foot_h = 1.6
    z_bottom = foot_h
    slope = 0.042          # ~2.4 deg authentic sleek Air wedge
    z_deck_mid = 11.2      # front z ≈ 6.7 mm (lip ~4.6 mm), rear z ≈ 15.6 mm

    def z_deck(y):
        return z_deck_mid + y * slope

    # 1. Four low-profile circular dark rubber feet (grounded cleanly at z = 0)
    for fx in (-118.0, 118.0):
        for fy in (-78.0, 78.0):
            cylinder('MacBook · rubber foot', 8.0, foot_h + 0.8, (fx, fy, (foot_h + 0.8) * 0.5),
                     rubber_foot, sides=20, edge=0.25)

    # 2. Tapered CNC anodized aluminum unibody with sculpted front thumb cutout notch
    _wedge_unibody(
        'MacBook · CNC aluminum unibody',
        W, D, R, z_bottom, z_deck_mid, slope, alu_body,
        arc=5, notch_half_w=24.0, notch_depth=6.2,
    )

    # Subtle dark anodized liner tucked inside the front thumb scoop for crisp depth
    round_box('MacBook · thumb cutout shadow liner', (36.0, 5.2, 2.2),
              (0.0, -D * 0.5 + 3.8, z_deck(-D * 0.5) - 1.35), speaker_mat, 2.4, 0.25, arc=3)

    # 3. Side I/O Ports:
    #    Left (-X): 2x USB-C / Thunderbolt 3 ports
    #    Right (+X): 1x 3.5 mm headphone jack
    left_x = -W * 0.5 + 0.3
    for py in (56.0, 39.0):
        pz = z_bottom + (z_deck(py) - z_bottom) * 0.50
        # Clean capsule along Y/Z extruded along X (Z->X rotation maps (w,d,h) -> (h,d,w))
        trim = round_box('MacBook · left USB-C bezel', (3.6, 9.8, 2.0), (left_x + 0.1, py, pz),
                         port_trim, 1.55, 0.12, arc=4)
        trim.rotation_euler = (0.0, math.pi * 0.5, 0.0)
        cav = round_box('MacBook · left USB-C cavity', (2.6, 8.6, 2.2), (left_x - 0.12, py, pz),
                        port_void, 1.15, 0.05, arc=4)
        cav.rotation_euler = (0.0, math.pi * 0.5, 0.0)
        pin = round_box('MacBook · left USB-C tongue', (0.7, 6.2, 1.6), (left_x + 0.10, py, pz),
                        port_trim, 0.28, 0.04, arc=2)
        pin.rotation_euler = (0.0, math.pi * 0.5, 0.0)

    right_x = W * 0.5 - 0.3
    jy = 52.0
    jz = z_bottom + (z_deck(jy) - z_bottom) * 0.50
    cylinder('MacBook · right 3.5mm jack bezel', 2.25, 1.9, (right_x - 0.1, jy, jz),
             port_trim, axis='X', sides=20, edge=0.14)
    cylinder('MacBook · right 3.5mm jack bore', 1.65, 2.1, (right_x + 0.12, jy, jz),
             port_void, axis='X', sides=18, edge=0.0)

    # 4. C-deck assembly built flat at z = 0 in deck-local coords, then tilted to exact wedge plane!
    deck_tilt = Matrix.Translation(meters((0.0, 0.0, z_deck_mid))) @ Matrix.Rotation(math.atan(slope), 4, 'X')
    deck_objs = []

    # Recessed matte black Magic Keyboard well
    kb_w, kb_d = 264.0, 102.0
    kb_cy = 24.0
    deck_objs.append(round_box('MacBook · keyboard well', (kb_w, kb_d, 1.2), (0.0, kb_cy, -0.32),
                               deck_well, 2.4, 0.18, arc=3))

    # Flanking stereo speaker grilles (subtle dark micro-slat strips left & right of keyboard)
    sv, sf = [], []
    for sign in (-1, 1):
        gx = sign * 141.0
        for r_i in range(14):
            gy = kb_cy - 44.0 + r_i * 6.8
            _append_frustum_box(sv, sf, gx, gy, -0.15, 0.16, 11.2, 1.35, 10.6, 1.1)
    deck_objs.append(mesh('MacBook · flanking speaker grilles', sv, sf, speaker_mat, smooth=False))

    # Magic Keyboard: 6 rows of sleek scissor-switch dark keycaps (1 batched mesh)
    pitch = 16.95
    gap = 2.05
    x0 = -kb_w * 0.5 + 4.8

    # Inverted-T arrow keys built separately in the bottom-right corner
    rows = (
        # Function row (half height; Touch ID square slot left clear for its machined ring!)
        (kb_cy + 42.5, 8.8, [
            ('ESC', 1.4), ('F1', 1.0), ('F2', 1.0), ('F3', 1.0), ('F4', 1.0),
            ('F5', 1.0), ('F6', 1.0), ('F7', 1.0), ('F8', 1.0), ('F9', 1.0),
            ('F10', 1.0), ('F11', 1.0), ('F12', 1.0), ('__TID__', 1.0),
        ], 17.65, 2.0),
        # Number row
        (kb_cy + 26.8, 14.2, [
            ('~', 1.0), ('1', 1.0), ('2', 1.0), ('3', 1.0), ('4', 1.0), ('5', 1.0),
            ('6', 1.0), ('7', 1.0), ('8', 1.0), ('9', 1.0), ('0', 1.0), ('-', 1.0),
            ('=', 1.0), ('BSP', 2.0),
        ], pitch, gap),
        # QWERTY row
        (kb_cy + 10.1, 14.2, [
            ('TAB', 1.5), ('Q', 1.0), ('W', 1.0), ('E', 1.0), ('R', 1.0), ('T', 1.0),
            ('Y', 1.0), ('U', 1.0), ('I', 1.0), ('O', 1.0), ('P', 1.0), ('[', 1.0),
            (']', 1.0), ('\\', 1.5),
        ], pitch, gap),
        # Home row
        (kb_cy - 6.6, 14.2, [
            ('CAP', 1.75), ('A', 1.0), ('S', 1.0), ('D', 1.0), ('F', 1.0), ('G', 1.0),
            ('H', 1.0), ('J', 1.0), ('K', 1.0), ('L', 1.0), (';', 1.0), ("'", 1.0),
            ('ENT', 2.25),
        ], pitch, gap),
        # Shift row
        (kb_cy - 23.3, 14.2, [
            ('LSH', 2.25), ('Z', 1.0), ('X', 1.0), ('C', 1.0), ('V', 1.0), ('B', 1.0),
            ('N', 1.0), ('M', 1.0), (',', 1.0), ('.', 1.0), ('/', 1.0), ('RSH', 2.75),
        ], pitch, gap),
        # Bottom row (wide spacebar, inverted-T arrow slot at right)
        (kb_cy - 40.0, 14.2, [
            ('FN', 1.0), ('CT', 1.0), ('OP', 1.0), ('CM', 1.3), ('SP', 5.4),
            ('CM', 1.3), ('OP', 1.0),
        ], pitch, gap),
    )

    kv, kf = [], []
    tid_cx, tid_cy = 0.0, 0.0
    for y_c, cap_d, items, row_pitch, row_gap in rows:
        x = x0
        for label, units in items:
            step = row_pitch * units
            w = step - row_gap
            cx = x + step * 0.5
            x += step
            if label == '__TID__':
                tid_cx, tid_cy = cx, y_c
                continue
            _append_frustum_box(kv, kf, cx, y_c, 0.0, 1.32, w, cap_d, w * 0.90, cap_d * 0.88)

    # Inverted-T Arrow cluster in bottom-right
    ax_base = x0 + pitch * 12.0
    # Left arrow
    _append_frustum_box(kv, kf, ax_base + pitch * 0.5, kb_cy - 43.7, 0.0, 1.32, 14.8, 6.4, 13.4, 5.7)
    # Up / Down stacked half-height arrows
    _append_frustum_box(kv, kf, ax_base + pitch * 1.5, kb_cy - 36.2, 0.0, 1.32, 14.8, 6.4, 13.4, 5.7)
    _append_frustum_box(kv, kf, ax_base + pitch * 1.5, kb_cy - 43.7, 0.0, 1.32, 14.8, 6.4, 13.4, 5.7)
    # Right arrow
    _append_frustum_box(kv, kf, ax_base + pitch * 2.5, kb_cy - 43.7, 0.0, 1.32, 14.8, 6.4, 13.4, 5.7)

    deck_objs.append(mesh('MacBook · Magic Keyboard keycaps', kv, kf, keycap_mat, smooth=False))

    # Distinct Touch ID key (top-right corner: dark machined bezel + silver ring + matte glass sensor)
    deck_objs.append(round_box('MacBook · Touch ID base', (14.6, 8.8, 1.15),
                               (tid_cx, tid_cy, 0.52), keycap_mat, 1.6, 0.16, arc=3))
    deck_objs.append(cylinder('MacBook · Touch ID silver ring', 3.45, 0.45,
                              (tid_cx, tid_cy, 1.12), touch_id_ring, sides=20, edge=0.06))
    deck_objs.append(cylinder('MacBook · Touch ID sensor pad', 2.75, 0.50,
                              (tid_cx, tid_cy, 1.15), touch_id_pad, sides=20, edge=0.05))

    # Generous glass Force Touch trackpad (centered below spacebar)
    tp_y, tp_w, tp_d = -64.5, 118.0, 74.0
    deck_objs.append(round_box('MacBook · trackpad hairline seam', (tp_w + 1.6, tp_d + 1.6, 0.7),
                               (0.0, tp_y, -0.22), deck_well, 3.2, 0.12, arc=4))
    deck_objs.append(round_box('MacBook · Force Touch glass trackpad', (tp_w, tp_d, 0.78),
                               (0.0, tp_y, -0.10), trackpad_mat, 2.8, 0.16, arc=4))

    bpy.context.view_layer.update()
    for obj in deck_objs:
        obj.matrix_world = deck_tilt @ obj.matrix_world

    # 5. Signature concealed black cylindrical hinge clutch bar
    hinge_y = 95.8
    hinge_z = z_deck(hinge_y) + 1.2
    cylinder('MacBook · black clutch hinge bar', 5.2, 224.0, (0.0, hinge_y, hinge_z),
             hinge_black, axis='X', sides=20, edge=0.35)

    # 6. Ultra-slim open display lid assembly (local origin at hinge pivot, +Z up, -Y screen face)
    lid_w, lid_h, lid_t = W, 206.0, 4.1
    lid_objs = []

    # Anodized Space Gray aluminum A-lid shell (rounded corners matching base!)
    lid_shell = round_box('MacBook · aluminum A-lid shell', (lid_w, lid_h, lid_t),
                          (0.0, 0.0, lid_h * 0.5 + 1.8), alu_body, R, 0.58, axis='Y', arc=6)
    # Keep front/rear lid faces flat for crisp reflections
    for face in lid_shell.data.polygons:
        if abs(face.normal.y) > 0.99:
            face.use_smooth = False
    lid_objs.append(lid_shell)

    front_y = -lid_t * 0.5     # -2.05 mm (facing -Y front screen viewer)
    rear_y = lid_t * 0.5       # +2.05 mm (facing +Y outer A-lid back)

    # Subtle glossy dark maker emblem centered on the outer A-lid (+Y face)
    emblem_before = set(bpy.data.objects)
    emblem((0.0, rear_y + 0.04, lid_h * 0.5 + 3.0), 'rear', 38.0, emblem_dark)
    for obj in bpy.data.objects:
        if obj not in emblem_before:
            lid_objs.append(obj)

    # Slim dark glossy glass screen bezel (-Y face)
    bezel_w, bezel_h = lid_w - 3.6, lid_h - 3.2
    bezel_cz = lid_h * 0.5 + 1.8
    lid_objs.append(round_box('MacBook · dark glass display bezel', (bezel_w, bezel_h, 0.9),
                              (0.0, front_y - 0.12, bezel_cz), bezel_glass, 9.0, 0.14, axis='Y', arc=5))

    # Active display area: thin 7 mm top/side bezels, sleek 13.5 mm lower chin
    scr_w = bezel_w - 14.0
    scr_h = bezel_h - 21.0
    scr_cz = bezel_cz + 3.6
    scr_y = front_y - 0.62
    lid_objs.append(_quad_grid_display(
        'MacBook · macOS aurora display',
        scr_w, scr_h, (0.0, scr_cz), scr_y, 36, 22, _macos_wallpaper_color,
        roughness=0.52, coat=0.14, glow=0.36,
    ))

    # Floating translucent macOS Dock pill + 9 crisp colorful app icon tiles
    dock_w, dock_h = 104.0, 12.8
    dock_cz = scr_cz - scr_h * 0.5 + 9.2
    # Lower dock pill slightly darker frosted glass to harmonize with OLED aurora wallpaper
    lid_objs.append(round_box('MacBook · macOS Dock glass bar', (dock_w, dock_h, 0.36),
                              (0.0, scr_y - 0.10, dock_cz), bezel_glass, 3.6, 0.08, axis='Y', arc=4))

    icon_palette = ('2A9DF4', '4CC9F0', '4ADE80', 'F43F5E', 'FBBF24', '818CF8', '38BDF8', '94A3B8', 'FB7185')
    tiles = []
    # 9 crisp app icons centered across the Dock pill
    spacing = 10.6
    for idx, hex_col in enumerate(icon_palette):
        ix = (idx - 4) * spacing
        tiles.append((ix, dock_cz, scr_y - 0.32, 7.6, 7.6, 1.85, hex_col))
    # Subtle tiny menu bar status dots along the top edge (left brand dot + right wifi/battery pills)
    bar_cz = scr_cz + scr_h * 0.5 - 4.8
    tiles.append((-scr_w * 0.5 + 9.0, bar_cz, scr_y - 0.22, 3.6, 3.6, 1.6, 'DCE6F5'))
    tiles.append((-scr_w * 0.5 + 24.0, bar_cz, scr_y - 0.22, 11.0, 2.2, 0.9, 'B8C6DC'))
    tiles.append((-scr_w * 0.5 + 39.0, bar_cz, scr_y - 0.22, 9.0, 2.2, 0.9, 'B8C6DC'))
    tiles.append((scr_w * 0.5 - 12.0, bar_cz, scr_y - 0.22, 11.0, 2.4, 0.9, 'DCE6F5'))
    tiles.append((scr_w * 0.5 - 24.5, bar_cz, scr_y - 0.22, 6.2, 2.4, 0.9, 'B8C6DC'))
    lid_objs.append(_vcolor_tiles_mesh('MacBook · Dock icons & menu bar', tiles,
                                       roughness=0.20, coat=0.45, glow=0.55))

    # Top bezel FaceTime HD webcam lens + subtle emerald active dot
    cam_cz = lid_h - 3.6
    lid_objs.append(cylinder('MacBook · FaceTime HD lens', 1.65, 0.48, (0.0, front_y - 0.56, cam_cz),
                             webcam_glass, axis='Y', sides=16, edge=0.04))
    lid_objs.append(cylinder('MacBook · camera green LED', 0.55, 0.42, (4.8, front_y - 0.56, cam_cz),
                             webcam_led, axis='Y', sides=12, edge=0.02))

    # Pivot lid open 108 deg (reclined back 18 deg past vertical around +X: negative angle tilts top toward +Y!)
    bpy.context.view_layer.update()
    lid_angle = math.radians(-18.0)
    lid_pivot = Matrix.Translation(meters((0.0, hinge_y + 1.8, hinge_z + 0.5))) @ Matrix.Rotation(lid_angle, 4, 'X')
    for obj in lid_objs:
        obj.matrix_world = lid_pivot @ obj.matrix_world


MACBOOK_BUILDERS = {
    'macbook-m1': macbook_m1,
}

MACBOOK_HERO_VIEWS = {
    # Left-front elevated 3/4 view highlights 2x USB-C ports, front thumb notch,
    # Magic Keyboard + Touch ID, generous trackpad, and aurora macOS display!
    'macbook-m1': (-0.54, -0.79, 0.34),
}

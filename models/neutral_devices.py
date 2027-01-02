"""High-craft neutral role models: server (edge gateway), relay, and unknown.

These intentionally avoid guessing any real vendor branding or unverified port
counts while reading as precision industrial-design hardware at 100-160 px and
360-degree close-up inspection. Dimensions are in millimetres.
"""
import math

import bpy

from detail_geometry import annulus, frame, plate, skin
from relay_node import relay  # noqa: F401
from geometry import box, cylinder, lathe, material, mesh, recess, round_box


def _neutral_mats():
    return {
        'shell': material('Neutral anodized slate aluminum', '5E6876', .34, .78),
        'trim': material('Neutral brushed silver trim', '9AA3AF', .30, .82),
        'dark': material('Neutral matte charcoal polymer', '262C35', .52, .12),
        'bezel': material('Neutral satin graphite fascia', '303845', .44, .18),
        'void': material('Neutral recessed interior', '12161C', .68),
        'rubber': material('Neutral dark elastomer foot', '1D2229', .78),
        'glass': material('Neutral smoked matte glass', '1F2937', .24, coat=.45),
        'mint': material('Neutral soft mint status slit', '59D4AE', .25, glow=1.15),
        'ice': material('Neutral cool white status slit', 'BFE3F7', .25, glow=.95),
        'amber': material('Neutral muted amber indicator', 'E3A64B', .28, glow=.95),
        'cyan': material('Neutral soft cyan halo diffuser', '4BB8D6', .28, glow=1.05),
    }


def _server_mats():
    return {
        'shell': material('Server anodized slate aluminum', '758294', .24, .86),
        'trim': material('Server machined silver trim', 'B8C2D0', .20, .92),
        'dark': material('Server matte charcoal plate', '222832', .40, .38),
        'bezel': material('Server satin graphite fascia', '1C222B', .34, .44),
        'void': material('Server deep vent recess', '0B0E13', .74),
        'rubber': material('Server elastomer foot', '13171D', .78),
        'mint': material('Server emerald status bar', '38E8A2', .20, glow=1.70),
        'cyan': material('Server cyan status bar', '2DE0F0', .20, glow=1.70),
        'ice': material('Server cool white status slit', 'D6F4FF', .20, glow=1.20),
    }


def server(p):
    """Precision homelab mini-rack server chassis (neutral, zero guessed branding/ports).

    Crisp machined slate-aluminum shell, front mini-rack pull ears, horizontal intake
    louvers, subtle glowing cyan/emerald LED status bar, and clearly grounded feet.
    """
    m = _server_mats()
    w, d, h = 186.0, 194.0, 64.0
    foot_h = 6.2
    body_h = h - foot_h  # 57.8
    body_z = foot_h + body_h / 2  # 35.1

    # Four machined elastomer isolation feet with crisp aluminum collars (grounded at z=0, clearly visible).
    for x in (-78.0, 78.0):
        for y in (-78.0, 78.0):
            cylinder('Isolation foot collar', 12.2, 2.2, (x, y, foot_h - 0.5), m['trim'], sides=20, edge=.16)
            cylinder('Elastomer foot pad', 10.6, foot_h - 0.6, (x, y, (foot_h - 0.6) / 2), m['rubber'], sides=20, edge=.24)

    # Outer precision anodized slate-aluminum chassis with crisp 3.8 mm machined radii.
    skin('Edge server outer aluminum shell', [
        (w - 1.2, body_h - 1.2, 3.6, 0, body_z, -d / 2),
        (w, body_h, 4.4, 0, body_z, -d / 2 + 1.8),
        (w, body_h, 4.4, 0, body_z, d / 2 - 1.8),
        (w - 1.2, body_h - 1.2, 3.6, 0, body_z, d / 2),
    ], m['shell'], arc=3, smooth=False)

    # Recessed lower structural belly plate.
    round_box('Recessed chassis belly plate', (w - 16.0, d - 18.0, 2.2), (0, 0, foot_h + 0.4), m['dark'], 3.2, .18, arc=3)

    # Front architectural machined bezel frame with deep shadow reveal.
    front_h = d / 2 - 0.4
    round_box('Front bezel shadow reveal', (w - 6.8, body_h - 6.8, 2.2), (0, -d / 2 + 1.8, body_z),
              m['void'], 3.2, 0, axis='Y', arc=3)
    skin('Front recessed service fascia', [
        (w - 10.0, body_h - 10.0, 2.6, 0, body_z, front_h - 3.2),
        (w - 10.6, body_h - 10.6, 2.4, 0, body_z, front_h + 1.4),
    ], m['bezel'], arc=3, smooth=False)
    frame('Front fascia machined trim', w - 8.2, body_h - 8.2, 3.2, 1.4,
          (0, body_z, front_h + 1.55), 1.5, m['trim'], arc=3)

    # Precision mini-rack side mounting ears & pull handles (classic homelab rack silhouette).
    for sign in (-1, 1):
        ear_x = sign * (w / 2 + 4.8)
        plate('Front rack mounting ear', (10.6, body_h - 2.0, 3.2), (ear_x, body_z, front_h - 0.4),
              m['shell'], edge=.20)
        # Dual rack-mount slot cutouts simulated with crisp recessed dark pills
        for sz in (body_z - 16.0, body_z + 16.0):
            plate('Rack ear mounting slot', (4.6, 7.6, 1.2), (ear_x + sign * 1.4, sz, front_h + 1.3),
                  m['void'], edge=0)
        # Machined brushed silver U-pull handle mounted just inside each ear
        hx = sign * (w / 2 - 11.2)
        plate('Front pull handle upper post', (3.0, 3.6, 6.2), (hx, body_z + 15.0, front_h + 4.3), m['trim'], edge=0)
        plate('Front pull handle lower post', (3.0, 3.6, 6.2), (hx, body_z - 15.0, front_h + 4.3), m['trim'], edge=0)
        plate('Front pull handle grip bar', (3.2, 33.6, 2.6), (hx, body_z, front_h + 7.2), m['trim'], edge=.18)

    # Upper front full-span horizontal intake louver bank (crisp slats over pitch-black recess).
    louver_w = 136.0
    frame('Front intake bezel trim', louver_w + 3.2, 24.4, 1.4, 1.2, (0, 46.8, front_h + 1.75), 1.5, m['trim'], arc=2)
    plate('Front intake shadow core', (louver_w, 21.8, 1.2), (0, 46.8, front_h + 0.95), m['void'])
    for row in range(6):
        z = 37.8 + row * 3.6
        plate('Front intake louver slat', (louver_w - 1.2, 1.55, 1.4), (0, z, front_h + 1.70), m['shell'], edge=0)

    # Machined horizontal parting groove between intake array and lower status/control deck.
    plate('Front fascia parting groove', (142.0, 1.3, 0.8), (0, 32.0, front_h + 1.45), m['void'])

    # Lower precision control deck: anodized slate bar, illuminated power button, cyan/emerald LED strip.
    plate('Front lower control plate', (138.0, 18.2, 1.4), (0, 20.4, front_h + 1.45), m['shell'], edge=0)
    # Subtle blade/module seam ticks (neutral hardware cues, zero invented branding)
    for sx in (-26.0, 16.0):
        plate('Front deck seam tick', (0.9, 14.0, 0.5), (sx, 20.4, front_h + 2.15), m['void'])

    # Standby power button (left) with bright machined collar and crisp emerald pilot dot.
    cylinder('Front standby button surround', 4.8, 1.3, (-54.0, -front_h - 1.7, 20.4), m['trim'], axis='Y', sides=20, edge=.14)
    cylinder('Front standby button cap', 3.4, 1.5, (-54.0, -front_h - 1.9, 20.4), m['dark'], axis='Y', sides=20, edge=.16)
    plate('Front power slit', (2.6, 1.1, 0.55), (-44.0, 20.4, front_h + 2.15), m['mint'])

    # Glowing cyan/emerald LED status bar (right) recessed cleanly inside dark channel.
    plate('Front activity bar recess', (44.0, 3.4, 0.75), (41.0, 20.4, front_h + 2.02), m['void'])
    for k, (sx, sw, col) in enumerate((
        (24.5, 8.5, m['cyan']),
        (35.0, 8.5, m['mint']),
        (45.5, 8.5, m['cyan']),
        (55.5, 6.0, m['ice']),
    )):
        plate(f'Front LED status segment {k}', (sw, 1.35, 0.65), (sx, 20.4, front_h + 2.24), col)

    # Top thermal exhaust louver deck + twin precision reinforcement grooves.
    top_z = h
    frame('Top exhaust frame trim', 124.0, 54.0, 2.2, 1.6, (0, 36.0, top_z + 0.45), 1.1, m['trim'], axis='Z', arc=2)
    plate('Top exhaust shadow core', (120.4, 50.4, 0.8), (0, 36.0, top_z + 0.12), m['void'], axis='Z')
    for row in range(7):
        y = 15.0 + row * 7.0
        plate('Top exhaust louver slat', (118.4, 2.6, 1.0), (0, y, top_z + 0.45), m['shell'], axis='Z')
    for gx in (-68.0, 68.0):
        plate('Top machined accent groove', (1.2, 132.0, 0.45), (gx, 8.0, top_z + 0.08), m['void'], axis='Z')
    plate('Top front parting line', (w - 48.0, 1.1, 0.45), (0, -58.0, top_z + 0.08), m['void'], axis='Z')

    # Symmetrical sleek side louver vents aligned with the mini-rack height.
    for sign in (-1, 1):
        side_x = sign * (w / 2)
        frame('Side intake bezel', 92.0, 16.4, 1.4, 1.1, (16.0, 36.0, side_x + sign * 0.35), 1.0, m['trim'], axis='X', arc=2)
        plate('Side intake shadow core', (89.4, 13.8, 0.7), (16.0, 36.0, side_x + sign * 0.05), m['void'], axis='X')
        for r in range(8):
            plate('Side intake louver', (2.2, 12.6, 0.9), (-21.0 + r * 10.6, 36.0, side_x + sign * 0.42),
                  m['shell'], axis='X')
        for y in (-72.0, 72.0):
            cylinder('Side chassis fastener', 1.8, 0.8, (side_x + sign * 0.12, y, 16.5),
                     m['trim'], axis='X', sides=10, edge=0)

    # Neutral rear service & thermal backplane (fan exhaust + modular blanking plate + lower slots).
    rear_h = d / 2 - 0.4
    plate('Rear shadow collar', (w - 7.4, body_h - 7.4, 1.8), (0, body_z, -rear_h + 0.9), m['void'])
    plate('Rear brushed steel backplane', (w - 10.6, body_h - 10.6, 2.0), (0, body_z, -rear_h - 0.35), m['dark'])
    frame('Rear backplane outer trim', w - 9.0, body_h - 9.0, 3.0, 1.3,
          (0, body_z, -rear_h - 0.85), 1.0, m['trim'], arc=3)

    # Rear circular exhaust fan guard (44 mm) with 6 angled blades and 2 wire rings.
    fan_x, fan_z = 42.0, 36.5
    cylinder('Rear fan recess ring', 20.8, 1.6, (fan_x, rear_h + 0.75, fan_z), m['void'], axis='Y', sides=24, edge=0)
    cylinder('Rear fan hub', 6.4, 1.9, (fan_x, rear_h + 0.95, fan_z), m['bezel'], axis='Y', sides=16, edge=.18)
    for b in range(6):
        a = b * math.tau / 6
        blade = box('Rear fan blade', (12.2, 1.0, 4.2), (0, rear_h + 0.95, 0), m['shell'])
        blade.rotation_euler = (0.36, a, 0)
        blade.location = ((fan_x + 11.8 * math.cos(a)) * 0.001, (rear_h + 0.95) * 0.001,
                          (fan_z + 11.8 * math.sin(a)) * 0.001)
    for ring_r in (11.2, 18.2):
        ring_pts = [(ring_r - .55, 0), (ring_r + .55, 0), (ring_r + .55, 1.0), (ring_r - .55, 1.0)]
        n = 24
        verts = [(fan_x + rr * math.cos(math.tau * i / n), rear_h + 1.5 + zz,
                  fan_z + rr * math.sin(math.tau * i / n)) for rr, zz in ring_pts for i in range(n)]
        faces = []
        for l in range(len(ring_pts)):
            a, b = l * n, ((l + 1) % len(ring_pts)) * n
            faces.extend((a + i, a + (i + 1) % n, b + (i + 1) % n, b + i) for i in range(n))
        mesh('Rear fan guard wire ring', verts, faces, m['trim'], smooth=True)
    for angle in (0, math.pi / 2):
        brace = box('Rear fan guard strut', (40.5, 1.0, 1.2), (fan_x, rear_h + 1.9, fan_z), m['trim'])
        brace.rotation_euler.y = angle

    # Left rear neutral modular I/O blanking cover with corner fasteners (no invented port counts).
    frame('Rear blanking plate trim', 68.0, 34.0, 1.8, 1.2, (-38.0, 36.5, -rear_h - 1.05), 1.1, m['trim'], arc=2)
    plate('Rear blanking plate', (65.4, 31.4, 1.3), (-38.0, 36.5, -rear_h - 1.15), m['shell'])
    for sx in (-27.0, 27.0):
        for sz in (-11.5, 11.5):
            cylinder('Blanking plate screw', 1.6, 0.85, (-38.0 + sx, rear_h + 1.85, 36.5 + sz),
                     m['dark'], axis='Y', sides=10, edge=0)

    # Lower rear horizontal exhaust louvers.
    for i in range(10):
        plate('Rear lower exhaust louver', (7.2, 4.4, 1.0), (-54.0 + i * 12.0, 13.5, -rear_h - 1.05),
              m['void'])


def unknown(p):
    """Refined neutral unidentified-device enclosure (replaces old soap-bar puck)."""
    m = _neutral_mats()

    # Grounded chamfered elastomer bumper plinth.
    round_box('Unknown base rubber plinth', (88.0, 78.0, 5.8), (0, 0, 2.9), m['rubber'], 14.0, 1.1, arc=7)
    round_box('Unknown lower brushed collar', (92.0, 82.0, 2.4), (0, 0, 6.2), m['trim'], 15.0, .45, arc=7)

    # Lower charcoal body shell.
    round_box('Unknown lower housing shell', (94.0, 84.0, 14.0), (0, 0, 13.8), m['bezel'], 16.0, 1.0, arc=7)
    # Recessed equatorial parting groove (360-degree crisp shadow break).
    round_box('Unknown equatorial shadow band', (90.5, 80.5, 2.4), (0, 0, 21.3), m['void'], 14.5, .25, arc=7)
    # Upper anodized slate cap with chamfered shoulder.
    round_box('Unknown upper aluminum cap', (94.0, 84.0, 17.6), (0, 0, 30.6), m['shell'], 16.0, 2.2, arc=7)

    # Recessed brushed-rim top observation glass inlay (signals neutral placeholder cleanly).
    frame('Unknown top deck trim ring', 66.0, 54.0, 13.0, 2.1, (0, 0, 39.85), 1.4, m['trim'], axis='Z', arc=6)
    round_box('Unknown matte smoked deck inlay', (62.0, 50.0, 1.6), (0, 0, 39.0), m['glass'], 11.2, .45, arc=6)
    # Minimalist recessed crosshair / blank-slate notch in center (clean geometric mark, no UI text!).
    round_box('Unknown center matte emblem ring', (18.0, 18.0, 0.7), (0, 0, 39.9), m['trim'], 9.0, .2, arc=6)
    round_box('Unknown center matte core', (13.6, 13.6, 0.8), (0, 0, 39.98), m['dark'], 6.8, .15, arc=6)

    # Front recessed status slot with three subtle amber slits ("pending / unidentified" cue).
    plate('Unknown front indicator bezel', (42.0, 9.2, 2.6), (0, 21.3, 42.1), m['trim'], edge=.55)
    plate('Unknown front indicator well', (38.0, 6.4, 2.0), (0, 21.3, 42.9), m['void'], edge=.35)
    for x in (-10.5, 0.0, 10.5):
        plate('Unknown amber status bar', (6.4, 2.1, 1.0), (x, 21.3, 43.7), m['amber'], edge=.25)

    # Left & right recessed acoustic/cooling vent slots so every angle reads crisp.
    for sign in (-1, 1):
        plate('Unknown side vent recess', (40.0, 5.2, 1.4), (0, 21.3, 47.0 * sign), m['void'], axis='X', edge=.25)
        for offset in (-14.0, -7.0, 0.0, 7.0, 14.0):
            plate('Unknown side vent rib', (1.8, 4.4, 1.2), (offset, 21.3, 47.25 * sign), m['trim'], axis='X', edge=.15)

    # Clean rear subtle louver grille recess (neutral, no guessed port count).
    plate('Unknown rear recess plate', (50.0, 11.5, 1.8), (0, 20.5, -42.0), m['dark'], edge=.45)
    for x in range(-18, 20, 6):
        plate('Unknown rear cooling slot', (2.2, 7.2, 1.2), (x, 20.5, -42.6), m['void'], edge=.12)

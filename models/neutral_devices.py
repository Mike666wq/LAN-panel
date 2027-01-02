"""High-craft neutral role models: server (edge gateway), relay, and unknown.

These intentionally avoid guessing any real vendor branding or unverified port
counts while reading as precision industrial-design hardware at 100-160 px and
360-degree close-up inspection. Dimensions are in millimetres.
"""
import math

import bpy

from detail_geometry import annulus, frame, plate, skin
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


def server(p):
    """Neutral compact Linux host / edge gateway chassis (used for mint).

    Intentionally avoids multi-bay NAS drive sleds or guessed vendor branding/ports,
    reading cleanly as a machined desktop compute appliance under the 10k-tri budget.
    """
    m = _neutral_mats()
    w, d, h = 168.0, 196.0, 78.0
    foot_h = 5.2
    body_h = h - foot_h  # 72.8
    body_z = foot_h + body_h / 2  # 41.6

    # Four machined elastomer isolation feet with brushed collars (low-poly, crisp silhouette).
    for x in (-62.0, 62.0):
        for y in (-72.0, 72.0):
            cylinder('Isolation foot collar', 11.4, 1.8, (x, y, foot_h - 0.5), m['trim'], sides=20, edge=.18)
            cylinder('Elastomer foot pad', 9.8, foot_h - 0.6, (x, y, (foot_h - 0.6) / 2), m['rubber'], sides=20, edge=.35)

    # Outer wrap-around anodized slate-aluminum unibody shell.
    skin('Edge server outer aluminum shell', [
        (w - 1.4, body_h - 1.4, 8.0, 0, body_z, -d / 2),
        (w, body_h, 9.0, 0, body_z, -d / 2 + 2.4),
        (w, body_h, 9.0, 0, body_z, d / 2 - 2.4),
        (w - 1.4, body_h - 1.4, 8.0, 0, body_z, d / 2),
    ], m['shell'], arc=5, smooth=True)

    # Recessed lower structural belly plate.
    round_box('Recessed chassis belly plate', (w - 14.0, d - 16.0, 2.4), (0, 0, foot_h + 0.5), m['dark'], 5.5, .25, arc=4)

    # Front architectural fascia: recessed satin graphite bezel framed by brushed silver trim.
    front_h = d / 2 - 0.5
    round_box('Front bezel shadow reveal', (w - 8.4, body_h - 8.4, 2.6), (0, -d / 2 + 2.2, body_z),
              m['void'], 6.6, .14, axis='Y', arc=4)
    skin('Front recessed service fascia', [
        (w - 11.2, body_h - 11.2, 5.8, 0, body_z, front_h - 3.6),
        (w - 12.0, body_h - 12.0, 5.4, 0, body_z, front_h + 1.2),
    ], m['bezel'], arc=4, smooth=True)
    frame('Front fascia brushed trim', w - 9.8, body_h - 9.8, 6.4, 1.45,
          (0, body_z, front_h + 1.35), 1.4, m['trim'], arc=4)

    # Upper front linear intake louver band (crisp horizontal slats over shadow core — no heavy diamond mesh).
    frame('Front intake bezel trim', 136.0, 22.8, 2.0, 1.2, (0, 57.5, front_h + 1.5), 1.6, m['trim'], arc=2)
    plate('Front intake shadow core', (133.2, 20.0, 1.2), (0, 57.5, front_h + 0.85), m['void'])
    for row in range(5):
        z = 49.9 + row * 3.8
        plate('Front intake louver slat', (132.4, 1.45, 1.35), (0, z, front_h + 1.55), m['shell'], edge=.14)

    # Mid horizontal machined parting line separating intake from clean lower control deck.
    plate('Front fascia parting groove', (138.0, 1.4, 0.8), (0, 40.5, front_h + 1.25), m['void'])

    # Lower neutral compute control deck (clean anodized panel + standby button + subtle status light-pipe).
    plate('Front lower control plate', (134.0, 21.5, 1.5), (0, 25.0, front_h + 1.25), m['shell'], edge=.35)
    cylinder('Front standby button surround', 5.0, 1.3, (-51.0, -front_h - 1.55, 25.0), m['trim'], axis='Y', sides=20, edge=.18)
    cylinder('Front standby button cap', 3.7, 1.5, (-51.0, -front_h - 1.75, 25.0), m['dark'], axis='Y', sides=20, edge=.22)
    plate('Front power slit', (2.8, 1.0, 0.55), (-40.5, 25.0, front_h + 1.95), m['mint'], edge=.10)
    # Recessed neutral status bar at right (power / link / activity — no brand or port claims).
    plate('Front activity bar recess', (32.0, 3.0, 0.7), (42.0, 25.0, front_h + 1.85), m['void'], edge=.15)
    for k, col in enumerate((m['mint'], m['ice'], m['mint'])):
        plate('Front indicator slit', (5.4, 1.2, 0.65), (32.0 + k * 10.0, 25.0, front_h + 2.05), col, edge=.10)

    # Top thermal exhaust deck: recessed linear louver channel near rear of top cap.
    top_z = h
    frame('Top exhaust frame trim', 118.0, 56.0, 3.6, 1.8, (0, 34.0, top_z + 0.55), 1.3, m['trim'], axis='Z', arc=3)
    plate('Top exhaust shadow core', (114.0, 52.0, 0.9), (0, 34.0, top_z + 0.15), m['void'], axis='Z')
    for row in range(7):
        y = 13.0 + row * 7.0
        plate('Top exhaust louver slat', (112.0, 2.4, 1.1), (0, y, top_z + 0.55), m['dark'], axis='Z', edge=.14)
    plate('Top front accent groove', (w - 28.0, 1.2, 0.45), (0, -56.0, top_z + 0.1), m['dark'], axis='Z')

    # Left & right symmetrical side intake louver pockets.
    for sign in (-1, 1):
        side_x = sign * (w / 2)
        frame('Side intake bezel', 86.0, 20.0, 2.6, 1.3, (16.0, 44.0, side_x + sign * 0.4), 1.1, m['trim'], axis='X', arc=2)
        plate('Side intake shadow core', (83.2, 17.2, 0.7), (16.0, 44.0, side_x + sign * 0.1), m['void'], axis='X')
        for r in range(8):
            plate('Side intake louver', (2.0, 15.6, 0.95), (-19.0 + r * 10.0, 44.0, side_x + sign * 0.48),
                  m['shell'], axis='X', edge=.14)
        for y in (-74.0, 74.0):
            cylinder('Side chassis fastener', 2.0, 0.8, (side_x + sign * 0.12, y, 18.0),
                     m['trim'], axis='X', sides=12, edge=.12)

    # Neutral rear service & thermal backplane (fan exhaust + blank modular cover + lower vent relief).
    rear_h = d / 2 - 0.5
    plate('Rear shadow collar', (w - 8.6, body_h - 8.6, 2.0), (0, body_z, -rear_h + 1.0), m['void'], edge=.25)
    plate('Rear brushed steel backplane', (w - 11.4, body_h - 11.4, 2.2), (0, body_z, -rear_h - 0.4), m['dark'], edge=.45)
    frame('Rear backplane outer trim', w - 10.2, body_h - 10.2, 6.2, 1.4,
          (0, body_z, -rear_h - 0.95), 1.1, m['trim'], arc=4)

    # Rear circular exhaust fan guard (56 mm) with 6 angled blades and 2 wire rings.
    fan_x, fan_z = 36.0, 46.5
    cylinder('Rear fan recess ring', 24.5, 1.8, (fan_x, rear_h + 0.8, fan_z), m['void'], axis='Y', sides=24, edge=.2)
    cylinder('Rear fan hub', 7.6, 2.0, (fan_x, rear_h + 1.0, fan_z), m['bezel'], axis='Y', sides=18, edge=.25)
    for b in range(6):
        a = b * math.tau / 6
        blade = box('Rear fan blade', (14.5, 1.1, 5.0), (0, rear_h + 1.0, 0), m['shell'], .14, 1)
        blade.rotation_euler = (0.36, a, 0)
        blade.location = ((fan_x + 14.0 * math.cos(a)) * 0.001, (rear_h + 1.0) * 0.001,
                          (fan_z + 14.0 * math.sin(a)) * 0.001)
    for ring_r in (13.0, 21.5):
        ring_pts = [(ring_r - .65, 0), (ring_r + .65, 0), (ring_r + .65, 1.2), (ring_r - .65, 1.2)]
        n = 24
        verts = [(fan_x + rr * math.cos(math.tau * i / n), rear_h + 1.65 + zz,
                  fan_z + rr * math.sin(math.tau * i / n)) for rr, zz in ring_pts for i in range(n)]
        faces = []
        for l in range(len(ring_pts)):
            a, b = l * n, ((l + 1) % len(ring_pts)) * n
            faces.extend((a + i, a + (i + 1) % n, b + (i + 1) % n, b + i) for i in range(n))
        mesh('Rear fan guard wire ring', verts, faces, m['trim'], smooth=True)
    for angle in (0, math.pi / 2):
        brace = box('Rear fan guard strut', (48.0, 1.1, 1.4), (fan_x, rear_h + 2.1, fan_z), m['trim'], .12, 1)
        brace.rotation_euler.y = angle

    # Left rear neutral modular I/O blanking cover with corner fasteners (no invented port counts).
    frame('Rear blanking plate trim', 62.0, 44.0, 2.8, 1.3, (-34.0, 46.5, -rear_h - 1.15), 1.2, m['trim'], arc=2)
    plate('Rear blanking plate', (59.2, 41.2, 1.4), (-34.0, 46.5, -rear_h - 1.25), m['shell'], edge=.3)
    for sx in (-24.5, 24.5):
        for sz in (-16.0, 16.0):
            cylinder('Blanking plate screw', 1.7, 0.9, (-34.0 + sx, rear_h + 2.0, 46.5 + sz),
                     m['dark'], axis='Y', sides=10, edge=.12)

    # Lower rear linear exhaust strip.
    for i in range(9):
        plate('Rear lower exhaust louver', (6.2, 5.2, 1.0), (-48.0 + i * 12.0, 16.5, -rear_h - 1.15),
              m['void'], edge=.10)


def relay(p):
    """Sleek neutral cylindrical network relay node with chimney ventilation & recessed rear cable channel."""
    m = _neutral_mats()
    sides = 44

    # Weighted stepped elastomer pedestal base with clean beveled ground contact.
    base = lathe('Relay elastomer base', [
        (37.5, 0.0), (41.5, 0.5), (43.8, 2.2), (44.0, 5.2), (42.8, 7.6), (39.5, 8.6), (35.0, 8.6),
    ], m['rubber'], sides)

    # Brushed aluminum lower collar flange resting cleanly on base.
    collar = lathe('Relay lower brushed collar', [
        (35.0, 8.2), (41.6, 8.2), (42.4, 9.5), (42.4, 13.0), (41.0, 14.2), (35.0, 14.2),
    ], m['trim'], sides)

    # Deep recessed 360-degree lower convection intake with slender radial vanes.
    lathe('Relay lower intake core', [
        (33.0, 13.4), (33.6, 14.2), (33.6, 29.5), (32.5, 30.2),
    ], m['void'], sides)
    for i in range(24):
        a = i * math.tau / 24
        # Keep the rear cable-routing sector (around +Y, a ≈ pi/2) open for the continuous cable channel.
        if abs(math.atan2(math.sin(a - math.pi / 2), math.cos(a - math.pi / 2))) < 0.24:
            continue
        fin = box('Relay intake vane', (1.4, 5.6, 15.2), (0, 0, 22.0), m['dark'], .15, 1)
        fin.rotation_euler.z = a
        fin.location = (36.8 * math.cos(a) * 0.001, 36.8 * math.sin(a) * 0.001, 0.022)

    # Precision machined main cylindrical housing (refined architectural taper).
    body = lathe('Relay anodized main housing', [
        (33.0, 29.6), (40.2, 29.6), (41.5, 31.2), (41.2, 56.0),
        (39.8, 86.0), (38.8, 108.5), (37.2, 110.2), (33.0, 110.2),
    ], m['shell'], sides)

    # Subtle vertical front spine seam with recessed status slit light-pipe.
    plate('Relay front status bezel', (6.4, 24.0, 2.2), (0, 68.0, 40.4), m['dark'], edge=.55)
    plate('Relay front status light slit', (2.6, 17.5, 1.8), (0, 68.0, 41.35), m['cyan'], edge=.40)

    # Subtle parting channel around upper halo crown.
    lathe('Relay crown shadow reveal', [
        (34.5, 109.8), (36.8, 110.2), (36.8, 113.2), (34.5, 113.6),
    ], m['void'], sides)

    # Soft diffused 360-degree halo light-pipe ring (distinctive relay beacon cue).
    lathe('Relay diffused status halo', [
        (35.8, 112.8), (37.5, 113.2), (37.9, 114.8), (37.5, 116.4), (35.8, 116.8),
    ], m['cyan'], sides)

    # Upper matte charcoal crown cap with chamfered aluminum rim.
    lathe('Relay upper crown body', [
        (33.5, 116.4), (38.2, 116.6), (38.8, 118.2), (38.6, 126.5),
        (36.8, 130.5), (33.0, 131.8), (27.5, 131.8), (26.5, 126.8),
    ], m['dark'], sides)
    annulus('Relay crown brushed accent ring', [
        (27.0, 131.4), (32.4, 131.4), (32.6, 132.2), (28.0, 132.5), (27.0, 132.2),
    ], m['trim'], sides)

    # Deep recessed radial top chimney exhaust grille (slender concentric louver rings + center medallion).
    lathe('Relay top exhaust core', [(0.1, 125.4), (27.6, 125.4), (27.6, 128.0), (0.1, 128.0)], m['void'], 32)
    for ring_r in (10.5, 16.5, 22.5):
        annulus('Relay top exhaust ring', [
            (ring_r - 0.85, 129.2), (ring_r + 0.85, 129.2),
            (ring_r + 0.78, 131.6), (ring_r - 0.78, 131.6),
        ], m['bezel'], 32)
    lathe('Relay top center medallion', [(0.1, 127.8), (6.0, 127.8), (6.0, 131.4), (5.0, 132.0), (0.1, 132.0)],
          m['shell'], 28)
    for i in range(6):
        a = i * math.pi / 3
        spoke = box('Relay top vent spoke', (56.0, 1.35, 2.2), (0, 0, 130.2), m['bezel'], .14, 1)
        spoke.rotation_euler.z = a

    # Genuine recessed rear cable-management system:
    # 1) Recessed base cable-exit tunnel cut cleanly through elastomer base & lower collar so cables exit flush.
    exit_cutter = box('Relay rear base cable tunnel tool', (13.6, 18.0, 14.4), (0, 38.0, 6.8), None)
    recess(base, exit_cutter)
    recess(collar, exit_cutter)
    box('Relay rear base cable tunnel liner', (14.4, 10.5, 13.6), (0, 32.5, 7.2), m['void'])

    # 2) Continuous recessed vertical cable-routing channel carved into the tapered rear housing wall.
    channel_cutter = box('Relay rear cable channel tool', (12.6, 8.6, 62.0), (0, 41.2, 60.0), None)
    channel_cutter.rotation_euler.x = -0.036
    recess(body, channel_cutter)
    # Dark recessed channel backwall & neutral top service bay liner seated inside the carved channel.
    liner = box('Relay rear cable channel liner', (13.2, 2.4, 62.4), (0, 36.2, 60.0), m['void'])
    liner.rotation_euler.x = -0.036
    bay = box('Relay rear recessed service bay', (11.8, 3.2, 16.0), (0, 37.0, 79.0), m['dark'], .25, 1)
    bay.rotation_euler.x = -0.036
    # Continuous dark bridge through the lower intake sector connecting upper channel to base cable tunnel.
    box('Relay rear lower cable guide wall', (12.6, 3.6, 17.0), (0, 34.4, 21.8), m['dark'], .2, 1)
    # Two brushed aluminum horizontal cable-retention bridge clips spanning the recessed channel.
    for clip_z, clip_y in ((40.0, 39.2), (58.0, 38.6)):
        clip = box('Relay rear cable retention clip', (14.2, 1.8, 3.4), (0, clip_y, clip_z), m['trim'], .22, 1)
        clip.rotation_euler.x = -0.036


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

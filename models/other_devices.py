"""Reference-based models of additional LAN devices and three neutral placeholders."""
import math

import bpy
from mathutils import Matrix

from detail_geometry import annulus, curved_cord, frame, marks, perforate, plate, pocket, skin
from geometry import box, cylinder, lathe, linear, material, mesh, meters, recess, rod, round_box


def switch(p):
    # NETGEAR GS105v5: blue flanged steel, power at left, shielded 4+1 front jack bank.
    blue = material('GS105 blue powder coat', '334A72', .40)
    dark_blue = material('GS105 folded steel edge', '273750', .52)
    nickel = material('Satin nickel jack shield', '888573', .45, .60)
    label = material('GS105 white silkscreen', 'DCDFDF', .64)
    off_green = material('Unlit green LED plastic', '335549', .34)
    lid = skin('Folded GS105 blue steel cover', [
        (100.2, 93.3, 1.7, 0, 0, 2.5), (101, 94, 1.7, 0, 0, 4.5),
        (101, 94, 1.7, 0, 0, 25.1), (98.8, 92, 1.3, 0, 0, 26.8)], blue, axis='Z', arc=2)
    box('Underside removable chassis pan', (96.3, 91, 2.25), (0, 0, 2.6), dark_blue, .72, 1)
    for x in (-39, 39):
        for y in (-34, 34):
            box('Desk isolation foot', (10, 10, 1.75), (x, y, .88), p['rubber'], 1.2, 1)
    panel = plate('Separate blue inset faceplate', (98.8, 21.9, 1.25), (0, 13.8, 47.2), blue, edge=.38)
    shields = [plate('Combined shield around jack bank', (w, 13.4, .5),
                     (bank, 12.22, 48.0), nickel, edge=.2)
               for bank, w in ((-3.58, 64.5), (37.8, 15.6))]

    for i, x in enumerate((-27.5, -11.55, 4.4, 20.35, 37.8)):
        # Wider plug throat plus the lower latch cut-out; the gold spring contacts sit inside.
        depth = 8.8
        tool = plate('RJ45 mouth cutter', (13.8, 9.0, depth + 3), (x, 12.7, 44.7), None, edge=.34)
        latch = plate('RJ45 latch cutter', (6.1, 3.2, depth + 3), (x, 8.0, 44.7), None, edge=.3)
        for body in (lid, panel, shields[i == 4]):
            recess(body, tool)
            recess(body, latch)
        plate('Deep RJ45 housing rear wall', (13.85, 9.1, 1.3), (x, 12.48, 39.0), p['void'])
        plate('Black RJ45 contact shelf', (10.3, 1.1, 5.6), (x, 10.5, 41.9), p['rubber'])
        for j in range(8):
            plate('Gold contact', (.28, .27, 5.4), (x + (j - 3.5) * .94, 11.15, 42.0), p['gold'])
        for j, side in enumerate((-1, 1)):
            plate('RJ45 link light pipe', (3.25, 1.15, .68), (x + 4.55 * side, 18.05, 48.26),
                  p['mint'] if (i + j) % 4 != 2 else off_green, edge=.13)
    plate('Independent power LED', (3.8, 1.7, .58), (-44.3, 10.5, 47.96), p['mint'], edge=.16)
    marks('GS105 face silkscreen', [('NETGEAR', -45.9, 20.2, 3), ('GS105', 36, 20.2, 2.55)] +
          [(str(i), x - .65, 4.1, 1.85) for i, x in enumerate((-27.5, -11.55, 4.4, 20.35, 37.8), 1)],
          47.853, label, axis='Y', weight=.13)
    marks('Head cover product marking', [('NETGEAR', -32, 5, 3.1), ('GS105', 10, 5, 2.4)], 26.827, label, weight=.12)
    for side in (-1, 1):
        for y in range(-31, 34, 6):
            pocket('Side punched cooling slot', lid, (y, 14.4, 50.5 * side), (1.25, 12.1), 1.9,
                   dark_blue, axis='X', inward=-side)
    pocket('Rear inset DC jack recess', lid, (33.5, 12.4, -46.99), (10.2, 8.7), 2.7, p['void'], inward=1)
    cylinder('Rear power jack collar', 3.15, 1.3, (33.5, 45.1, 12.4), p['panel'], axis='Y', sides=18, edge=.3)
    cylinder('Rear DC socket center', 1.93, .45, (33.5, 45.77, 12.4), p['void'], axis='Y', sides=16, edge=0)


def access_point(p):
    # UAP-AC-LITE (160×31.45): not the square first AC or the wider AC Pro.
    radome = material('Warm white UniFi radome', 'F2F1EC', .47)
    base_mat = material('White UniFi underside molding', 'E2E2DB', .62)
    cavity = material('Recessed mount shade', 'A9AFAC', .76)
    blue = material('UniFi thin blue status light', '58A7EE', .32, glow=.50)
    shade = material('UniFi center molded mark', 'D0D3CE', .59)
    # Continuous lower shell with a recessed open bottom and discrete retained bracket tabs.
    lower = annulus('Shallow white base turned into an underside cavity', [
        (73.4, 0), (75.4, 0), (78.7, 1.65), (80, 4.5), (80, 8.8), (77.4, 10.15),
        (68, 8.1), (59, 6.0), (51.2, 3.1), (51, .8), (73.4, .35)], base_mat, 64)
    lathe('Parting line around the radome', [(78.9, 7.75), (79.92, 8.4), (80, 8.85)], cavity, 64)
    lathe('Optically smooth convex shallow radome', [
        (79.2, 8.62), (80, 9.0), (79.65, 12.05), (77.4, 16.35), (72, 21.1),
        (63, 25.45), (52, 28.72), (40, 30.45), (33.7, 30.9)], radome, 64)
    lathe('Circular light-pipe concealed under rim', [(33.8, 29.5), (33.9, 30.83), (33.1, 31.24), (32.05, 31.28)], blue, 64)
    lathe('Flush inner disk', [(32.1, 30.22), (32.1, 31.04), (31.5, 31.37), (17, 31.45)], radome, 64)
    marks('Soft molded U mark', [('U', -3.0, -5.1, 10.5)], 31.47, shade, weight=.21)
    track = annulus('Recessed underside mounting track', [(49, 4.2), (53.5, 3.65), (54, 5.2),
                    (54, 6.0), (51, 6.0), (49, 4.8)], cavity, 48)
    back = lathe('Recessed central backing disk', [(49.9, 3.72), (51.1, 4.28), (51.1, 8.7)], base_mat, 48)
    for angle in (.52, 2.40, 3.65, 5.76):
        tab = box('Bayonet mount engagement tab', (11, 6, 2.2),
                  (53 * math.cos(angle), 53 * math.sin(angle), 2.9), base_mat, .50, 1)
        tab.rotation_euler.z = angle + math.pi / 2
    trough = box('Open U-channel routing tool', (29, 49, 11.3), (.4, -51.5, 2.5), None, 2.2, 1)
    for piece in (lower, track, back):
        recess(piece, trough)
    box('Recessed cable trough floor', (30.1, 49, .95), (.4, -51.5, 8.38), cavity, .45, 1)
    jack = plate('PoE recessed jack shield', (19.5, 7.4, 3.7), (-.5, 4.85, 29.05), p['steel'], edge=.18)
    pocket('Single PoE jack plug throat', jack, (-.5, 4.64, 30.88), (14.7, 5.9), 2.7,
           p['void'], pin=p['gold'])
    cylinder('Reset pin recess', .85, .5, (-11.2, -30.75, 4.2), p['panel'], axis='Y', sides=12, edge=.10)
    box('Cable notch cover seam', (10, 5.9, .55), (0, -73.0, .29), cavity, .5, 1)


def laptop(p):
    # Lenovo T460 User Guide, ch. 1, front/left/right figures; 339×232.5 mm PSREF.
    magnesium = material('Graphite magnesium · matte shell', '34383C', .49)
    deck_mat = material('Fine soft-touch graphite', '303338', .63)
    key_mat = material('Molded concave keycaps', '282A2C', .59)
    legends = material('Warm white keyboard ink', 'CFD2CD', .72)
    red = material('ThinkPad TrackPoint red', 'D62231', .66)
    display_mat = material('Powered-off anti-glare LCD', '282E37', .37, coat=.22)
    base = skin('T460 base · stepped magnesium sidewall', [
        (328, 224, 6, 0, 1, 1.6), (336, 230, 6, 0, 0, 5.0),
        (339, 232.5, 6, 0, 0, 9.0), (339, 232.5, 6, 0, 0, 14.9),
        (336, 230, 6, 0, 0, 16.1)], magnesium, axis='Z', arc=4)
    top = skin('Palm-rest and keyboard deck', [(336, 230, 6, 0, 0, 15.8),
               (337, 231, 6, 0, 0, 16.4), (335, 229, 6, 0, 0, 17.8)], deck_mat, axis='Z', arc=4)
    recess(top, plate('Keyboard depression cutter', (296, 108, 3.2), (0, 37, 18.2), None, axis='Z', edge=.45))
    plate('Keyboard backing inside recess', (296.06, 108.06, .65), (0, 37, 16.15), p['void'], axis='Z')
    rows = (
        tuple((s, 1) for s in 'E 1 2 3 4 5 6 7 8 9 0 - + H E D'.split()),
        tuple((s, 1) for s in '1 2 3 4 5 6 7 8 9 0 - +'.split()) + (('B', 1.8),),
        (('TAB', 1.45),) + tuple((s, 1) for s in 'Q W E R T Y U I O P'.split()) + (('-', 1), ('+', 1), ('/', 1.35)),
        (('CAPS', 1.7),) + tuple((s, 1) for s in 'A S D F G H J K L'.split()) + (('.', 1), ('/', 1), ('ENTER', 2.1)),
        (('SHIFT', 2.15),) + tuple((s, 1) for s in 'Z X C V B N M'.split()) + (('.', 1), ('.', 1), ('/', 1), ('SHIFT', 2.65)),
        (('FN', 1), ('CTRL', 1.25), ('W', 1.15), ('ALT', 1.14), ('', 5.15), ('ALT', 1.12),
         ('P', .8), ('<', .75), ('V', .75), ('>', .75)),
    )
    legend_rows = {}
    g_center = None
    for row, layout in enumerate(rows):
        step = 291 / sum(w for _, w in layout)
        x = -145.5
        y = (84, 69, 50, 31, 12, -7)[row]
        cap_d = 9.5 if row == 0 else 16.4
        for label, units in layout:
            w = step * units - 1.7
            c = x + step * units / 2
            x += step * units
            skin('Sculpted key ' + (label or 'Space'), [
                (w, cap_d, 1.45, c, y, 16.43), (w - .45, cap_d - .55, 1.75, c, y, 18.2),
                (w - 2.2, cap_d - 3, 1.8, c, y, 18.03)], key_mat, axis='Z', arc=1, smooth=True)
            if label and label not in '<>':
                legend_rows.setdefault(row, []).append((label, c - w / 2 + 2.2, y + (.1 if row == 0 else 1.2),
                                                       1.74 if len(label) < 2 else 1.36))
            if row == 3 and label == 'G':
                g_center = c
    for row, entries in legend_rows.items():
        marks('Key legends · row ' + str(row + 1), entries, 18.125, legends, weight=.15)
    nub_x = g_center + 9
    rod('TrackPoint stem', (nub_x, 21, 16.5), (nub_x, 21, 19.5), 2.1, p['rubber'], sides=12, edge=0)
    cylinder('Red TrackPoint cap', 3.45, 1.9, (nub_x, 21, 20), red, sides=20, edge=.37)
    skin('Inset ClickPad from one sheet', [(103, 58, 3.8, -7, -71, 17.73),
         (102, 57, 3.8, -7, -71, 18.01)], p['dark'], axis='Z', arc=3)
    for x, w, name in ((-45, 33, 'Left'), (-7, 38, 'Scroll'), (31, 33, 'Right')):
        box(name + ' physical TrackPoint button', (w, 11, 1.1), (x, -35.7, 18.10), key_mat, .58, 1)
        if name != 'Scroll':
            box(name + ' TrackPoint red lip', (w - 2, .85, .32), (x, -40.46, 18.59), red)
        else:
            for ridge in range(3):
                box('Middle-button tactile ridge', (7.1, .42, .26), (x, -36.0 + ridge * 1.3, 18.74), p['gray'])
    box('Fingerprint reader inset', (11, 4, .45), (115, -44, 17.94), p['void'], .38, 1)
    box('Fingerprint swipe strip', (8, 1.35, .23), (115, -44, 18.17), p['steel'])
    marks('Palm-rest ThinkPad wordmark', [('THINKPAD', 119, -104, 5.0)], 17.85, legends, weight=.13)
    cylinder('Wordmark red dot', .72, .14, (128.2, -98.9, 17.87), red, sides=10, edge=0)
    cylinder('Power key', 3.55, .61, (155, 81, 17.97), p['gray'], sides=16, edge=.14)
    for x in (-128, 128):
        cylinder('Two hinge barrels', 4.4, 33, (x, 105.8, 15.7), p['dark'], axis='X', sides=20, edge=.28)
        box('Hinge saddle', (33, 11, 4), (x, 105.5, 15.8), p['panel'], .55, 1)
    for y, w, d, name in ((98, 11, 3.8, 'Lock'), (76, 13.7, 4.4, 'HDMI'), (53, 15, 7.6, 'Ethernet'),
                          (27, 13, 4.6, 'USB 3'), (-6, 25, 2, 'SD'), (-44, 4, 4, 'Audio')):
        pocket(name, base, (y, 11.2, 169.5), (w, d), 3.1, p['void'], axis='X', pin=p['blue'] if name == 'USB 3' else None)
    for y, w, d, name in ((99, 11.5, 4.5, 'Slim tip DC'), (76, 13, 4.6, 'USB 3'),
                          (-6, 8, 3.7, 'Mini DP'), (-27, 13, 4.6, 'USB Always On'), (-61, 30, 1.65, 'Smart card')):
        pocket(name, base, (y, 11.2, -169.5), (w, d), 3.1, p['void'], axis='X', inward=1,
               pin=p['blue'] if name.startswith('USB') else p['gold'] if name == 'Slim tip DC' else None)
    for y in range(13, 63, 6):
        pocket('Exhaust louver', base, (y, 10.7, -169.5), (3.55, 3.5), 1.8, p['void'], axis='X', inward=1)
    for x in (-145, 145):
        for y in (-90, 88):
            box('Case isolation skid', (24, 5, 2.25), (x, y, 1.15), p['rubber'], .5, 1)
    for y in (37, 43, 49, 55):
        plate('Underside exhaust row', (67, 1.55, .4), (-66, y, 1.5), p['void'], axis='Z')

    lid = [skin('Stiff display lid with beveled outer lip', [(326, 209, 5, 0, 104.5, -3.5),
           (335, 211, 5, 0, 105, -2.2), (336, 211, 5, 0, 105, 2.9), (334, 209, 5, 0, 105, 3.5)], magnesium, arc=4),
           frame('Recessed black bezel edge', 330, 205, 4.8, 7, (0, 105, 4), .72, p['void']),
           plate('Black mask under LCD', (318, 196, .75), (0, 104, 3.81), p['void']),
           plate('14-inch 16:9 active anti-glare panel', (309.5, 174.1, .6), (0, 105.8, 4.37), display_mat, edge=.2),
           cylinder('Webcam', 1.52, .42, (0, -4.29, 200.8), p['lens'], axis='Y', sides=16, edge=.11),
           marks('Lower bezel T460', [('T460', 146, 12, 3.3)], 4.22, legends, axis='Y')]
    for x in (-11, 11):
        lid.append(cylinder('Microphone aperture', .64, .35, (x, -4.22, 200.5), p['panel'], axis='Y', sides=8, edge=0))
    lid.append(marks('Rear lid engraving', [('THINKPAD', 111, 188, 6.5)], -2.64, p['gray'], axis='Y', weight=.13))
    # The rear engraving is mapped from the front plane, so mirror it and seat on back lip.
    engraving = lid[-1]
    for vertex in engraving.data.vertices:
        vertex.co.x *= -1
        vertex.co.y = .00355
    bpy.context.view_layer.update()
    mount = Matrix.Translation(meters((0, 105.8, 15.7))) @ Matrix.Rotation(math.radians(-22), 4, 'X')
    for obj in lid:
        obj.matrix_world = mount @ obj.matrix_world


def nas(p):
    # QNAP TS-251 (no plus): warm-white trays at right, champagne/silver control strip at left.
    shell = material('QNAP warm white injection molding', 'E8E5DB', .39)
    tray_mat = material('White pull-out sled satin polymer', 'F1EEE5', .47)
    silver = material('Satin brushed champagne face strip', 'B5ADA1', .41, .52)
    aluminum = material('Dull rear galvanized steel', 'AEB1B1', .51, .47)
    shadow = material('Warm shadow beneath tray handles', 'A6A097', .70)
    ink = material('QNAP grey front printing', '555C5C', .72)
    silver.node_tree.nodes.get('Principled BSDF').inputs['Anisotropic'].default_value = .33
    body = skin('TS-251 rounded white two-bay chassis', [
        (99.6, 166, 6, 0, 84.8, -109.1), (102, 166, 6, 0, 84.8, -105),
        (102, 166, 6, 0, 84.8, 106), (101, 165, 5, 0, 84.8, 109.6)], shell, arc=5)
    for x in (-35, 35):
        for y in (-83, 83):
            box('QNAP rubber foot', (17, 21, 2.0), (x, y, 1.01), p['rubber'], 1.2, 1)
    strip = skin('Left champagne control strip', [(27, 165, 4, -36.1, 84.2, 107.1),
                 (27.3, 165.3, 4, -36.2, 84.2, 110.15)], silver, arc=4)
    for z, code in ((153, 'STATUS'), (143, 'LAN'), (133, 'USB'), (123, 'HDD1'), (113, 'HDD2')):
        plate('Front indicator window ' + code, (1.7, 1.5, .63), (-36.0, z, 110.35),
              p['ice'] if code == 'USB' else p['mint'], edge=.17)
        marks('Legend ' + code, [(code, -39.7, z - 3.3, 1.25)], 110.185, ink, axis='Y', weight=.12)
    cylinder('IR receiver behind champagne finish', 4.9, .54, (-36, -110.09, 82), shadow, axis='Y', sides=20, edge=.21)
    for z, symbol in ((62, 'I'), (45, '+')):
        plate('Independent square front push button', (10.7, 10.7, 1.12), (-36, z, 110.45), shadow, edge=1.35)
        plate('Silver push-button insert', (9.4, 9.4, .77), (-36, z, 111.03), silver, edge=1.28)
        marks('Push-button icon', [(symbol, -37.0, z - 1.35, 2.7)], 111.437, ink, axis='Y', weight=.15)
    pocket('Front vertical USB 3.0', strip, (-36, 25.5, 110.18), (6.5, 13.6), 4.8, p['void'], through=(body,))
    plate('Front SuperSpeed blue tongue', (1.45, 10.4, 4.7), (-36.27, 25.5, 107.42), p['blue'], edge=.1)
    marks('Front QNAP wordmark', [('QNAP', -19.6, 147.2, 6.3)], 109.67, ink, axis='Y', weight=.17)
    frame('Raised white double-bay reveal', 68.8, 115.8, 4.1, 2.65, (10.9, 68.6, 110.65), 3, shell)
    recess(body, plate('Deep twin drive bay aperture', (64.8, 111.3, 15), (10.9, 68.6, 105), None, edge=1.85))
    plate('Double-bay shadow behind two distinct sleds', (65, 111.6, 1.4), (10.9, 68.6, 97.8), shadow)
    for x in (-5.25, 27.05):
        unit = skin('Independent ivory sled face', [(30.5, 109.0, 1.1, x, 68.6, 97.2),
                    (30.65, 109.4, 1.25, x, 68.6, 108.4), (30, 108.8, 1.05, x, 68.6, 110.35)], tray_mat, arc=3)
        # Deep finger pocket with sloped edge, not a colored rectangle stuck on the front.
        recess(unit, plate('Pull-under latch scoop', (23, 19.7, 8.5), (x, 26.4, 110), None, edge=2.1))
        plate('Pull-under finger-well back', (23.15, 19.9, 1.2), (x, 26.4, 105.8), shadow, edge=.53)
        plate('Independent white underside latch grip', (24.4, 4.5, 4.8), (x, 17.3, 108.88), tray_mat, edge=.83)
    # Rear 70 mm fan, and the actual right-stack connector categories from QNAP's hardware drawing.
    back = plate('Inset rear galvanized I/O panel', (91, 144, 2.5), (0, 83, -108.85), aluminum, edge=2.3)
    for part in (back, body):
        recess(part, cylinder('70 mm rear fan hole cutter', 34.5, 8.5, (11, 108.9, 103), None, axis='Y', sides=40, edge=0))
    cylinder('Fan shadow behind rear vent', 35, 2, (11, 105.2, 103), p['void'], axis='Y', sides=36, edge=.2)
    cylinder('Rear fan center', 12, 3, (11, 106.8, 103), p['panel'], axis='Y', sides=24, edge=.65)
    for z, width in ((77, 45), (85, 62), (93, 69), (101, 70), (109, 70), (117, 65), (125, 53)):
        plate('Rear fan stamped louver', (width, 2.3, 1.4), (11, z, -109.6), aluminum, edge=.42)
    for z, w, h, name in ((122, 7.3, 11.3, 'HDMI'), (102, 12, 11.5, 'LAN 1'), (86, 12, 11.5, 'LAN 2'),
                         (65, 13, 10.9, 'USB 2 pair'), (48, 13, 4.9, 'USB 3'), (30, 8, 7.5, 'DC')):
        pocket(name, back, (-34.7, z, -110.15), (w, h), 4.1, p['void'], inward=1,
               pin=p['blue'] if name == 'USB 3' else None, through=(body,))
    for z in range(132, 152, 4):
        pocket('Right side intake slot', body, (75, z, 51), (20, 1.65), 1.5, p['void'], axis='X')


def fan(p, y, z):
    diffuser = material('Frosted white fan polycarbonate', 'CADDE5', .38, glow=.21)
    hub = material('Satin bearing cap', '787F87', .48)
    frame('120 mm square fan housing', 121, 121, 5, 7.2, (0, z, -y), 19, p['dark'])
    box('Rear bearing spider brace', (116, 2.5, 7.2), (0, y + 15.3, z), p['dark'], .35, 1)
    cylinder('Bearing sleeve on spider brace', 8.5, 12.0, (0, y + 8.0, z), p['panel'], axis='Y', sides=14, edge=.25)
    cylinder('Fan hub', 15.2, 5.3, (0, y + 2.2, z), hub, axis='Y', sides=24, edge=.4)
    for i in range(7):
        a = i * math.tau / 7
        cross = ((12, -4), (24, -10), (42, -14), (51, -8), (53, 5), (45, 14), (29, 12), (13, 6))
        section = [(u * math.cos(a) - v * math.sin(a), z + u * math.sin(a) + v * math.cos(a)) for u, v in cross]
        n = len(section)
        verts = [(x, y + depth + .034 * math.hypot(x, h - z), h)
                 for depth in (0, 1.24) for x, h in section]
        faces = [tuple(range(n)), tuple(reversed(range(n, 2*n)))]
        faces += [(j, j + n, (j + 1) % n + n, (j + 1) % n) for j in range(n)]
        mesh('Swept white fan blade', verts, faces, diffuser, smooth=True)
    for x in (-54, 54):
        for dz in (-40, 40):
            plate('Frosted fan LED', (4.1, 3.8, 2.1), (x, z + dz, -y - 5.3), p['ice'], edge=.3)


def desktop(p):
    # Fractal Focus G Petrol Blue: the left side is a framed window, not a smoked solid slab.
    paint = material('Petrol-blue powder-coated steel', '365D80', .39)
    blue_edge = material('Petrol-blue stamped edge', '2A4A67', .35)
    cage = material('Phosphate-black stamped steel', '292D34', .61, .24)
    grille = material('Dark perforated powder coat', '2C3035', .55)
    acrylic = material('Slightly smoked clear acrylic', 'F3F8FC', .06)
    shader = acrylic.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Transmission Weight'].default_value = 1.0
    shader.inputs['IOR'].default_value = 1.49
    for x in (-74, 74):
        for y in (-169, 169):
            box('Isolation foot', (35, 38, 9), (x, y, 4.5), p['rubber'], 2.3, 1)
    box('Floor pan with rolled edge', (199, 446, 9), (0, 3, 12), paint, 2.4, 1)
    box('Right side panel', (4.2, 450, 426), (99.75, 4, 225), paint, 3.1, 1)
    frame('Stamped right-side relief', 389, 358, 17, 2, (7, 222, 102), 1.15, blue_edge, axis='X')
    frame('Blue acrylic-side steel leaf', 449, 426, 5.8, 31, (5, 225, -99.7), 2.3, paint, axis='X', arc=4)
    frame('Black acrylic edge gasket', 388, 365, 12, 3.3, (5, 225, -100.7), 2.0, p['rubber'], axis='X', arc=5)
    skin('Window · clear acrylic sheet', [(383, 360, 10, 5, 225, -101.8), (381, 358, 10, 5, 225, -99.7)],
         acrylic, axis='X', arc=5)
    for z in (51, 397):
        cylinder('Rear thumbscrew for acrylic panel', 4.15, 7.2, (-96.7, 229.0, z), p['dark'], axis='Y', sides=12, edge=.45)
    for x in (-94, 94):
        box('Inside upper rail', (12, 434, 9), (x, 3, 424), cage, 1.1, 1)
    # Top is framed around a real punched vent, with the edge I/O on the front spine.
    frame('Blue folded top with long vent cut-out', 204.4, 451, 4.5, 22, (0, 4, 443.6), 9.4, paint, axis='Z')
    box('Top I/O cap', (163, 48, 8), (0, -196, 438.8), paint, 2.3, 1)
    perforate('Top radiator exhaust mesh', (161.2, 365), (5, 10), (0, 12.5, 441), cage, axis='Z', openness=.60, diamond=True)
    for x, w, name in ((-35, 14, 'USB 3'), (-10, 14, 'USB 2')):
        box(name + ' top port surround', (w + 2, 7.8, .7), (x, -205, 443.11), p['panel'], .5, 1)
        box(name + ' top port shadow', (w, 5.6, .35), (x, -205, 443.48), p['void'], .4, 1)
        box(name + ' tongue', (w - 2, 1.1, .32), (x, -205.4, 443.67), p['blue'] if x < -20 else p['gray'])
    for x in (14, 25):
        cylinder('Audio jack collar on top', 2.12, .75, (x, -205, 443.12), p['panel'], sides=14, edge=.18)
        cylinder('Audio jack aperture', 1.35, .25, (x, -205, 443.56), p['void'], sides=14, edge=0)
    cylinder('Top power button', 6.4, 1.35, (63, -205, 443.25), p['dark'], sides=20, edge=.4)
    cylinder('Top reset', 2.65, .95, (43, -205, 443.1), p['dark'], sides=14, edge=.35)
    box('Top white status slit', (3, 1.1, .43), (55, -217, 443.014), p['ice'])

    # The black front is inset into blue chamfered lips; bay seams remain visible through the mesh.
    skin('Front surround · blue chamfer with recessed screen', [
        (204, 432, 8, 0, 224, 212), (205, 434, 9, 0, 225, 225),
        (201, 432, 10, 0, 225, 232), (183, 417, 8, 0, 225, 229.6),
        (180, 414, 7, 0, 225, 213)], paint, arc=3, caps=False)
    frame('Front mesh recessed trim', 185, 419, 7, 5, (0, 225, 229.8), 13, p['rubber'], arc=3)
    for z in (362, 404):
        frame('Exposed 5.25 inch tray seam', 176, 41, 1.8, 2.2, (0, z, 229.2), 6, p['void'], arc=2)
        perforate('Perforated removable 5.25 inch cover', (174, 38), (9, 3), (0, z, 228.8), grille)
    perforate('Elongated staggered punch pattern, main front', (177, 323.5), (10, 23), (0, 180, 228.65), grille)
    for z in (121, 253):
        fan(p, -217, z)
    for x in (-68, 68):
        box('Fan cage upright support', (15, 19, 318), (x, -209, 179), cage, 1, 1)
    marks('Tiny front chin model mark', [('FRACTAL', -13, 11.4, 4.4)], 230.30, p['steel'], axis='Y')

    # Visible through the window: bare stamped motherboard tray and a separate drive cage.
    panel = box('Pressed motherboard tray', (3.5, 332, 362), (79, 33, 223), cage, 1.5, 1)
    for y in (-112, 145):
        box('Motherboard tray floor bracket', (13, 19, 33), (78.5, y, 30.7), cage, .8, 1)
    for y, z, w, h in ((78, 332, 133, 91), (-69, 303, 15, 51), (-69, 236, 15, 52),
                       (89, 154, 51, 14), (23, 154, 53, 14), (41, 404, 56, 10)):
        tool = plate('Motherboard-pass-through cutter', (w, h, 12), (y, z, 79), None, axis='X', edge=2.1)
        recess(panel, tool)
    for y, z, w, h in ((54, 239, 151, 41), (17, 113, 150, 36), (-11, 188, 28, 135)):
        frame('Pressed strengthening rib', w, h, 6, 3, (y, z, 77.7), 1.5, p['panel'], axis='X')
    for y in (-122, -12, 142):
        for z in (66, 203, 386):
            cylinder('Tray anchor', 2.75, 3.7, (77.4, y, z), p['steel'], axis='X', sides=8, edge=0)
    for z in (36, 71, 101):
        box('Open hard-drive cage shelf', (94, 111, 4.5), (13, -139, z), cage, 1, 1)
    for x in (-33, 57):
        box('Hard-drive cage rail', (4, 112, 100), (x, -138, 54), cage, 1, 1)
    for z in (360, 407):
        box('Upper bay metal shelf', (131, 158, 4), (6, -145, z), cage, 1, 1)
    box('Upper bay cage joins top rail', (18, 125, 88), (69, -143, 391), cage, 1.0, 1)
    box('Upper bay cutout rail', (3.5, 158, 69), (-60, -145, 396), cage, 1, 1)
    for y in (-176, -154, -132, -110):
        plate('Bay rail mounting slot', (10, 3, .45), (y, 411, -61.75), p['void'], axis='X')

    rear = plate('Rear folded panel', (199, 426, 4.4), (0, 225, -226), paint, edge=1)
    for u, v, w, h in ((62, 329, 43, 163), (-23, 336, 102, 113), (3, 212, 110, 141), (0, 53, 145, 70)):
        recess(rear, plate('Rear opening construction tool', (w, h, 12), (u, v, -226), None, edge=1.2))
    perforate('Rear exhaust perforations', (105, 116), (6, 7), (-23, 336, -226.5), blue_edge, openness=.74, diamond=True)
    frame('Rear motherboard I/O shield outline', 47, 168, 3, 3, (62, 329, -227.3), 3, cage)
    frame('Rear bottom PSU opening', 149, 74, 3, 3, (0, 53, -227.7), 2.8, cage)
    for x in (-52, 58):
        box('Rear expansion bracket runner', (4, 6.8, 154), (x, 226.7, 211.4), cage)
    for i in range(7):
        z = 151 + 19 * i
        frame('PCI expansion-slot shroud', 113, 15, 2, 2.2, (3, z, -229.1), 3.8, cage, arc=1)
        for x in range(-45, 56, 14):
            box('PCI slot louver', (2.3, 1.5, 11), (x, 228.8, z), p['panel'])


def speaker(p):
    # Original HomePod mini, space gray; one mesh jacket with fine physical basket weave.
    knit = material('Space gray woven acoustic yarn', '42444A', .84)
    collar = material('Graphite touch glass trim', '363840', .45)
    touch = material('Black glossy capacitive touch glass', '252830', .30, coat=.4)
    controls = material('Muted white capacitive +/-', 'D5DAE2', .58, glow=.22)
    glow = material('Pale blue status wash under glass', '7D94AE', .29, glow=.44)
    edge_glow = material('Soft violet edge of status wash', '555677', .36, glow=.22)
    cable = material('Woven black mains cord', '383941', .72)
    profile = [(0.5, 28), (2.3, 31.8), (6.9, 36.5), (13.0, 41.7), (22.0, 45.9), (34.0, 48.4),
               (44, 48.95), (53, 48.1), (62, 45.1), (70, 40.6), (78, 34.2), (81.6, 29.2)]
    # Dense enough to carry the offset diagonal warp/weft with one glTF material, not a color checkerboard.
    rings, strands = 38, 96
    verts, faces, yarn = [], [], []
    for j in range(rings):
        t = j / (rings - 1) * (len(profile) - 1)
        k = min(len(profile) - 2, int(t))
        f = t - k
        z0, r0 = profile[k]
        z1, r1 = profile[k + 1]
        z, r = z0 + f * (z1 - z0), r0 + f * (r1 - r0)
        # Smooth the changing profile tangents without flattening the touch and foot openings.
        if 0 < k < len(profile) - 2:
            rp, rn = profile[k-1][1], profile[k+2][1]
            r += .5 * f * (1 - f) * ((1 - f) * (r1 - 2*r0 + rp) + f * (r0 - 2*r1 + rn))
        for i in range(strands):
            a = math.tau * i / strands
            # Diagonal warp/weft advance by one sample per ring; gentle alternating over/under relief.
            warp = .5 + .5 * math.cos(math.tau * (i - j) / 4)
            weft = .5 + .5 * math.cos(math.tau * (i + j - 1) / 4)
            crossing = .5 + .5 * math.cos(math.tau * (i + j) / 8)
            band = max(warp**2 * (.69 + .31 * crossing), weft**2 * (1 - .31 * crossing))
            taper = min(1, j * .5, (rings - 1 - j) * .5)
            rad = r + .39 * band * taper
            yarn.append(.29 + .074 * band * taper)
            verts.append((rad * math.cos(a), rad * math.sin(a), z))
    for j in range(rings - 1):
        for i in range(strands):
            a, b = j * strands + i, j * strands + (i + 1) % strands
            faces.append((a, b, b + strands, a + strands))
    faces.extend((tuple(reversed(range(strands))), tuple(range(len(verts) - strands, len(verts)))))
    body = mesh('Seamless staggered double-diagonal woven shell', verts, faces, knit, smooth=True)
    color = body.data.color_attributes.new(name='Dyed yarn highlights', type='BYTE_COLOR', domain='POINT')
    for item, value in zip(color.data, yarn):
        item.color = (*[linear(value * f) for f in (.94, .97, 1.04)], 1)
    nodes = knit.node_tree.nodes
    dye = nodes.new('ShaderNodeVertexColor')
    dye.layer_name = color.name
    knit.node_tree.links.new(dye.outputs['Color'], nodes.get('Principled BSDF').inputs['Base Color'])
    lathe('Flat black isolation foot', [(24.8, 0), (27.5, .3), (28.3, 1.15), (28.3, 2.15)], p['rubber'], 28)
    lathe('Dark clear touch panel rolled lip', [(29.5, 79.65), (29.8, 81.7), (29.25, 83.5), (27.25, 84.0)], collar, 48)
    lathe('Glossy continuous black touch surface', [(27.5, 83.2), (27.3, 83.96), (17.3, 84.04), (5, 84.3)], touch, 48)
    lathe('Soft outer status illumination', [(12.1, 83.98), (12.2, 84.24), (10.4, 84.29)], edge_glow, 36)
    lathe('Pale illuminated center beneath glass', [(10.65, 84.15), (10.67, 84.29), (7.2, 84.31), (2.0, 84.33)], glow, 36)
    marks('Volume control glyphs', [('-', -20.7, -2.6, 5.2), ('+', 17.1, -2.6, 5.2)], 84.19, controls, weight=.17)
    rod('Rear cord strain relief', (0, 31.5, 5.5), (0, 40.5, 4.2), 2.7, p['rubber'], sides=12, edge=.27)
    curved_cord('Short visible woven power lead', [(0, 39.7, 4.0), (0, 43.5, 3.4), (0, 47.2, 2.6),
                (1.2, 51, 2.25), (4.6, 54.1, 2.1), (9, 55.5, 2.0), (14, 55.5, 2.0)], 1.5, cable)


def camera(p):
    # Tapo C100 v1 publicity gallery: white rounded thin body, black concave face, white slender pivot and foot.
    ivory = material('Tapo satin white injection-molded plastic', 'F0EEE6', .39)
    band = material('Tapo warm grey seam', 'BFC1BC', .59)
    black = material('Recessed black satin optical fascia', '222529', .37, coat=.20)
    schott = material('Glossy purple-blue optical coating', '323350', .18, coat=.62)
    matte = material('Dark lens well', '12181E', .62)
    skin('Thin rounded-rectangle wall mount foot', [
        (58, 47, 10, 0, 2, .5), (60, 48, 10.5, 0, 2, 1.1),
        (60, 48, 11, 0, 2, 3.8), (57, 45, 11, 0, 2, 5.2), (48, 36, 11, 0, 2, 5.7)], ivory, axis='Z', arc=5)
    for x in (-17, 17):
        plate('Underside nonslip pad', (13, 6, .7), (x, 1, .37), band, axis='Z', edge=.5)
    lathe('Tapered collar rises off thin base', [(12.5, 5.2), (12, 6.1), (10.1, 8.4), (9.1, 12.5), (8.1, 13.5)], ivory, 28)
    rod('Slender tilting arm', (0, 2, 12.4), (0, 8, 41.6), 4.55, ivory, sides=24, edge=.55)
    cylinder('Transverse pivot', 5.25, 14, (0, 8.05, 38.7), ivory, axis='X', sides=24, edge=1.0)
    box('Pivot saddle in back panel', (17.6, 8, 6.8), (0, 9.8, 42.1), band, 1.65, 1)
    head = skin('Thin asymmetric lens head shell', [
        (49, 48, 11, 0, 66, -18.5), (53, 51, 12, 0, 66, -16.4),
        (56, 54, 13.7, 0, 66, -10.1), (58.3, 56.4, 14.25, 0, 66, 4.55),
        (57, 55, 13.1, 0, 66, 6.64)], ivory, arc=7, smooth=True)
    frame('Hairline between face trim and shell', 56.0, 53.8, 12.6, .78, (0, 66, 7.16), .55, band, arc=7)
    skin('Recessed dish shaped black optical plate', [
        (55.2, 53.0, 12.1, 0, 66, 6.75), (54.5, 52.6, 11.75, 0, 66, 7.42),
        (50.5, 49.25, 11.6, 0, 66, 7.62), (41.3, 39.5, 9.4, 0, 66, 6.93)], black, arc=7, smooth=True)
    cylinder('Central optics diameter collar', 7.9, 2.35, (0, -8.02, 66), matte, axis='Y', sides=32, edge=.74)
    cylinder('Lens lip gloss', 6.35, 1.8, (0, -8.81, 66), black, axis='Y', sides=28, edge=.53)
    cylinder('Purple-blue antireflection glass', 5.26, 1.2, (0, -9.76, 66), schott, axis='Y', sides=30, edge=.46)
    cylinder('Optical pupil', 2.2, .58, (0, -10.44, 66), p['lens'], axis='Y', sides=22, edge=.33)
    cylinder('Photodiode below lens', 1.7, .81, (0, -7.11, 54.0), p['glass'], axis='Y', sides=15, edge=.18)
    cylinder('Single green status dot', .95, .64, (0, -7.06, 49.8), p['mint'], axis='Y', sides=14, edge=.12)
    cylinder('Off-center microphone', .66, .6, (-8.8, -7.15, 55.8), matte, axis='Y', sides=12, edge=0)
    pocket('Right microSD access', head, (-.8, 60, 28.95), (4.65, 11.2), 2.3, p['void'], axis='X')
    pocket('Right reset hole', head, (-.8, 72.8, 28.72), (1.7, 1.7), 2.3, p['void'], axis='X')
    for z, span in ((71, 13), (75, 19), (79, 19), (83, 13)):
        for x in range(-span // 2 + 1, span // 2, 4):
            pocket('Rear speaker / ventilation slot', head, (x, z, -18.5), (2.15, 1.1), 1.6, band, inward=1)
    pocket('Rear DC input', head, (10.3, 52.4, -18.5), (6.3, 4.4), 3.05, p['void'], inward=1, pin=p['steel'])
    marks('Tapo toned top molding', [('TAPO', -4.8, -5, 3.25)], 94.23, band, weight=.12)
    bpy.context.view_layer.update()
    fit = Matrix.Diagonal((67.6 / 60.0, 54.6 / 48.0, 98.9 / 94.23, 1))
    for obj in bpy.context.scene.objects:
        obj.matrix_world = fit @ obj.matrix_world


def server(p):
    box('Rubber isolation base', (150, 215, 9), (0, 0, 4.5), p['rubber'], 3)
    round_box('Compact neutral metal cabinet', (159, 227, 104), (0, 0, 59), p['gray'], 11, 2)
    round_box('Dark service face', (147, 92, 6), (0, -113, 60), p['dark'], 8, 1.0, axis='Y')
    for z in (37, 57, 77):
        round_box('Removable front module', (112, 16, 3.2), (-6, -116, z), p['panel'], 3.1, 0.48, axis='Y')
        box('Front module pull', (20, 3, 3.9), (-43, -117.6, z), p['steel'], 0.62)
        box('Module status lamp', (5, 1, 1.8), (41, -117.68, z), p['mint'], 0.25)
    for i in range(7):
        box('Top airflow grille', (89, 1.8, 0.4), (0, 29 + i * 7, 111), p['void'], 0.16)


def relay(p):
    lathe('Low octagonal foot', [(43, 0), (49, 2), (51, 5), (50, 9), (43, 13)], p['rubber'], 12)
    lathe('Tapered aluminum relay', [(43, 9), (45, 14), (38, 49), (31, 104), (30, 121),
                                    (26, 129)], p['gray'], 12)
    lathe('Insulated crown collar', [(31, 101), (32, 107), (31.8, 112), (30.8, 116)], p['dark'], 12)
    lathe('Uplink indicator band', [(30.1, 113), (31.5, 115), (31.5, 118), (30, 119.4)], p['mint'], 12)
    lathe('Faceted radio cap', [(31, 117.5), (31, 122), (27, 128), (22, 131)], p['panel'], 12)
    for i in range(3):
        box('Front radio slot', (22, 2.4, 2.4), (0, -38.2 + i * 1.02, 47 + i * 8), p['void'], 0.33)


def unknown(p):
    round_box('Rubber bumper', (83, 74, 8), (0, 0, 4), p['rubber'], 14, 1.5, arc=7)
    round_box('Neutral capsule housing', (91, 80, 33), (0, 0, 22), p['gray'], 19, 3.2, arc=7)
    round_box('Inset blank touch panel', (62, 45, 2.3), (0, -2, 38.2), p['panel'], 14, 0.65)
    round_box('Front indicator recess', (34, 8, 3.0), (0, -39.7, 21), p['void'], 3.8, 0.42, axis='Y')
    for x in (-8, 0, 8):
        cylinder('Unidentified status pin', 1.45, 0.76, (x, -41.13, 21), p['amber'], axis='Y', sides=12, edge=0.09)


ADDITIONAL = {
    'gs105': switch, 'unifi-ac': access_point, 'thinkpad-t460': laptop, 'qnap-ts-251': nas,
    'focus-g': desktop, 'homepod-mini': speaker, 'tapo-c100': camera,
    'server': server, 'relay': relay, 'unknown': unknown,
}

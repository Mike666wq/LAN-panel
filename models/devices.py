"""The five model-specific LAN assets. Construction dimensions are in mm."""
import math

from mathutils import Vector

from geometry import box, cylinder, lathe, material, mesh, recess, rod, round_box
from hero_geometry import (display, emblem, hull, inset, on_surface, optical_stack,
                           round_inset, stamp)


def palette():
    # Also used by other_devices.py. Keep existing shared colors stable.
    return {
        'metal': material('Anodized silver', 'C2C7CF', 0.31, 0.88),
        'gray': material('Space gray aluminum', '727A87', 0.32, 0.84),
        'titanium': material('Warm titanium', 'BAA993', 0.33, 0.9),
        'steel': material('Brushed port trim', 'A0A7B1', 0.38, 0.78),
        'dark': material('Graphite polymer', '323940', 0.38),
        'panel': material('Satin graphite polymer', '434B56', 0.28),
        'rubber': material('Rubber', '22272D', 0.7),
        'void': material('Recess', '141921', 0.66),
        'white': material('Warm white polymer', 'E0E3E2', 0.33),
        'glass': material('Coated dark glass', '16263B', 0.21, coat=0.52),
        'lens': material('Coated optical glass', '24495C', 0.16, coat=0.65),
        'mint': material('Mint pilot lamp', '79F6CD', 0.26, glow=0.4),
        'ice': material('Ice pilot lamp', 'C9EDFF', 0.23, glow=0.45),
        'amber': material('Amber pilot lamp', 'FFBE66', 0.27, glow=0.35),
        'blue': material('Ink blue enamel', '395A83', 0.29),
        'gold': material('Contact brass', 'D3A455', 0.32, 0.75),
    }


def satin(name, color, roughness, metal=0, *, grain=0.016, coat=0):
    """Fine finish for the offline render, with matching portable PBR factors in GLB."""
    mat = material(name, color, roughness, metal, coat=coat)
    if grain:
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        coords = nodes.new('ShaderNodeTexCoord')
        noise = nodes.new('ShaderNodeTexNoise')
        noise.inputs['Scale'].default_value = 3400
        noise.inputs['Detail'].default_value = 1.2
        bump = nodes.new('ShaderNodeBump')
        bump.inputs['Distance'].default_value = grain * .001
        bump.inputs['Strength'].default_value = 0.22
        links.new(coords.outputs['Object'], noise.inputs['Vector'])
        links.new(noise.outputs['Fac'], bump.inputs['Height'])
        links.new(bump.outputs['Normal'], nodes.get('Principled BSDF').inputs['Normal'])
    return mat


def front_led(body, x, face_y, z, radius, p, *, led_mat=None):
    tool = cylinder('LED aperture tool', radius + .1, 1.5, (x, face_y, z), None,
                    axis='Y', sides=20, edge=0)
    recess(body, tool)
    cylinder('White embedded status lamp', radius, .62, (x, face_y + .56, z),
             led_mat or p['ice'], axis='Y', sides=20, edge=.10)


def mac(p, old=False):
    w, h, foot_height = (197, 36, 2.9) if old else (127, 50, 7.2)
    front, rear = -w/2, w/2
    aluminum = satin('Fine bead-blasted space gray' if old else 'Fine bead-blasted silver',
                     '6D7076' if old else 'D0D5DC', .37 if old else .20,
                     .84 if old else .92, grain=.013 if old else .010)
    dark = material('Near-black I/O molding', '242328', .51)
    plastic = material('Charcoal I/O cavity', '16171A' if old else '0B0D11', .61 if old else .68)
    mark = material('Polished dark maker inlay', '19191D' if old else '1E2126',
                    .24 if old else .18, .58 if old else .86)
    port_trim = p['steel'] if old else material('Mac mini M4 port bezel', '3D444E', .24, .88)
    ports = (port_trim, plastic, dark, p['gold'])
    # The back is subtracted from the full aluminum envelope; the fitting stays flush.
    shell = round_box('Bead-blasted unibody', (w, w, h-foot_height), (0, 0, (h+foot_height)/2),
                      aluminum, 22 if old else 14, .92 if old else 1.36, arc=12)
    for face in shell.data.polygons:
        # Keep front and rear planar when their n-gons are cut into several patches.
        if abs(face.normal.x) > .99999 or abs(face.normal.y) > .99999:
            face.use_smooth = False
    emblem((0, 2 if old else 0, h), 'top', 40 if old else 27, mark)
    radius = 72 if old else 55.2
    foot_mat = p['rubber'] if old else material('Mac mini M4 thermal base foot', '101216', .66)
    lathe('Black circular base', [(radius-8, 0), (radius-2.5, .55), (radius, foot_height-1.35),
                                  (radius+0.8, foot_height+.48)], foot_mat, 64)
    if not old:
        grille = material('Underside radial vent slats', '191C22', .50)
        shadow_collar = material('Mac mini M4 underside shadow ring', '0D0F13', .72)
        lathe('Underside recessed shadow collar',
              [(radius-3.5, foot_height-0.55), (radius+1.4, foot_height-0.45),
               (radius+1.6, foot_height+0.25), (radius-2.5, foot_height+0.25)], shadow_collar, 64)
        for i in range(40):
            angle = math.tau * i/40
            r = 52.8
            strip = box('Radial underside intake rib', (8.2, 1.15, 3.3),
                        (r*math.cos(angle), r*math.sin(angle), foot_height - 1.55), grille, .20, 1)
            strip.rotation_euler.z = angle
        m4_led = material('Mac mini M4 power LED', 'F5F9FF', .16, glow=3.0)
        m4_chrome = material('Mac mini M4 front port chamfer', '4B525E', .22, .90)
        front_ports = (m4_chrome, plastic, dark, p['gold'])
        for x in (-38.6, -23.6):
            inset('Front vertical USB-C', shell, (x, front, 23.0), 'front', 3.6, 8.9, 5.2,
                  front_ports, kind='vertical', corner=1.7)
            collar = round_box('Front USB-C chamfer bezel', (4.4, 9.7, 0.45), (x, front - .08, 23.0),
                               m4_chrome, 2.0, .12, axis='Y', arc=5)
            cut = round_box('Front USB-C bezel opening', (3.3, 8.6, 1.2), (x, front - .08, 23.0),
                            None, 1.55, 0, axis='Y', arc=4)
            recess(collar, cut)
        round_inset('True circular headphone bore', shell, (24.0, front, 22.8), 'front', 2.2, 5.2,
                    plastic, m4_chrome)
        hp_ring = cylinder('Front headphone chamfer collar', 2.75, 0.45, (24.0, front - .08, 22.8),
                           m4_chrome, axis='Y', sides=24, edge=.10)
        recess(hp_ring, cylinder('Front headphone collar hole', 2.05, 1.2, (24.0, front - .08, 22.8),
                                 None, axis='Y', sides=24, edge=0))
        front_led(shell, 12.4, front, 22.8, .96, p, led_mat=m4_led)
    else:
        front_led(shell, 63.2, front, 10.1, 1, p)

    if old:
        pw, ph = 178, 28.3
        z = 17.4
        panel_front = rear-.07
        recess(shell, round_box('I/O pocket tool', (pw, ph, 10), (0, rear-2.7, z),
                                None, 4, 0, axis='Y', arc=6))
        panel = round_box('Flush inset rear I/O carrier', (pw-.45, ph-.35, 8), (0, panel_front-4, z),
                          dark, 3.5, .35, axis='Y', arc=7)
        inset('IEC C7 AC input', panel, (67, panel_front, 22), 'rear', 15.6, 8.8, 4.7, ports,
              kind='power', corner=3.8)
        inset('Gigabit Ethernet', panel, (48, panel_front, 22), 'rear', 12.4, 10, 4.7, ports,
              kind='rj45', corner=1)
        for x in (33, 18, 3, -12):
            inset('Thunderbolt 3 USB-C', panel, (x, panel_front, 22), 'rear', 8.7, 3.5, 4.8,
                  ports, corner=1.65)
        inset('HDMI 2.0', panel, (-30, panel_front, 22), 'rear', 14.5, 4.7, 4.9, ports, corner=1.25)
        for x in (-50, -68):
            inset('USB-A 3.0', panel, (x, panel_front, 22), 'rear', 13.3, 5.3, 5.0, ports, corner=.65)
        cylinder('Inset rear power button', 3.5, .8, (83, panel_front-.38, 22), mark,
                 axis='Y', sides=24, edge=.28)
        round_inset('Rear headphone bore', panel, (-59, panel_front, 12.3), 'rear', 2.2, 4,
                    plastic, dark)
        inset('Long cooling exhaust slot', panel, (0, panel_front, 11.6), 'rear', 72, 7.0, 4.5,
              (dark, plastic, dark, p['gold']), kind='vent', corner=3.3)
        for i in range(-12, 13):
            box('Exhaust slot rib', (.65, 4.1, 6.25), (i * 2.72, panel_front-2.83, 11.6),
                dark, .10, 1)
    else:
        z = 22.3
        inset('Recessed IEC C7 power input', shell, (32.9, rear, z), 'rear', 16.9, 10.6, 5,
              ports, kind='power', corner=4.9)
        inset('Gigabit Ethernet', shell, (10.6, rear, z), 'rear', 12.6, 10.7, 5,
              ports, kind='rj45', corner=.95)
        inset('HDMI', shell, (-7.8, rear, z), 'rear', 14.7, 5.3, 5, ports, corner=1.55)
        for x in (-22.7, -31.5, -40.3):
            inset('Thunderbolt 4 vertical USB-C', shell, (x, rear, z), 'rear', 3.2, 8.3, 5,
                  ports, kind='vertical', corner=1.5)
        cylinder('Underside power switch', 4.7, .88, (46, 30, 5.75), p['rubber'], sides=24, edge=.25)


def router(p):
    coal = satin('R7000 satin charcoal lid', '323335', .51, grain=.022)
    sides = material('R7000 edge textured ABS', '222226', .58)
    crest = material('R7000 exposed facet', '37383A', .44)
    plastic = material('R7000 low-gloss antenna shell', '222225', .45)
    mark = material('R7000 silver pad print', '929294', .69)
    usb_blue = material('USB 3.0 contact carrier blue', '3764A0', .47)
    yellow = material('WAN jack yellow', 'E9AF1A', .48)
    light = material('R7000 light pipe', 'E5EFF2', .29, glow=.20)
    grill_dark = material('R7000 vent dark cavity', '111113', .72)
    # The lower wing is broadest. The rear and front edges recede into the upper mold.
    base = [(131, 92), (-131, 92), (-142.5, 72), (-142.5, -72),
            (-137, -92), (137, -92), (142.5, -72), (142.5, 72)]
    top = [(108, 83), (-108, 83), (-112, 76), (-124, -71),
           (-122, -87), (122, -87), (124, -71), (112, 76)]
    def height(y):
        return 34.8 + .121 * y
    lower = [(x, y, 4.0) for x, y in base]
    upper = [(x, y, height(y)-.63) for x, y in top]
    under = [(x*.995, y*.996, 3.0) for x,y in base]
    core = hull('Low faceted wing chassis', [under, lower, upper], sides, .53)
    hull('Sloped broad top with chamfered shoulders', [upper,
         [(x*.995, y*.995, height(y)+.10) for x,y in top]], coal, .22)
    for x in (-90, 90):
        for y in (-60, 59):
            box('Elastomer foot', (24, 13, 4.6), (x, y, 2.3), p['rubber'], 1.4)

    # Follow the actual beveled shell with a single folded grille plate on each wing.
    import bpy
    bpy.context.view_layer.update()
    surface = core.evaluated_get(bpy.context.evaluated_depsgraph_get())
    for sign in (1, -1):
        def ventpoint(u, v, offset):
            a, b = Vector((0,-72,4)), Vector((0,72,4))
            c, d = Vector((0,-71,height(-71)-.63)), Vector((0,76,height(76)-.63))
            q = a.lerp(b,u).lerp(c.lerp(d,u),v)
            hit, location, _, _ = surface.ray_cast(Vector((sign*.20,q.y*.001,q.z*.001)),
                                                   Vector((-sign,0,0)))
            assert hit
            return (location.x*1000+sign*offset,q.y,q.z)

        vertices, faces, materials = [], [], []
        rows, cols = 6, 15
        u0, v0, du, dv = .057, .112, .059, .126
        for j in range(rows+1):
            for i in range(cols+1):
                vertices.append(ventpoint(u0+i*du,v0+j*dv,.80))
        for j in range(rows):
            for i in range(cols):
                a = j*(cols+1)+i
                border = (a,a+1,a+cols+2,a+cols+1)
                u, v = u0+i*du, v0+j*dv
                corners = ((u+du*.12,v+dv*.14),(u+du*.88,v+dv*.14),
                           (u+du*.88,v+dv*.86),(u+du*.12,v+dv*.86))
                lip = len(vertices)
                vertices.extend(ventpoint(x,y,.80) for x,y in corners)
                vertices.extend(ventpoint(x,y,.13) for x,y in corners)
                for k in range(4):
                    n = (k+1) % 4
                    faces.extend(((border[k],border[n],lip+n,lip+k), (lip+k,lip+n,lip+4+n,lip+4+k)))
                    materials.extend((0,1))
                faces.append(tuple(range(lip+4,lip+8)))
                materials.append(1)
        edges = ([i for i in range(cols+1)] + [j*(cols+1)+cols for j in range(1,rows+1)]
                 + [rows*(cols+1)+i for i in reversed(range(cols))]
                 + [j*(cols+1) for j in reversed(range(1,rows))])
        for index in edges:
            j,i = divmod(index,cols+1)
            vertices.append(ventpoint(u0+i*du,v0+j*dv,-.28))
        foot = len(vertices)-len(edges)
        for i,a in enumerate(edges):
            b = (i+1) % len(edges)
            faces.append((a,foot+i,foot+b,edges[b])); materials.append(0)
        if sign < 0:
            faces = [tuple(reversed(face)) for face in faces]
        grille = mesh('Seated recessed lattice on wing',vertices,faces,sides)
        grille.data.materials.append(grill_dark)
        for face, face_material in zip(grille.data.polygons,materials):
            face.material_index = face_material

    # Project markings and the light pipes on the same sloped deck.
    pitch = math.atan(.121)
    stamp('Top NETGEAR pad print', 'NETGEAR', 13.8, (0, 14, height(14)+.10), 'top', mark, pitch=pitch)
    stamp('Top R7000 pad print', 'NIGHTHAWK  R7000', 3.5, (0, 2, height(2)+.10), 'top', mark, pitch=pitch)
    for i, tag in enumerate(('PWR','NET','2.4G','5G','U1','U2','1','2','3','4','WiFi','WPS')):
        x, y = (i-5.5)*15.45, -71.5
        lamp = box('Top white light pipe' if i < 10 else 'WiFi and WPS button',
                   (7 if i < 10 else 8.4, 1.5 if i < 10 else 3.5, .62),
                   (x, y, height(y)+.01), light if i not in (8,9) else p['amber'], .22, 1)
        lamp.rotation_euler.x = pitch
        stamp('Top legend ' + tag, tag, 2.5, (x,y-2.7,height(y-2.7)+.10), 'top', mark, pitch=pitch)

    # Front USB-A is deliberately inside a black pocket cut into the sloped fascia.
    inset('Front USB 3.0', core, (53, -89.4, 13.15), 'front', 14.4, 6.6, 9.8,
          (p['steel'], grill_dark, usb_blue, p['gold']), corner=.70)
    # Back panel reading order (viewed from rear): reset, LAN, WAN, USB, switch, DC.
    rear = 86
    carrier = box('Recessed rear connector case', (188, 14, 22.8), (0,rear-6,29), sides, 1.35)
    # Open face of the faceted shell at the rear; the carrier flange overlaps the opening.
    tool = box('Rear I/O aperture tool', (187.6, 26, 22.1), (0, 89, 29), None)
    recess(core, tool)
    for i in range(4):
        x = 67 - i*16.8
        inset('Rear RJ45 LAN', carrier, (x,rear+1,29.5), 'rear', 14.2, 10.8, 7.2,
              (p['steel'], grill_dark, sides, p['gold']), kind='rj45', corner=.95)
    # Molded yellow edge in front of the WAN socket remains visible after recession.
    wan = box('Yellow WAN keyway surround', (17.4, 6.0, 13.8), (-8,rear+1.5,29.5), yellow, .46)
    inset('Rear yellow RJ45 WAN', wan, (-8,rear+4.5,29.5), 'rear', 13.8, 10.1, 5.3,
          (yellow, grill_dark, yellow, p['gold']), kind='rj45', corner=.9)
    carrier_wan_cut = box('WAN carrier clearance', (13.8, 5.1, 10.1), (-8,rear+0.9,29.5), None)
    recess(carrier, carrier_wan_cut)
    inset('Rear USB 2.0', carrier, (-34,rear+1,29.5), 'rear', 14, 5.6, 6.3,
          (p['steel'], grill_dark, plastic, p['gold']), corner=.66)
    round_inset('Rear DC jack', carrier, (-76,rear+1,30), 'rear', 3.5, 6, grill_dark, p['steel'])
    round_inset('Recessed reset pinhole', carrier, (85,rear+1,30), 'rear', 1.3, 4.7, grill_dark, plastic)
    cylinder('Rear on/off button', 4.0, 2.1, (-56,rear+.55,29.8), plastic, axis='Y', edge=.4)
    for i in range(-18, 19):
        rib = box('Rear lower air louver', (2.2, 1.55, 7.4), (i*6.05,90.8,10.9), grill_dark, .31, 1)
        rib.rotation_euler.x = -.21

    for x, lean in ((-100, -56), (0, 0), (100, 56)):
        a, b = Vector((x,84,35)), Vector((x+lean*.125,93,50))
        tip = Vector((x+lean,108,165 if lean else 180))
        rod('Antenna black threaded boss', (x,80,35), a+Vector((0,4,0)), 6.0, sides, sides=16, edge=.6)
        rod('Antenna shoulder', a, b, 4.9, plastic, sides=12, edge=.67)
        cylinder('Visible antenna folding pin', 3.6, 8.9, b, crest, axis='Y', sides=16, edge=.39)
        direction = (tip-b).normalized()
        right = Vector((0,1,0)).cross(direction).normalized()
        depth = direction.cross(right).normalized()
        profile = []
        for distance, half_width, half_depth in ((-3,7.4,3.8),(7,8.1,3.6),((tip-b).length-2,4.6,2.6),
                                                 ((tip-b).length,3.7,1.8)):
            center = b+direction*distance
            # Flat paddle faces and separate bevel faces are explicit in each section.
            ring = [(half_width,half_depth*.67),(half_width*.77,half_depth),(-half_width*.77,half_depth),
                    (-half_width,half_depth*.67),(-half_width,-half_depth*.67),(-half_width*.77,-half_depth),
                    (half_width*.77,-half_depth),(half_width,-half_depth*.67)]
            profile.append([center+right*u+depth*v for u,v in ring])
        hull('Tapered eight-sided antenna paddle', profile, plastic, .33)


def phone(p, galaxy=False):
    w,h,d,r = (79.0,162.3,8.6,2.20) if galaxy else (70.6,146.6,8.25,10.55)
    frame = satin('S24 warm gray titanium' if galaxy else '15 Pro natural brushed titanium',
                  '2B3038' if galaxy else 'C8BBA7', .24 if galaxy else .34, .88 if galaxy else .79, grain=.008)
    back = satin('S24 warm gray satin glass' if galaxy else '15 Pro etched warm glass',
                 '1F252D' if galaxy else 'BDB09C', .40 if galaxy else .39, .14, grain=.006, coat=.08)
    rim = material('Machined lens ring', '7E8794' if galaxy else 'CABAA3', .31, .84)
    seal = material('Lens black compression gasket', '151617', .48)
    black = material('Lens black internal coating', '0C0C10', .30)
    glass = material('Near-black optical glass', '0F111A' if galaxy else '101319', .17, coat=.38)
    pupil = material('Deep violet lens pupil', '161728', .20, coat=.34)
    cover_glass = material('Display surround black glass', '121518', .18, coat=.36)
    light = material('Flash opal diffuser', 'F2E6C9', .32, coat=.27)
    seam = material('RF-isolating gray polymer seams', '6D665E' if galaxy else 'A3998B', .53)
    logo = material('Etched brand marking', '5D5652' if galaxy else '827968', .46, .29)
    ports = (p['steel'], black, seal, p['gold'])

    body = round_box('Machined titanium midframe', (w,h,d-.58), (0,0,h/2), frame, r,
                     .32 if galaxy else .72, axis='Y', arc=11)
    round_box('Front shaped cover glass and narrow bezel', (w-1.4,h-1.38,.89), (0,-d/2+.41,h/2),
              cover_glass, r-.35, .25, axis='Y', arc=11)
    round_box('Fitted full-size frosted back glass', (w-1.35,h-1.4,.95), (0,d/2-.36,h/2),
              back, r-.45, .23, axis='Y', arc=11)
    display('S24 original folded spectral wallpaper' if galaxy else '15 Pro original titanium contour wallpaper',
            w-4.5 if galaxy else w-4.7, h-4.15, max(.95,r-2.1), (0,-d/2-.074,h/2), galaxy)
    if galaxy:
        cylinder('Black centered punch-hole camera', 2.03, .22, (0,-d/2-.11,h-6.1),
                 black, axis='Y', sides=28, edge=.048)
        cylinder('Punch-hole optical element', .69, .18, (0,-d/2-.22,h-6.1),
                 glass, axis='Y', sides=20, edge=.04)
    else:
        island = round_box('Dynamic Island black capsule', (19.15,5.55,.24), (0,-d/2-.13,h-7.1),
                           black, 2.76, .07, axis='Y', arc=8)
        cylinder('Dynamic Island front optical element', 1.24, .17, (5.7,-d/2-.23,h-7.1),
                 glass, axis='Y', sides=24, edge=.04)
        round_box('Earpiece hairline', (11.8,.48,.17), (0,-d/2-.02,h-1.55),
                  seal, .22, .04, axis='Y', arc=4)
    round_box('Gesture bar under front glass', (21.7,1.25,.13), (0,-d/2-.107,4.5), p['ice'],
              .60, .035, axis='Y', arc=5)

    inset('Bottom USB-C', body, (0,0,.13), 'bottom', 9.2, 3.2, 3.45, ports,
          corner=1.49)
    if galaxy:
        inset('Bottom speaker slit', body, (16.8,0,.13), 'bottom', 10.6, 1.45, 2.4, ports,
              kind='vent', corner=.66)
        round_inset('Bottom microphone', body, (-12.5,0,.13), 'bottom', .64, 2.2, black, seal)
        inset('Recessed S Pen silo', body, (-29.5,0,.13), 'bottom', 8.7, 5.1, 3.4, ports,
              kind='vent', corner=2.2)
        cap = round_box('Flush S Pen clickable cap', (7.65,4.5,1.23), (-29.5,0,.55), frame, 2.05, .25)
        box('S Pen cap inner stem', (4, 2.15, 3.1), (-29.5,0,2.15), seal, .3)
    else:
        for x in (-14,-17.2,-20.4,13.7,16.8,19.9,23.0,26.1):
            round_inset('Bottom acoustic perforation', body, (x,0,.14), 'bottom', .62, 1.75, black, seal)
        for x in (-6.15,6.15):
            cylinder('Bottom pentalobe head', .61,.16,(x,0,.105),seal,sides=16,edge=.055)
    for sign in (-1,1):
        for z in (12.2, h-12.1):
            band = box('Titanium frame antenna break', (.22, d-.92, .75),
                       (sign*(w/2-.01),0,z), seam,.08,1)
    controls = [(1, h*.68,15.1), (1,h*.81,22.4)] if galaxy else (
               [(-1,h*.815,7.4),(-1,h*.735,11.6),(-1,h*.633,11.6),(1,h*.69,17.7)])
    for i,(sign,z,length) in enumerate(controls):
        label = ('Power', 'Volume rocker')[i] if galaxy else ('Action button','Volume up','Volume down','Side sleep')[i]
        key = round_box(label, (length,2.32,.95), (0,0,0), frame, 1.13, .30, arc=6)
        key.rotation_euler.y = sign*math.pi/2
        key.location = Vector((sign*(w/2+.14),0,z))*.001

    outer = d/2+.108
    if galaxy:
        for i,(x,z) in enumerate(((25.7,h-13.5),(25.7,h-31.4),(25.7,h-49.3),(9,h-14.4),(9,h-31.5))):
            optical_stack('Rear independent camera '+str(i+1),x,outer-.10,z,7.32 if i<3 else 4.45,
                          2.42 if i<3 else 1.75,rim,seal,black,glass,pupil,tele=i==2)
        cylinder('Dual-tone rear flash', 1.69, .66, (9,outer+.16,h-23), light, axis='Y', sides=24, edge=.19)
        stamp('Laser-etched SAMSUNG wordmark','SAMSUNG',5.1,(0,outer,h*.19),'rear',logo)
    else:
        island = satin('Raised etched camera island','C7B9A4',.30,.24,grain=.006,coat=.16)
        island_x, island_z = 13.45,h-23.3
        round_box('Radiused raised square camera island',(40.0,40.0,2.75),(island_x,outer+1.13,island_z),
                  island,8.8,.72,axis='Y',arc=11)
        collar_y = outer+2.34
        for i,(x,z) in enumerate(((22.48,h-14.9),(22.48,h-32.3),(4.95,h-23.5))):
            optical_stack('Rear triangular camera '+str(i+1),x,collar_y,z,7.75,2.07,rim,seal,black,glass,pupil)
        cylinder('Flush flash surround',3.27,.63,(4.92,collar_y+.10,h-10.5),rim,axis='Y',sides=26,edge=.23)
        cylinder('True-tone flash opal lens',2.61,.38,(4.92,collar_y+.42,h-10.5),light,axis='Y',sides=26,edge=.17)
        cylinder('LiDAR dark recess',3.12,.56,(4.92,collar_y+.13,h-36.2),black,axis='Y',sides=25,edge=.22)
        cylinder('LiDAR satin center',2.44,.28,(4.92,collar_y+.42,h-36.2),glass,axis='Y',sides=28,edge=.12)
        cylinder('Camera island microphone',.61,.43,(9.9,collar_y+.06,h-39),seal,axis='Y',sides=12,edge=.09)
        emblem((0,outer,h*.48),'rear',16.8,logo)


DEVICE_BUILDERS = {
    'mac-mini-m4': mac,
    'mac-mini-2018': lambda p: mac(p, old=True),
    'nighthawk-' 'ac1900': router,
    'iphone-15-pro': phone,
    'galaxy-' 's24-ultra': lambda p: phone(p, galaxy=True),
}

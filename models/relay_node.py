"""Compact horizontal edge/cloud relay mini-server. Front = -Y, mm units."""
from detail_geometry import plate
from geometry import box, cylinder, material, round_box


def relay(p):
    shell = material('Relay dark anodized aluminum', '2A313A', .30, .88)
    trim = material('Relay machined chamfer bezel', '8E98A5', .26, .9)
    fascia = material('Relay satin graphite fascia', '171C22', .42, .3)
    void = material('Relay vent recess', '07090C', .8)
    rubber = material('Relay low-profile rubber foot', '15181C', .8)
    led = material('Relay emerald-teal status LED', '35F0C0', .25, glow=2.2)
    dot = material('Relay link activity LED', 'B8F7FF', .25, glow=1.8)
    port = material('Relay port cavity', '0B0E12', .6)
    w, d, h, z0 = 156.0, 112.0, 36.0, 3.0

    for x in (-60, 60):
        for y in (-40, 40):
            cylinder('Relay rubber foot', 7, z0, (x, y, z0 / 2), rubber, sides=20, edge=.4)
    round_box('Relay anodized chassis', (w, d, h), (0, 0, z0 + h / 2), shell, 9, 1.4, arc=8)
    # Machined chamfer frame around a graphite fascia.
    round_box('Relay front chamfered bezel', (w + .6, h + .6, 6), (0, -d / 2 + 1.5, z0 + h / 2), trim, 7.5, 1.6, axis='Y', arc=8)
    cz = z0 + h / 2
    plate('Relay graphite fascia', (w - 14, h - 9, 1.2), (0, cz, d / 2 + 1.6), fascia, edge=.3)
    plate('Relay louver recess', (w - 32, 20, .8), (0, cz + 3.5, d / 2 + 2.3), void, edge=.2)
    for i in range(8):
        plate('Relay horizontal louver', (w - 34, 1.3, 1.6), (0, cz + 3.5 - 8.4 + i * 2.4, d / 2 + 2.9), shell, edge=.3)
    plate('Relay LED well', (48, 3.4, .8), (-36, z0 + 6.2, d / 2 + 2.3), void, edge=.2)
    plate('Relay emerald status bar', (42, 1.4, .9), (-36, z0 + 6.2, d / 2 + 2.8), led, edge=.2)
    for i, x in enumerate((20, 28, 36)):
        cylinder('Relay link LED', 1.0, 1.0, (x, -d / 2 - 2.0, z0 + 6.2), dot if i < 2 else led, axis='Y', sides=14, edge=.1)
    cylinder('Relay power button', 2.8, 1.0, (58, -d / 2 - 2.0, z0 + 6.2), trim, axis='Y', sides=24, edge=.25)
    # Top: brushed inlay and thin cooling ribs.
    plate('Relay top inlay', (w - 30, d - 30, .5), (0, 0, z0 + h + .1), fascia, axis='Z', edge=.2)
    for i in range(11):
        plate('Relay top rib', (w - 46, 1.2, .8), (0, -30 + i * 6, z0 + h + .5), void, axis='Z', edge=.2)
    # Rear I/O: two Ethernet, USB-C, DC jack.
    for x in (-50, -26):
        plate('Relay Ethernet cavity', (15, 12, 1.6), (x, cz, -d / 2 - .4), port, edge=.3)
        plate('Relay Ethernet shield', (17, 14, 1.0), (x, cz, -d / 2 - .1), trim, edge=.3)
    plate('Relay USB-C cavity', (9, 3.4, 1.4), (0, cz, -d / 2 - .5), port, edge=.6)
    cylinder('Relay DC jack', 4.6, 2.4, (40, d / 2 + .6, cz), trim, axis='Y', sides=24, edge=.3)
    cylinder('Relay DC jack bore', 2.2, 2.6, (40, d / 2 + 1.0, cz), port, axis='Y', sides=20, edge=0)

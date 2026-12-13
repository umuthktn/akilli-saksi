"""Circuit schematic of the target device (Figure 2), net-label style:
open circles with the same name are the same net."""
import schemdraw
import schemdraw.elements as elm

schemdraw.config(font="Carlito", fontsize=11, lw=1.1)


def tag(d, start, text, direction="right", length=1.5):
    ln = getattr(elm.Line().at(start), direction)().length(length)
    d.add(ln)
    d.add(elm.Dot(open=True).at(ln.end))
    loc = {"right": "right", "left": "left", "up": "top", "down": "bottom"}[direction]
    d.add(elm.Label().at(ln.end).label(text, loc=loc,
                                       halign={"right": "left", "left": "right"}.get(direction, "center")))
    return ln


def box(label, pins, at):
    return elm.Ic(pins=pins, edgepadW=2.6, edgepadH=0.5, pinspacing=1.4, leadlen=0.6,
                  label=label, lblsize=11).right().at(at)


P = elm.IcPin
with schemdraw.Drawing(file="fig_schematic.png", dpi=200, show=False) as d:
    # ---------------- ESP32 (centre) ----------------
    ic = elm.Ic(pins=[
        P(name="GPIO34 / ADC1_6", anchorname="SOIL", side="left", slot="4/4"),
        P(name="GPIO35 / ADC1_7", anchorname="LIGHT", side="left", slot="3/4"),
        P(name="GPIO4", anchorname="DHT", side="left", slot="2/4"),
        P(name="GPIO27", anchorname="FLOAT", side="left", slot="1/4"),
        P(name="GPIO26", anchorname="RELAY", side="right", slot="4/4"),
        P(name="GPIO21 / SDA", anchorname="SDA", side="right", slot="3/4"),
        P(name="GPIO22 / SCL", anchorname="SCL", side="right", slot="2/4"),
        P(name="3V3 out", anchorname="V33", side="right", slot="1/4"),
        P(name="VIN 5V", anchorname="VIN", side="top"),
        P(name="GND", anchorname="GND", side="bottom"),
    ], edgepadW=2.0, edgepadH=0.8, pinspacing=1.4, leadlen=0.8,
        label="ESP32 DevKit\n(ESP-32S, 30 pin)", lblsize=12).at((0, 0))
    d += ic
    tag(d, ic.SOIL, "SOIL", "left")
    tag(d, ic.LIGHT, "LIGHT", "left")
    tag(d, ic.DHT, "DHT", "left")
    tag(d, ic.FLOAT, "FLOAT", "left")
    tag(d, ic.RELAY, "RELAY_IN", "right")
    tag(d, ic.SDA, "SDA", "right")
    tag(d, ic.SCL, "SCL", "right")
    tag(d, ic.V33, "3V3", "right")
    tag(d, ic.VIN, "5V", "up", 0.8)
    tag(d, ic.GND, "GND", "down", 0.8)

    # ---------------- left column ----------------
    LX = -17
    pr = box("Capacitive\nsoil probe\nv1.2", [P(name="VCC", side="right", slot="3/3"),
                                               P(name="GND", side="right", slot="2/3"),
                                               P(name="AOUT", side="right", slot="1/3")], (LX, 6.0))
    d += pr
    tag(d, pr.VCC, "3V3", "right", 4.0)
    tag(d, pr.GND, "GND", "right", 4.0)
    a = elm.Line().at(pr.AOUT).right().length(2.0)
    d.add(a)
    d.add(elm.Dot().at(a.end))
    tag(d, a.end, "SOIL", "right", 2.0)
    r1 = elm.Resistor().at(a.end).down().length(2.2).label("R1  1 MΩ\npull-down", loc="bottom", ofst=0.2)
    d.add(r1)
    tag(d, r1.end, "GND", "down", 0.4)

    y = -2.0
    d.add(elm.Dot(open=True).at((LX + 1.5, y + 2.2)))
    d.add(elm.Label().at((LX + 1.5, y + 2.2)).label("3V3", loc="top"))
    ldr = elm.Photoresistor().at((LX + 1.5, y + 2.2)).down().length(2.4).label("LDR\n5 mm", loc="top")
    d.add(ldr)
    d.add(elm.Dot().at(ldr.end))
    tag(d, ldr.end, "LIGHT", "right", 4.5)
    r2 = elm.Resistor().at(ldr.end).down().length(2.4).label("R2\n10 kΩ", loc="top")
    d.add(r2)
    tag(d, r2.end, "GND", "down", 0.4)

    dht = box("DHT22\n(AM2302)", [P(name="VCC", side="right", slot="3/3"),
                                  P(name="DATA", side="right", slot="2/3"),
                                  P(name="GND", side="right", slot="1/3")], (LX, -10.0))
    d += dht
    v = elm.Line().at(dht.VCC).right().length(2.0)
    d.add(v)
    d.add(elm.Dot().at(v.end))
    tag(d, v.end, "3V3", "right", 2.0)
    da = elm.Line().at(dht.DATA).right().length(2.0)
    d.add(da)
    d.add(elm.Dot().at(da.end))
    tag(d, da.end, "DHT", "right", 2.0)
    d.add(elm.Resistor().endpoints(da.end, v.end).label("R3\n10 kΩ", loc="bottom", ofst=0.15))
    tag(d, dht.GND, "GND", "right", 4.0)

    sy = -15.0
    d.add(elm.Dot(open=True).at((LX + 0.5, sy)))
    d.add(elm.Label().at((LX + 0.5, sy)).label("GND", loc="left", halign="right"))
    sw = elm.Switch().right().at((LX + 0.5, sy)).length(3.0).label("Float switch\n(closed = level OK)", loc="top")
    d.add(sw)
    tag(d, sw.end, "FLOAT  (INPUT_PULLUP)", "right", 2.0)

    # ---------------- right column ----------------
    RX = 12
    rl = elm.Ic(pins=[P(name="IN", side="left", slot="3/3"), P(name="VCC", side="left", slot="2/3"),
                      P(name="GND", side="left", slot="1/3"),
                      P(name="COM", side="right", slot="2/2"), P(name="NO", side="right", slot="1/2")],
                edgepadW=1.2, edgepadH=0.5, pinspacing=1.4, leadlen=0.6,
                label="5 V relay\nmodule\n(1 channel)", lblsize=11).right().at((RX, 6.0))
    d += rl
    tag(d, rl.IN, "RELAY_IN", "left", 1.5)
    tag(d, rl.VCC, "5V", "left", 1.5)
    tag(d, rl.GND, "GND", "left", 1.5)
    tag(d, rl.COM, "5V", "right", 1.5)
    no = elm.Line().at(rl.NO).right().length(1.5)
    d.add(no)
    mo = elm.Motor().at(no.end).down().length(2.6).label("Pump\nDC 2.5-6 V", loc="bottom", ofst=0.2)
    d.add(mo)
    tag(d, mo.end, "GND", "down", 0.4)

    ol = elm.Ic(pins=[P(name="VCC", side="left", slot="4/4"), P(name="GND", side="left", slot="3/4"),
                      P(name="SCL", side="left", slot="2/4"), P(name="SDA", side="left", slot="1/4")],
                edgepadW=1.2, edgepadH=0.5, pinspacing=1.4, leadlen=0.6,
                label="0.96\" OLED\n128×64\nSSD1306 I²C", lblsize=11).right().at((RX, -4.0))
    d += ol
    tag(d, ol.VCC, "3V3", "left", 1.5)
    tag(d, ol.GND, "GND", "left", 1.5)
    tag(d, ol.SCL, "SCL", "left", 1.5)
    tag(d, ol.SDA, "SDA", "left", 1.5)

    sx, sy2 = RX + 2.0, -13.6
    src = elm.SourceV().at((sx, sy2)).up().length(3.0).label("5 V 2 A\nadapter", loc="bottom", ofst=0.3)
    d.add(src)
    tag(d, src.end, "5V", "up", 0.6)
    tag(d, (sx, sy2), "GND", "down", 0.6)

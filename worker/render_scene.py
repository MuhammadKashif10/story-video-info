"""Builds one storyboard scene in Blender (bpy) and renders its frames with Cycles.
Poses are computed from time for every frame, so any frame can be rendered alone."""
import json, math, random, sys
from pathlib import Path
import bpy
from mathutils import Matrix, Vector, noise

A = json.loads(sys.argv[1])
SB = json.load(open("storyboard.json"))
S = next(s for s in SB["scenes"] if s["id"] == A["scene"])
TIME, SETTING = S.get("time", "day"), S["setting"]
WX, STORM = S.get("weather", "clear"), S.get("weather") == "storm"
# Scenery depends on the place, not the scene, so it stays put from cut to cut and part to part.
WORLD = str(SB.get("series", SB["job"])) + S.get("place", SETTING)
rnd = random.Random(WORLD)
RIVER_W, WATER = 2.3, (-.3 if S.get("weather") == "storm" else -.62)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene, _mats = bpy.context.scene, {}


def rgb(h):
    v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in v) + (1,)


def mat(color, rough=.75, emit=0, vary=0, metal=0):
    k = (color, rough, emit, vary, metal)
    if k in _mats:
        return _mats[k]
    m = bpy.data.materials.new(color)
    m.use_nodes = True
    nt, b = m.node_tree, m.node_tree.nodes["Principled BSDF"]
    c = rgb(color)
    b.inputs["Base Color"].default_value, b.inputs["Roughness"].default_value, b.inputs["Metallic"].default_value = c, rough, metal
    if emit:
        b.inputs["Emission Color"].default_value, b.inputs["Emission Strength"].default_value = c, emit
    if vary:
        n, r = nt.nodes.new("ShaderNodeTexNoise"), nt.nodes.new("ShaderNodeValToRGB")
        g = nt.nodes.new("ShaderNodeNewGeometry")
        n.inputs["Scale"].default_value, n.inputs["Detail"].default_value = .45, 6
        r.color_ramp.elements[0].position, r.color_ramp.elements[1].position = .35, .65
        r.color_ramp.elements[0].color = tuple(x * (1 - vary) for x in c[:3]) + (1,)
        r.color_ramp.elements[1].color = tuple(min(1, x * (1 + vary)) for x in c[:3]) + (1,)
        nt.links.new(g.outputs["Position"], n.inputs["Vector"])
        nt.links.new(n.outputs[0], r.inputs[0])
        nt.links.new(r.outputs[0], b.inputs["Base Color"])
    _mats[k] = m
    return m


def done(material, parent=None, smooth=True, bevel=0, loc=None):
    o = bpy.context.object
    o.data.materials.append(material)
    if bevel:
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        b = o.modifiers.new("b", "BEVEL")
        b.width, b.segments = bevel, 3
    if smooth:
        o.data.polygons.foreach_set("use_smooth", [True] * len(o.data.polygons))
    if parent:
        o.parent = parent
    return o


def ball(m, r, at, parent=None, scale=(1, 1, 1), seg=32):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=seg, ring_count=seg // 2, radius=r, location=at)
    bpy.context.object.scale = scale
    return done(m, parent)


def box(m, size, at, parent=None, bevel=.03, rot=0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=at, rotation=(0, 0, rot))
    bpy.context.object.scale = size
    return done(m, parent, smooth=False, bevel=bevel)


def cone(m, r1, r2, h, at, parent=None, v=32, smooth=True, bevel=0, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cone_add(vertices=v, radius1=r1, radius2=r2, depth=h, location=at, rotation=rot)
    return done(m, parent, smooth, bevel)


def empty(at=(0, 0, 0), parent=None):
    o = bpy.data.objects.new("e", None)
    scene.collection.objects.link(o)
    o.location, o.parent = at, parent
    return o


def limb(m, r, length, at, parent, tip=None):
    """A capsule that hangs from a pivot, so rotating the pivot swings it."""
    p = empty(at, parent)
    cone(m, r * .85, r, length, (0, 0, -length / 2), p, 20)
    ball(m, r, (0, 0, 0), p, seg=20)
    ball(tip or m, r * 1.15, (0, 0, -length), p, seg=20)
    return p


def height(x, y):
    """Flat stage near the origin, rolling hills further out."""
    if SETTING == "room":
        return 0
    bank = 1
    if SETTING == "river":
        bank = max(0, min(1, (abs(x - bend(y)) - RIVER_W) / .7))
        bank = bank * bank * (3 - 2 * bank)
    return -1.5 * (1 - bank) + bank * land(x, y)


def bend(y):
    return 0 if y < 7 else 2.2 * math.sin((y - 7) * .13)


def land(x, y):
    d = max(0, math.hypot(x, y) - 11) / 18
    amp = {"desert": 3.2, "snow": 4, "shore": 1.2, "meadow": 3, "forest": 2.2, "village": 2.4, "river": 2.2}[SETTING]
    h = min(1, d) ** 1.5 * amp * (1 + noise.noise(Vector((x * .06, y * .06, 3.1))) * 1.1)
    if SETTING == "shore" and y > 5:
        h -= (y - 5) * .28 + min(1, d) * 2
    return h


# ---------------------------------------------------------------- props

def tree(g):
    cone(mat("#7a5236"), .17, .1, 1.7, (0, 0, .85), g, 14)
    for _ in range(6):
        a, r = rnd.uniform(0, 6.3), rnd.uniform(.15, .6)
        ball(mat(rnd.choice(["#4f9d45", "#5fae4c", "#3f8a41"])), rnd.uniform(.55, .85), (math.cos(a) * r, math.sin(a) * r, rnd.uniform(1.9, 2.8)), g, seg=20)


def pine(g):
    cone(mat("#6b4630"), .14, .1, .8, (0, 0, .4), g, 12)
    c = mat("#e9f1f5" if SETTING == "snow" else "#2f7348")
    for i in range(4):
        cone(mat("#2f6b4a") if i % 2 else c, .95 - i * .2, .05, 1.0, (0, 0, 1.05 + i * .55), g, 18)


def palm(g):
    for i in range(7):
        cone(mat("#9a7448"), .15 - i * .008, .13 - i * .008, .45, (.012 * i * i, 0, .2 + i * .42), g, 12)
    for i in range(9):
        a = i / 9 * 6.283
        for k in range(4):
            ball(mat("#3f9150"), .3, (.6 + math.cos(a) * (.3 + k * .33), math.sin(a) * (.3 + k * .33), 3.05 - k * k * .09), g, (1.0, 1.0, .18), 12)


def bush(g):
    for _ in range(4):
        ball(mat("#4a9444"), rnd.uniform(.25, .4), (rnd.uniform(-.35, .35), rnd.uniform(-.25, .25), .22), g, seg=16)


def rock(g):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=.5, location=(0, 0, .2))
    o = bpy.context.object
    for v in o.data.vertices:
        v.co *= 1 + .35 * noise.noise(v.co * 2.2 + Vector((rnd.random() * .01, g.location.x, 0)))
        v.co.z *= .7
    done(mat("#b88a5a" if SETTING == "desert" else "#8b9096", .9), g, False)


def flower(g):
    c = mat(rnd.choice(["#f2c230", "#ef6f8e", "#f4f1ea", "#a874e0"]))
    cone(mat("#4c9a48"), .015, .015, .3, (0, 0, .15), g, 6)
    for i in range(5):
        ball(c, .05, (math.cos(i * 1.257) * .06, math.sin(i * 1.257) * .06, .31), g, (1, 1, .5), 8)
    ball(mat("#e8a020"), .035, (0, 0, .33), g, seg=8)


def house(g):
    box(mat(rnd.choice(["#efe0c6", "#e8cfae", "#d9e3e0", "#f0d3c2"])), (3, 2.6, 2.2), (0, 0, 1.1), g, .05)
    r = mat(rnd.choice(["#b4543a", "#94493b", "#54708a"]))
    for s in (-1, 1):
        o = box(r, (3.5, 1.9, .14), (0, s * .75, 2.75), g, .03)
        o.rotation_euler.x = -s * .72
    for x in (-1.49, 1.49):
        me = bpy.data.meshes.new("gable")
        me.from_pydata([(x, -1.3, 2.15), (x, 1.3, 2.15), (x, 0, 3.25)], [], [(0, 1, 2)])
        me.materials.append(mat("#e8d6b8"))
        o = bpy.data.objects.new("gable", me)
        scene.collection.objects.link(o)
        o.parent = g
    box(mat("#7b4a2e"), (.75, .1, 1.45), (0, -1.32, .73), g)
    ball(mat("#d9b24a", .3, metal=1), .05, (.27, -1.39, .7), g, seg=10)
    glow = mat("#ffd27a", emit=5 if TIME == "night" else .4)
    for x in (-1, 1):
        box(mat("#6b4a33"), (.72, .08, .72), (x, -1.31, 1.25), g)
        box(glow, (.58, .1, .58), (x, -1.325, 1.25), g, .01)


def fence(g):
    m = mat("#b98d5e")
    for i in range(4):
        box(m, (.12, .08, .9), (i * .8 - 1.2, 0, .45), g)
    for z in (.35, .7):
        box(m, (2.7, .05, .1), (0, .05, z), g)


def campfire(g):
    for i in range(5):
        o = cone(mat("#5e3c26"), .06, .06, .8, (0, 0, .1), g, 10)
        o.rotation_euler = (1.45, 0, i * 1.257)
    for i in range(8):
        ball(mat("#85888c"), .12, (math.cos(i * .785) * .5, math.sin(i * .785) * .5, .06), g, seg=10)
    for r, z, c in ((.22, .32, "#ff6a1f"), (.15, .42, "#ffa62b"), (.08, .5, "#ffe08a")):
        cone(mat(c, emit=6), r, .01, .6, (0, 0, z), g, 12)
    light(g, (0, 0, .8), 160, "#ff9a4a", .25)


def lamp(g):
    cone(mat("#30343b", .4), .06, .05, 2.4, (0, 0, 1.2), g, 12)
    ball(mat("#ffe2a0", emit=8 if TIME != "day" else 1), .17, (0, 0, 2.5), g, seg=16)
    if TIME != "day":
        light(g, (0, 0, 2.5), 140, "#ffd08a", .2)


def well(g):
    cone(mat("#8f8d88"), .75, .75, .8, (0, 0, .4), g, 24, True, .04)
    cone(mat("#1c3a4a", .1), .6, .6, .02, (0, 0, .81), g, 24)
    for x in (-.65, .65):
        box(mat("#7b5434"), (.1, .1, 1.5), (x, 0, 1.4), g)
    for s in (-1, 1):
        box(mat("#a4513a"), (1.8, .8, .07), (0, s * .3, 2.2), g).rotation_euler.x = -s * .6


def table(g):
    m = mat("#9c6b42")
    box(m, (1.5, .85, .08), (0, 0, .75), g)
    for x in (-.65, .65):
        for y in (-.33, .33):
            box(m, (.08, .08, .72), (x, y, .36), g)


def chair(g):
    m = mat("#8a5a36")
    box(m, (.5, .5, .07), (0, 0, .45), g)
    box(m, (.5, .06, .6), (0, .23, .78), g)
    for x in (-.2, .2):
        for y in (-.2, .2):
            box(m, (.06, .06, .45), (x, y, .22), g)


def chest(g):
    box(mat("#8a5630"), (1, .6, .5), (0, 0, .25), g, .04)
    o = cone(mat("#9c6538"), .3, .3, 1, (0, 0, .5), g, 24)
    o.rotation_euler.y = math.pi / 2
    box(mat("#e0b040", .3, metal=1), (.16, .05, .2), (0, -.31, .47), g, .01)


def boat(g):
    m = mat("#a5643c")
    ball(m, .9, (0, 0, .35), g, (1.7, .7, .5))
    ball(mat("#5e3a24"), .8, (0, 0, .55), g, (1.7, .66, .35))
    cone(mat("#7b5434"), .05, .04, 2.6, (0, 0, 1.6), g, 10)
    cone(mat("#f3ead8"), 1.0, .02, 1.9, (.02, 0, 1.95), g, 3, False).scale = (.8, .04, 1)


def stone(m, size, at, g, r):
    o = box(m, size, at, g, .05)
    o.rotation_euler = (r.uniform(-.04, .04), r.uniform(-.04, .04), r.uniform(-.05, .05))


def wood_bridge(g, p):
    """Built from the right bank. progress 0-1. broken leaves stubs and floating planks."""
    r, m = random.Random("wood"), [mat("#b98a55"), mat("#a87843"), mat("#c79a63")]
    n, prog = 24, p.get("progress", 1)
    for i in range(n):
        u = (i + .5) / n
        x = 3.2 - 6.4 * u
        if u > prog:
            continue
        if p.get("broken") and .3 < u < .72:
            if i % 2:
                o = box(m[i % 3], (.22, 1.15, .06), (x + r.uniform(-.3, .3), r.uniform(-1.6, .9), WATER + .05), g)
                o.rotation_euler = (r.uniform(-.2, .2), r.uniform(-.3, .3), r.uniform(0, 3))
            continue
        o = box(m[i % 3], (.25, 1.2, .06), (x, r.uniform(-.04, .04), DECK - .03), g)
        o.rotation_euler = (r.uniform(-.03, .03), r.uniform(-.04, .04), r.uniform(-.05, .05))
        if i % 4 == 1:
            for y in (-.55, .55):
                cone(m[1], .055, .05, 2.6, (x, y, DECK - .55), g, 10)
                box(m[2], (1.1, .05, .06), (x, y, DECK + .68), g).rotation_euler.y = r.uniform(-.08, .08)


def stone_bridge(g, p):
    """Built from the left bank. progress 0-1. filled closes the gap with loose planks."""
    r, m = random.Random("stone"), [mat("#9b9a94", .95), mat("#87877f", .95), mat("#adaba2", .95)]
    n, prog = 13, p.get("progress", 1)
    for i in range(n):
        u, x = (i + .5) / n, -3.2 + 6.4 * (i + .5) / n
        if u > prog:
            continue
        for k in range(3):
            stone(m[(i + k) % 3], (.5, .44, .26), (x, (k - 1) * .45, DECK - .13), g, r)
        for y in (-.62, .62):
            stone(m[(i * 2) % 3], (.46, .2, .36), (x, y, DECK + .14), g, r)
        if i % 4 == 0:
            for z in range(5):
                stone(m[(i + z) % 3], (.72, 1.25, .38), (x, 0, DECK - .45 - z * .38), g, r)
    if p.get("filled"):
        w, x = [mat("#b98a55"), mat("#a87843"), mat("#c79a63")], -3.2 + 6.4 * prog
        for k in range(4):
            o = box(w[k % 3], (3.3 - x + .3, .24, .07), ((x + 3.3) / 2, (k - 1.5) * .28, DECK + .01), g)
            o.rotation_euler = (0, r.uniform(-.015, .015), r.uniform(-.03, .03))


def stone_pile(g):
    r, m = random.Random("pile"), [mat("#9b9a94", .95), mat("#87877f", .95), mat("#adaba2", .95)]
    for i, (x, y, z) in enumerate([(-.5, 0, 0), (0, .1, 0), (.5, 0, 0), (-.25, .4, 0), (.25, .45, 0), (-.25, .1, 1), (.25, .15, 1), (0, .15, 2)]):
        stone(m[i % 3], (.46, .4, .26), (x, y, .13 + z * .27), g, r)


def plank_pile(g):
    r, m = random.Random("plank"), [mat("#b98a55"), mat("#a87843"), mat("#c79a63")]
    for i in range(9):
        o = box(m[i % 3], (1.7, .2, .07), (r.uniform(-.1, .1), (i % 3 - 1) * .23, .05 + i // 3 * .08), g)
        o.rotation_euler.z = r.uniform(-.09, .09)


DECK = .22


def deck(x, y):
    """Walking height on a finished stretch of bridge, or None."""
    for p in S.get("props", []):
        if p["type"] in ("wood_bridge", "stone_bridge") and abs(y - p["at"][1]) < .75 and abs(x - p["at"][0]) < 3.3:
            u = (3.2 - x + p["at"][0]) / 6.4 if p["type"] == "wood_bridge" else (x - p["at"][0] + 3.2) / 6.4
            if p.get("filled") or u <= p.get("progress", 1) and not (p.get("broken") and .3 < u < .72):
                return DECK + .02
    return None


def cloud(g):
    g.location.z = 9
    for _ in range(6):
        ball(mat("#ffffff", 1), rnd.uniform(.7, 1.3), (rnd.uniform(-1.8, 1.8), rnd.uniform(-.5, .5), rnd.uniform(-.2, .4)), g, (1, 1, .7), 16)


def light(parent, at, power, color, radius):
    l = bpy.data.lights.new("l", "POINT")
    l.energy, l.color, l.shadow_soft_size = power, rgb(color)[:3], radius
    o = bpy.data.objects.new("l", l)
    scene.collection.objects.link(o)
    o.location, o.parent = at, parent


def add_prop(p):
    global rnd
    x, y = p["at"]
    rnd = random.Random(f"{WORLD}{p['type']}{x:.2f},{y:.2f}")
    g = empty((x, y, height(x, y)))
    if p["type"] == "glb":
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(Path("assets") / p["file"]))
        for o in set(bpy.data.objects) - before:
            if o.parent is None:
                o.parent = g
    elif p["type"] in ("wood_bridge", "stone_bridge"):
        g.location.z = 0
        globals()[p["type"]](g, p)
    else:
        globals()[p["type"]](g)
    g.scale = [p.get("scale", 1)] * 3
    g.rotation_euler.z = math.radians(p.get("turn", 0))


# ---------------------------------------------------------------- characters

class Person:
    def __init__(self, c):
        self.h = c.get("height", 1.6)
        k = self.h / 1.6
        self.root = empty()
        self.body = empty((0, 0, 0), self.root)
        self.root.scale = (k, k, k)
        skin, cloth = mat(c.get("skin", "#c98f68"), .6), mat(c.get("color", "#d9534f"), .85)
        dark, hair = mat(c.get("trousers", "#3b4a63"), .85), mat(c.get("hair", "#2b1d16"), .7)
        self.legs = [limb(dark, .09, .5, (s * .12, 0, .58), self.body, mat("#4a3427")) for s in (-1, 1)]
        dress = c.get("outfit") == "dress"
        cone(cloth, .36 if dress else .25, .15, .72 if dress else .56, (0, 0, .68 if dress else .8), self.body, 32, True, .04)
        ball(cloth, .165, (0, 0, 1.05), self.body, (1.1, .95, .6))
        self.arms = [limb(cloth, .06, .4, (s * .21, 0, 1.04), self.body, skin) for s in (-1, 1)]
        self.head = empty((0, 0, 1.12), self.body)
        ball(skin, .25, (0, 0, .24), self.head, (1, .95, 1.02), 48)
        ball(hair, .268, (0, .035, .285), self.head, (1, .95, .98), 48)
        ball(skin, .235, (0, -.045, .215), self.head, (1, .93, 1), 48)
        ball(skin, .03, (0, -.265, .2), self.head, seg=12)
        if c.get("hair_style") == "long":
            ball(hair, .22, (0, .13, .08), self.head, (1.05, .6, 1.4))
        if c.get("beard"):
            ball(hair, .15, (0, -.15, .06), self.head, (1, .75, .95))
        if c.get("hat"):
            cone(mat(c["hat"]), .36, .34, .03, (0, 0, .42), self.head, 32)
            cone(mat(c["hat"]), .23, .17, .24, (0, 0, .53), self.head, 32, True, .03)
        self.eyes = [ball(mat("#1b1512", .15), .032, (s * .085, -.245, .25), self.head, (1, .6, 1.25), 16) for s in (-1, 1)]
        self.mouth = ball(mat("#7a2f2a"), .04, (0, -.262, .125), self.head, (1, .4, .3), 16)
        self.brows = [box(hair, (.1, .03, .022), (s * .087, -.262, .315), self.head, .008) for s in (-1, 1)]
        if c.get("moustache"):
            for s in (-1, 1):
                ball(hair, .045, (s * .038, -.262, .158), self.head, (1.1, .45, .4), 14).rotation_euler.y = s * .25
        if c.get("turban"):
            tb = mat(c["turban"], .9)
            for i in range(3):
                ball(tb, .27 - i * .035, (0, .02, .37 + i * .055), self.head, (1.08, 1.08, .36), 32).rotation_euler = (.12, .14 * (-1) ** i, 0)
        self.item = None

    def carry(self, what):
        self.item = empty((0, -.36, .82), self.body)
        if what == "stone":
            box(mat("#9b9a94", .95), (.36, .28, .24), (0, 0, 0), self.item, .05)
        else:
            box(mat("#b98a55"), (1.3, .18, .06), (0, 0, 0), self.item)

    def pose(self, act, t, seed, talking, mood="neutral"):
        amp, f = {"walk": (.55, 1.7), "run": (.95, 2.7)}.get(act, (0, 1))
        sw = math.sin(t * f * 6.283)
        self.body.location.z = abs(math.cos(t * f * 6.283)) * .05 * (amp > 0) + math.sin(t * 1.9 + seed) * .006
        self.body.rotation_euler.x = {"walk": .05, "run": .2}.get(act, 0)
        for i, s in enumerate((1, -1)):
            self.legs[i].rotation_euler.x = sw * amp * s
            self.arms[i].rotation_euler = (-sw * amp * .8 * s, (.12 if i == 0 else -.12), 0)
        self.head.rotation_euler = (math.sin(t * .8 + seed) * .04, 0, math.sin(t * .55 + seed * 2) * .12)
        if act == "talk":
            self.arms[0].rotation_euler = (-.7 + math.sin(t * 3.1) * .25, .25, 0)
            self.arms[1].rotation_euler = (-.5 + math.sin(t * 2.3 + 1) * .3, -.25, 0)
        elif act == "wave":
            self.arms[0].rotation_euler = (0, 2.5 + math.sin(t * 9) * .3, 0)
        elif act == "jump":
            self.body.location.z = max(0, math.sin(t * 6.283 * .9)) * .45
            for i, s in enumerate((1, -1)):
                self.arms[i].rotation_euler = (0, s * (1.2 + self.body.location.z * 2), 0)
        elif act == "angry":            # leaning in, one arm jabbing
            self.body.rotation_euler.x = .1 + math.sin(t * 5) * .02
            self.arms[0].rotation_euler = (-1.35 + math.sin(t * 7) * .28, .1, 0)
            self.arms[1].rotation_euler = (.25, -.45, 0)
            self.head.rotation_euler = (.06, 0, math.sin(t * 6) * .07)
        elif act == "cheer":
            self.body.location.z = abs(math.sin(t * 5)) * .12
            for i, s in enumerate((1, -1)):
                self.arms[i].rotation_euler = (0, s * (2.55 + math.sin(t * 10) * .2), 0)
        elif act == "build":            # hammering
            self.body.rotation_euler.x = .28
            self.arms[0].rotation_euler = (-1.1 - max(0, math.sin(t * 8)) * 1.1, .1, 0)
            self.arms[1].rotation_euler = (-.9, -.1, 0)
        elif act == "reach":
            self.body.location.z, self.body.rotation_euler.x = -.3, .75
            self.legs[0].rotation_euler.x, self.legs[1].rotation_euler.x = -1.2, .5
            self.arms[0].rotation_euler = (-1.5 + math.sin(t * 4) * .08, .05, 0)
            self.arms[1].rotation_euler = (-1.2, -.2, 0)
        elif act == "hang":             # hands hold the deck edge, legs kick
            self.body.location.z = -1.42 + math.sin(t * 3) * .03
            for i, s in enumerate((1, -1)):
                self.arms[i].rotation_euler = (0, s * 3.0, 0)
                self.legs[i].rotation_euler.x = math.sin(t * 5 + i * 2) * .45
        elif act == "sit":
            self.body.location.z = -.42
            for l in self.legs:
                l.rotation_euler.x = -1.45
        if self.item:
            for a in self.arms:
                a.rotation_euler = (-1.0, 0, 0)
        tilt, lift = {"angry": (.5, -.012), "sad": (-.4, .012), "scared": (-.45, .035), "happy": (-.12, .02)}.get(mood, (0, 0))
        for i, s in enumerate((-1, 1)):
            self.brows[i].rotation_euler.y = -s * tilt
            self.brows[i].location.z = .315 + lift
        if mood == "scared":
            self.body.rotation_euler.y = math.sin(t * 31) * .012
        blink = .1 if (t + seed) % 3.7 < .13 else (1.25 if mood == "scared" else .72 if mood == "angry" else 1)
        for e in self.eyes:
            e.scale.z = 1.25 * blink
        self.mouth.scale.z = .3 + (abs(math.sin(t * 11)) * abs(math.sin(t * 3.7 + 1)) * 1.1 if talking else 0)


class Animal:
    def __init__(self, c):
        self.h = c.get("height", .8)
        k = self.h / .8
        self.root = empty()
        self.root.scale = (k, k, k)
        self.body = empty((0, 0, 0), self.root)
        fur, dark = mat(c.get("color", "#c98a4b"), .9), mat(c.get("hair", "#5a3a22"), .9)
        ball(fur, .24, (0, .1, .48), self.body, (.95, 1.6, .95))
        self.legs = [limb(fur, .055, .34, (x, y, .4), self.body, dark) for x, y in ((-.13, -.16), (.13, -.16), (-.13, .36), (.13, .36))]
        self.tail = empty((0, .45, .55), self.body)
        ball(fur, .07, (0, .16, .1), self.tail, (1, 2.6, 1), 16)
        self.head = empty((0, -.28, .68), self.body)
        ball(fur, .19, (0, 0, .05), self.head)
        ball(mat("#f0e2cc"), .1, (0, -.15, 0), self.head, (1, 1.1, .8))
        ball(mat("#1b1512", .2), .035, (0, -.26, .03), self.head, seg=14)
        for s in (-1, 1):
            cone(dark, .07, .01, .2, (s * .11, .02, .24), self.head, 14)
        self.eyes = [ball(mat("#1b1512", .15), .028, (s * .075, -.165, .11), self.head, seg=14) for s in (-1, 1)]

    def pose(self, act, t, seed, talking, mood="neutral"):
        amp, f = {"walk": (.5, 1.9), "run": (.9, 3)}.get(act, (0, 1))
        sw = math.sin(t * f * 6.283)
        for i, s in enumerate((1, -1, -1, 1)):
            self.legs[i].rotation_euler.x = sw * amp * s
        self.body.location.z = abs(sw) * .04 * (amp > 0) + (max(0, math.sin(t * 5.6)) * .35 if act == "jump" else 0)
        self.tail.rotation_euler = (.3, 0, math.sin(t * 6) * .5)
        self.head.rotation_euler = (math.sin(t * 1.1 + seed) * .08 - (.12 if talking else 0) * abs(math.sin(t * 9)), 0, math.sin(t * .7 + seed) * .2)
        for e in self.eyes:
            e.scale.z = .1 if (t + seed) % 4.1 < .13 else 1


# ---------------------------------------------------------------- world

def build_world():
    top, low, sun_c, sun_e, el, bg = {
        "day": ("#4d9be0", "#d4ebf7", "#fff1d8", 3.6, 48, .75),
        "sunset": ("#5b5c9e", "#ffc08e", "#ffc08a", 3.0, 20, 1.05),
        "night": ("#0a1230", "#35508c", "#a9c0ff", 1.7, 42, .9)}[TIME]
    if WX != "clear":
        top, low, sun_c, sun_e, el, bg = {
            "day": ("#3f4d5e", "#8b98a3", "#cfdcea", 1.3, 55, .75),
            "sunset": ("#3a3a50", "#a07f78", "#e0b090", 1.4, 20, .7),
            "night": ("#0b1120", "#33435c", "#a9c0ff", 1.3, 45, .9)}[TIME]
        if STORM:
            top, low, sun_e, bg = {"night": ("#070b16", "#24324a", 1.0, .85)}.get(TIME, ("#263241", "#6b7b8a", 1.2, .95))
    w = scene.world = bpy.data.worlds.new("w")
    w.use_nodes = True
    n, l = w.node_tree.nodes, w.node_tree.links
    c, s, r = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeSeparateXYZ"), n.new("ShaderNodeValToRGB")
    b = n.get("Background") or n.new("ShaderNodeBackground")
    out = n.get("World Output") or n.new("ShaderNodeOutputWorld")
    r.color_ramp.elements[0].color, r.color_ramp.elements[1].color = rgb(low), rgb(top)
    r.color_ramp.elements[1].position = .55
    b.inputs[1].default_value = bg * (.35 if SETTING == "room" else 1)
    SKY.update(node=b.inputs[1], base=b.inputs[1].default_value)
    for x, y in ((c.outputs["Generated"], s.inputs[0]), (s.outputs[2], r.inputs[0]), (r.outputs[0], b.inputs[0]), (b.outputs[0], out.inputs[0])):
        l.new(x, y)
    if SETTING == "room":
        room()
        return
    d = bpy.data.lights.new("sun", "SUN")
    d.energy, d.color, d.angle = sun_e, rgb(sun_c)[:3], .04 if WX == "clear" else .5
    SKY.update(sun=d, sun_base=sun_e)
    o = bpy.data.objects.new("sun", d)
    scene.collection.objects.link(o)
    o.rotation_euler = (math.radians(90 - el), 0, math.radians(-38))
    if TIME == "night" and WX == "clear":
        ball(mat("#f5f0dc", emit=3), 2.6, (-22, 60, 27))
        for _ in range(140):
            a, e = rnd.uniform(.3, 2.85), rnd.uniform(.12, 1.1)
            ball(mat("#ffffff", emit=6), rnd.uniform(.05, .13), (80 * math.cos(a) * math.cos(e), 80 * math.sin(a) * math.cos(e), 80 * math.sin(e)), seg=6)
    col = {"meadow": "#6fae4a", "forest": "#56893f", "desert": "#dfb273", "snow": "#eef4f8", "village": "#7dab55", "shore": "#ecd6a2", "river": "#6fa04c"}[SETTING]
    N, R = 180, 60
    warp = lambda k: (lambda v: (abs(v) * .22 + abs(v) ** 3 * .78) * math.copysign(R, v))((k / N - .5) * 2)   # fine near the stage
    vs = [(warp(i), warp(j)) for j in range(N + 1) for i in range(N + 1)]
    me = bpy.data.meshes.new("ground")
    me.from_pydata([(x, y, height(x, y)) for x, y in vs], [], [(j * (N + 1) + i, j * (N + 1) + i + 1, (j + 1) * (N + 1) + i + 1, (j + 1) * (N + 1) + i) for j in range(N) for i in range(N)])
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.materials.append(mat(col, .95, vary=.05 if SETTING == "snow" else .18))
    scene.collection.objects.link(bpy.data.objects.new("ground", me))
    if SETTING == "river":
        water()
    if SETTING == "shore":
        box(mat("#2d8fb0", .08), (160, 110, .02), (0, 61, -.35), None, 0)
    far = {"desert": "#c78f5a", "snow": "#c9d8e6", "shore": "#6f93a8"}.get(SETTING, "#6e93a0")
    for i in range(9):
        x, h = -56 + i * 14 + rnd.uniform(-4, 4), rnd.uniform(8, 17)
        cone(mat(far, .95), h * 1.25, .4, h, (x, 62 + rnd.uniform(0, 8), h / 2 - 2), None, 7, False)
    if TIME != "night":
        for _ in range(5):
            g = empty((rnd.uniform(-26, 26), rnd.uniform(26, 44), 0))
            cloud(g)
            g.location.z = rnd.uniform(12, 19)
    kinds = {"meadow": (["tree", "bush", "flower", "flower", "rock"], 46), "forest": (["tree", "pine", "pine", "bush"], 75),
             "desert": (["rock", "rock", "palm"], 20), "snow": (["pine", "pine", "rock"], 40), "village": (["tree", "bush", "flower"], 30),
             "shore": (["palm", "rock"], 12), "river": (["tree", "tree", "bush", "flower", "rock"], 44)}[SETTING]
    used, own, wr = [], [p["at"] for p in S.get("props", []) if "bridge" not in p["type"]], random.Random(WORLD)
    n = tries = 0
    while n < kinds[1] and tries < 2000:      # scenery stays off the stage and out of the camera's path
        tries += 1
        x, y, k = wr.uniform(-24, 24), wr.uniform(-3, 30), wr.choice(kinds[0])
        if k == "flower":
            x, y = wr.uniform(-7, 7), wr.uniform(1, 9)
        size, turn = wr.uniform(.85, 1.5), wr.uniform(0, 360)
        if SETTING == "river" and abs(x - bend(y)) < 4.4:
            continue
        if k == "flower":
            pass
        elif y < 5 and abs(x) < 7.5 or SETTING == "shore" and y > 4:
            continue
        if any(math.hypot(x - a, y - b) < 2.2 for a, b in used):
            continue
        if k != "flower":
            used.append((x, y))
        n += 1
        if all(math.hypot(x - a, y - b) > 1.8 for a, b in own):
            add_prop({"type": k, "at": [x, y], "scale": size, "turn": turn})
    if SETTING == "village":
        for x, y, t in ((-7, 7, 25), (-1.5, 10, 0), (5.5, 8, -20), (11, 13, -30), (-12, 14, 30)):
            if all(math.hypot(x - a, y - b) > 3 for a, b in [p["at"] for p in S.get("props", [])]):
                add_prop({"type": "house", "at": [x, y], "turn": t})


SKY = {}


def water():
    m = mat("#3f7f8c" if WX == "clear" else "#3d5a62", .12)
    nt = m.node_tree
    c, mp, n, bp = (nt.nodes.new("ShaderNode" + k) for k in ("NewGeometry", "Mapping", "TexNoise", "Bump"))
    mp.inputs["Scale"].default_value = (1.5, .55, 1)
    n.inputs["Scale"].default_value, n.inputs["Detail"].default_value = 1.5, 5
    bp.inputs["Strength"].default_value, bp.inputs["Distance"].default_value = (.9, .35) if STORM else (.45, .12)
    for a, b in ((c.outputs["Position"], mp.inputs["Vector"]), (mp.outputs[0], n.inputs["Vector"]), (n.outputs[0], bp.inputs["Height"]),
                 (bp.outputs[0], nt.nodes["Principled BSDF"].inputs["Normal"])):
        nt.links.new(a, b)
    box(m, (15, 110, .02), (0, 25, WATER), None, 0)
    SKY["flow"] = mp.inputs["Location"]


def make_rain():
    r = random.Random("rain")
    n = 1500 if STORM else 800
    drops = [(r.uniform(-7, 7), r.uniform(-13, 9), r.uniform(0, 9)) for _ in range(n)]
    me = bpy.data.meshes.new("rain")
    me.from_pydata([(0, 0, 0)] * (n * 3), [], [(i * 3, i * 3 + 1, i * 3 + 2) for i in range(n)])
    me.materials.append(mat("#c4d3e0", .5, emit=.35))
    o = bpy.data.objects.new("rain", me)
    scene.collection.objects.link(o)
    SKY.update(rain=me, drops=drops)


def animate_world(t):
    if "flow" in SKY:
        SKY["flow"].default_value[1] = t * (1.5 if STORM else .45)
    if "rain" in SKY:
        slant, co = .28 if STORM else .06, []
        for x, y, z in SKY["drops"]:
            z = (z - t * 13) % 9 - .5
            x += slant * z
            if (Vector((x, y, z)) - camera.location).length < 4:   # too close to the lens
                z = -9
            co += (x, y, z, x + .011, y, z, x + slant * .42, y, z + .42)
        SKY["rain"].vertices.foreach_set("co", co)
        SKY["rain"].update()
    if STORM and "sun" in SKY:
        f = max([math.exp(-(t - k) * 7) * (.6 + .4 * math.cos((t - k) * 60)) for k in FLASH if t >= k] or [0])
        SKY["sun"].energy, SKY["node"].default_value = SKY["sun_base"] + f * 7, SKY["base"] * (1 + f * 2.2)


def room():
    for i in range(12):
        box(mat(["#a9744a", "#b27d52", "#a06d45"][i % 3], .5), (12, .95, .1), (0, i - 6, -.05), None, .01)
    wall = mat("#e6d3b5", .95)
    box(wall, (12, .2, 5), (0, 4.6, 2.5), None, 0)
    for s in (-1, 1):
        box(wall, (.2, 11, 5), (s * 6, 0, 2.5), None, 0)
    box(mat("#7b5434"), (1.9, .12, 1.7), (2.4, 4.48, 2.3))
    box(mat({"day": "#bfe3ff", "sunset": "#ffb070", "night": "#2a3f7a"}[TIME], emit=2.2 if TIME != "night" else .8), (1.6, .14, 1.4), (2.4, 4.46, 2.3), None, 0)
    for v in (((.07, .16, 1.4)), ((1.6, .16, .07))):
        box(mat("#7b5434"), v, (2.4, 4.44, 2.3), None, 0)
    cone(mat("#a8443c", 1), 2, 2, .03, (0, .3, .015), None, 48)
    cone(mat("#e3bf78", 1), 1.6, 1.6, .035, (0, .3, .02), None, 48)
    a = bpy.data.lights.new("a", "AREA")
    a.energy, a.size, a.color = {"day": (330, 5, (1, .95, .88)), "sunset": (280, 5, (1, .8, .6)), "night": (420, 3.5, (1, .82, .6))}[TIME]
    o = bpy.data.objects.new("a", a)
    scene.collection.objects.link(o)
    o.location, o.rotation_euler = (-2.5, -3.5, 5.2), (.6, -.35, 0)


# ---------------------------------------------------------------- animate

ease = lambda u: u * u * (3 - 2 * u)
DUR = A["frames"] / A["fps"]
cast, FLASH = [], []
_r, _t = random.Random("flash" + S["id"]), .9
while _t < DUR - .4:           # same rule as worker.flashes, so thunder follows the light
    FLASH.append(round(_t, 2))
    _t += _r.uniform(2.6, 4.6)


def place(c, t):
    a, b = c.get("from", [0, 0]), c.get("to", c.get("from", [0, 0]))
    dist = math.hypot(b[0] - a[0], b[1] - a[1])
    speed = {"walk": 1.15, "run": 2.8}.get(c.get("action"), 1.15)
    need = min(DUR, dist / speed) if dist > .05 else 0      # arrive, then stand still
    u = 1 if not need else min(1, t / need)
    pos = Vector((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, 0))
    pos.z = height(pos.x, pos.y)
    d = deck(pos.x, pos.y)
    if d is not None:
        pos.z = max(pos.z, d)
    moving = u < 1
    face = math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) if moving else c.get("turn", 0)
    return pos, math.radians(face), moving


def pose_all(t):
    for i, (c, o) in enumerate(cast):
        pos, face, moving = place(c, t)
        act = c.get("action", "idle")
        if not moving and act in ("walk", "run"):
            act = "idle"
        elif moving and act not in ("walk", "run", "jump", "hang"):
            act = "walk"
        o.root.location, o.root.rotation_euler.z = pos, face
        talking = any(w == c["who"] and a < t < b for w, a, b in A["speech"])
        if talking and act == "idle":
            act = "talk"
        elif act == "talk" and not talking and any(w == c["who"] for w, _, _ in A["speech"]):
            act = "idle"
        o.pose(act, t, i * 1.7, talking, c.get("mood", "neutral"))
    cam = S.get("camera", {})
    u, tgt = ease(min(1, t / DUR)), cam.get("target")
    if isinstance(tgt, list):
        f, top = Vector((*tgt, height(*tgt))), 1.4
    else:
        who = [(c, o) for c, o in cast if tgt in (None, c["who"])]
        ps = [place(c, t)[0] for c, _ in who] or [Vector((0, 1, 0))]
        f = sum(ps, Vector()) / len(ps)
        top = max([o.h * (1.0 if isinstance(o, Person) else 1.1) for _, o in who] or [1.6])
        spread = max([(p - f).length for p in ps])
    d, z = {"close": (2.3, .86), "medium": (4.6, .62), "wide": (8.5, 1.15), "epic": (13.5, .9)}[cam.get("shot", "medium")]
    if not isinstance(tgt, list):
        d = max(d, d * .55 + spread * 2.3) * (max(.7, top / 1.6) if cam.get("shot") not in ("wide", "epic") else 1)
    if A["h"] > A["w"]:
        d *= 1.35
    mv, az, up = cam.get("move", "push"), math.radians(cam.get("angle", 0)), {"close": .12, "medium": .55, "wide": 1.0, "epic": 3.4}[cam.get("shot", "medium")]
    if mv == "push":
        d *= 1.12 - .24 * u
    elif mv == "pull":
        d *= .88 + .3 * u
    elif mv == "orbit":
        az += math.radians(-22 + 44 * u)
    elif mv == "crane":
        up += 2.6 * (1 - u)
    aim = f + Vector((0, 0, top * z))
    if mv == "pan":
        aim.x += (-.22 + .44 * u) * d
    p = aim + Vector((math.sin(az) * d, -math.cos(az) * d, up))
    if SETTING == "room":
        p.x, p.y = max(-5.6, min(5.6, p.x)), max(-9, min(4.2, p.y))
    p.z = max(p.z, height(p.x, p.y) + .35, WATER + .5 if SETTING == "river" else -9)
    if STORM:
        p += Vector((math.sin(t * 7.3), math.sin(t * 5.1 + 1), math.sin(t * 9.7 + 2))) * .018
    camera.location = p
    camera.rotation_euler = (aim - p).to_track_quat("-Z", "Y").to_euler()
    animate_world(t)


def gpu():
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            hits = [d for d in prefs.devices if d.type == kind]
            for d in prefs.devices:
                d.use = d.type == kind
            if hits:
                scene.cycles.device = "GPU"
                return kind
        except TypeError:
            pass
    return None


build_world()
for p in S.get("props", []):
    add_prop(p)
for c in S.get("cast", []):
    spec = SB["characters"][c["who"]]
    cast.append((c, (Animal if spec.get("type") == "animal" else Person)(spec)))
    if c.get("carry") and spec.get("type") != "animal":
        cast[-1][1].carry(c["carry"])
if WX != "clear" and SETTING != "room":
    make_rain()
cd = bpy.data.cameras.new("cam")
camera = bpy.data.objects.new("cam", cd)
scene.collection.objects.link(camera)
scene.camera, cd.lens, cd.clip_end = camera, 40, 400

R = scene.render
R.engine = "CYCLES"
R.resolution_x, R.resolution_y, R.resolution_percentage = A["w"], A["h"], 100
R.image_settings.file_format, R.image_settings.compression = "PNG", 15
R.use_persistent_data = True
cy = scene.cycles
cy.samples, cy.use_adaptive_sampling, cy.adaptive_threshold = A["samples"], True, .03
cy.max_bounces, cy.diffuse_bounces, cy.glossy_bounces, cy.sample_clamp_indirect = 5, 3, 2, 4
cy.use_denoising, cy.denoiser = True, "OPENIMAGEDENOISE"
kind = gpu()
print("render device:", kind or "CPU")
if A["need_gpu"] and not kind:
    sys.exit("no GPU found, stopping instead of burning units on the CPU")
cy.denoising_use_gpu = bool(kind)      # Colab lacks the OptiX denoiser weights, so always use OpenImageDenoise
try:
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
except TypeError:
    pass
out = Path(A["out"])
out.mkdir(parents=True, exist_ok=True)
for i in ([A["frames"] // 2] if A["still"] else range(A["frames"])):
    f = out / f"{i:05d}.png"
    if f.exists():
        continue
    pose_all(i / A["fps"])
    R.filepath = str(f)
    try:
        bpy.ops.render.render(write_still=True)
    except RuntimeError as e:
        if "denois" not in str(e).lower() or not cy.denoising_use_gpu:
            raise
        print("GPU denoiser unavailable, using the CPU for denoising")
        cy.denoising_use_gpu = False
        bpy.ops.render.render(write_still=True)

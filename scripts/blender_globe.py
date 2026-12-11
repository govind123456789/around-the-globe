"""60-second 'Around the Globe' animation.
In Blender GUI (Scripting tab -> Run Script): builds the scene only; press Space to play.
Command line: blender -b --python blender_globe.py -- [--test] [--out DIR] [--blend] [--frames A B]
(background mode renders automatically; add --render to force it in the GUI)."""
import bpy, math, random, sys
from mathutils import Vector

FPS, SECS = 12, 60
TEST = "--test" in sys.argv
OUT = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else bpy.app.tempdir + "globe_frames"
random.seed(7)
F = lambda s: int(s * FPS)

CITIES = {"Delhi":(28.6,77.2),"Mumbai":(19.1,72.9),"Tokyo":(35.7,139.7),"Sydney":(-33.9,151.2),
 "Cairo":(30.0,31.2),"Nairobi":(-1.3,36.8),"Lagos":(6.5,3.4),"London":(51.5,-0.1),"Paris":(48.9,2.4),
 "Moscow":(55.8,37.6),"Beijing":(39.9,116.4),"Singapore":(1.35,103.8),"Dubai":(25.2,55.3),
 "New York":(40.7,-74.0),"Mexico City":(19.4,-99.1),"Sao Paulo":(-23.5,-46.6),"Lima":(-12.0,-77.0),
 "Toronto":(43.7,-79.4),"Cape Town":(-33.9,18.4),"Jakarta":(-6.2,106.8),"Seoul":(37.6,127.0),
 "Istanbul":(41.0,29.0),"Los Angeles":(34.1,-118.2),"Buenos Aires":(-34.6,-58.4)}
R = 3.0
def pos(lat, lon, r=R):
    la, lo = math.radians(lat), math.radians(lon)
    return Vector((r*math.cos(la)*math.cos(lo), r*math.cos(la)*math.sin(lo), r*math.sin(la)))

# Clear the current scene by hand (read_factory_settings breaks bpy.context inside the GUI text editor)
for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.curves, bpy.data.materials, bpy.data.cameras, bpy.data.lights):
    for it in list(coll): coll.remove(it)
sc = bpy.context.scene
for o in list(sc.collection.objects): sc.collection.objects.unlink(o)
ACTIVE = lambda: bpy.context.view_layer.objects.active
sc.render.fps = FPS
sc.frame_start, sc.frame_end = 1, FPS*SECS
sc.render.resolution_x, sc.render.resolution_y = (480, 270) if TEST else (640, 360)
sc.render.engine = "CYCLES"  # CPU path: works headless with no GPU/OpenGL
sc.cycles.device = "CPU"; sc.cycles.samples = 12
sc.cycles.use_denoising = True; sc.cycles.max_bounces = 2
sc.render.image_settings.file_format = "PNG"
sc.render.filepath = OUT + "/f_"

w = bpy.data.worlds.new("w"); sc.world = w; w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (0.005, 0.008, 0.02, 1)

def mat(name, color, emit=0.0, rough=0.5):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = color
    b.inputs["Roughness"].default_value = rough
    if emit:
        b.inputs["Emission Color"].default_value = color
        b.inputs["Emission Strength"].default_value = emit
    return m

def key(obj, path, frame, val, idx=-1):
    setattr(obj, path, val); obj.keyframe_insert(path, frame=frame, index=idx)

# Globe + atmosphere
bpy.ops.mesh.primitive_uv_sphere_add(radius=R, segments=64, ring_count=32)
globe = ACTIVE(); globe.data.polygons.foreach_set('use_smooth', [True]*len(globe.data.polygons))
gm = mat("globe", (0.02, 0.06, 0.16, 1), rough=0.8)
nt = gm.node_tree; tex = nt.nodes.new("ShaderNodeTexNoise"); tex.inputs["Scale"].default_value = 3.2
tex.inputs["Detail"].default_value = 6
ramp = nt.nodes.new("ShaderNodeValToRGB")
ramp.color_ramp.elements[0].position = 0.48; ramp.color_ramp.elements[0].color = (0.01, 0.04, 0.14, 1)
ramp.color_ramp.elements[1].position = 0.52; ramp.color_ramp.elements[1].color = (0.05, 0.22, 0.14, 1)
nt.links.new(tex.outputs["Fac"], ramp.inputs[0])
nt.links.new(ramp.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
globe.data.materials.append(gm)
bpy.ops.mesh.primitive_uv_sphere_add(radius=R*1.04, segments=48, ring_count=24)
atm = ACTIVE()
am = mat("atm", (0.2, 0.5, 1, 1), emit=0.6); am.blend_method = "BLEND"
am.node_tree.nodes["Principled BSDF"].inputs["Alpha"].default_value = 0.025
atm.data.materials.append(am)

# Pivot so the whole globe spins; everything on the globe is parented to it
pivot = bpy.data.objects.new("pivot", None); sc.collection.objects.link(pivot)
globe.parent = atm.parent = pivot
key(pivot, "rotation_euler", 1, (0, 0, 0), 2)
key(pivot, "rotation_euler", FPS*SECS, (0, 0, math.radians(-420)), 2)

# City markers: pop in one by one over 8s–25s
names = list(CITIES)
cm = mat("city", (1, 0.75, 0.2, 1), emit=6)
cityobj = {}
for i, n in enumerate(names):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.06, location=pos(*CITIES[n], R*1.005))
    o = ACTIVE(); o.data.materials.append(cm); o.parent = pivot
    t0 = F(8 + 17*i/len(names))
    key(o, "scale", 1, (0, 0, 0)); key(o, "scale", t0, (0, 0, 0))
    key(o, "scale", t0 + 6, (1.6, 1.6, 1.6)); key(o, "scale", t0 + 12, (1, 1, 1))
    cityobj[n] = o

# Arcs: grow between 25s–45s
am2 = mat("arc", (0.3, 0.9, 1, 1), emit=4)
for i in range(30):
    a, b = random.sample(names, 2)
    p0, p1 = pos(*CITIES[a]), pos(*CITIES[b])
    mid = (p0 + p1).normalized() * (R + 0.4 + (p0 - p1).length*0.28)
    cu = bpy.data.curves.new("arc", "CURVE"); cu.dimensions = "3D"
    sp = cu.splines.new("BEZIER"); sp.bezier_points.add(2)
    for bp, p in zip(sp.bezier_points, (p0, mid, p1)):
        bp.co = p; bp.handle_left_type = bp.handle_right_type = "AUTO"
    cu.bevel_depth = 0.012; cu.bevel_resolution = 2; cu.use_fill_caps = True
    o = bpy.data.objects.new("arc", cu); sc.collection.objects.link(o)
    o.data.materials.append(am2); o.parent = pivot
    t0 = F(25 + 17*i/30); t1 = t0 + F(2.5)
    cu.bevel_factor_start = 0; cu.bevel_factor_end = 0
    cu.keyframe_insert("bevel_factor_end", frame=t0)
    cu.bevel_factor_end = 1; cu.keyframe_insert("bevel_factor_end", frame=t1)
    cu.bevel_factor_start = 0; cu.keyframe_insert("bevel_factor_start", frame=t1 + F(3))
    cu.bevel_factor_start = 1; cu.keyframe_insert("bevel_factor_start", frame=t1 + F(5))

# Bars rise 45s–54s
bm = mat("bar", (1, 0.3, 0.5, 1), emit=3)
for i, n in enumerate(names):
    h = random.uniform(0.3, 1.4)
    p = pos(*CITIES[n], R)
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = ACTIVE(); o.data.materials.append(bm); o.parent = pivot
    o.location = p.normalized() * (R + h/2)
    o.rotation_euler = p.to_track_quat("Z", "Y").to_euler()
    t0 = F(45 + 7*i/len(names))
    key(o, "scale", 1, (0, 0, 0)); key(o, "scale", t0, (0.001, 0.001, 0.001))
    key(o, "scale", t0 + F(2), (0.07, 0.07, h))

# Lights
bpy.ops.object.light_add(type="SUN", location=(5, -5, 6)); sun = ACTIVE()
sun.data.energy = 4; sun.rotation_euler = (math.radians(50), 0, math.radians(30))

# Camera on an orbit empty with dolly
tgt = bpy.data.objects.new("tgt", None); sc.collection.objects.link(tgt)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); sc.collection.objects.link(cam)
sc.camera = cam; cam.data.lens = 40
tc = cam.constraints.new("TRACK_TO"); tc.target = tgt; tc.track_axis = "TRACK_NEGATIVE_Z"; tc.up_axis = "UP_Y"
arm = bpy.data.objects.new("arm", None); sc.collection.objects.link(arm); cam.parent = arm
def cam_at(t, dist, elev, yaw):
    f = F(t); key(cam, "location", f, (0, -dist, 0)); key(arm, "rotation_euler", f, (math.radians(elev), 0, math.radians(yaw)))
for t, d, e, y in [(0, 30, 5, 0), (8, 18, 15, 20), (25, 16, 30, 60), (45, 14.5, 40, 120), (55, 16, 20, 160), (60, 26, 10, 190)]:
    cam_at(t, d, e, y)

# Captions (text overlay objects parented to camera, shown by timeline)
caps = [(0.5, 7, "AROUND THE GLOBE"), (8, 24, "24 cities. One planet."), (25, 44, "Everything is connected."),
        (45, 54, "Rising together."), (55, 59.5, "Keep exploring.")]
tm = mat("txt", (1, 1, 1, 1), emit=3)
for a, b, s in caps:
    cu = bpy.data.curves.new("t", "FONT"); cu.body = s; cu.align_x = "CENTER"; cu.size = 0.42
    o = bpy.data.objects.new("t", cu); sc.collection.objects.link(o); o.data.materials.append(tm)
    o.parent = cam; o.location = (0, -1.9, -9); o.rotation_euler = (0, 0, 0)
    key(o, "scale", 1, (0, 0, 0)); key(o, "scale", F(a), (0, 0, 0)); key(o, "scale", F(a) + 8, (1, 1, 1))
    key(o, "scale", F(b), (1, 1, 1)); key(o, "scale", F(b) + 8, (0, 0, 0))

if "--blend" in sys.argv: bpy.ops.wm.save_as_mainfile(filepath=OUT + "/globe.blend")
if "--frames" in sys.argv:
    a = int(sys.argv[sys.argv.index("--frames")+1]); b = int(sys.argv[sys.argv.index("--frames")+2])
    sc.frame_start, sc.frame_end = a, b
if bpy.app.background or "--render" in sys.argv:
    bpy.ops.render.render(animation=True)

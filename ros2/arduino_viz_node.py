#!/usr/bin/env python3
"""Live 3D view of an Arduino project in RViz2.

Draws the board and every part of the project (from parts.json) and keeps them live from the
bridge's topics:
  - each part is coloured by its health (green OK, teal idle, orange silent, red error, grey never)
  - each sensor value gets a bar that grows with the value, and a label with the number
  - an LED or other actuator lights up when it is switched on (/arduino/<id>/cmd)
  - a status line above the board lists every part
  - optional: a camera picture (--camera 0 = the laptop webcam, through Windows when ROS 2 is in WSL)

Topics in:  /arduino/<id> (Float32), /arduino/<id>/cmd (Float32), /arduino/health (String JSON)
Topics out: /arduino/markers (visualization_msgs/MarkerArray, frame "arduino"),
            /arduino/camera/image_raw (sensor_msgs/Image, only with --camera)

Run (ROS 2 sourced, bridge running):
    python3 arduino_viz_node.py --parts parts.json --board mega --rviz
--rviz writes view.rviz next to parts.json and opens RViz2 with it.
--print   prints the scene once as text, without ROS (for testing).
"""
import argparse
import json
import math
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

FRAME = "arduino"
BOARDS = {"mega": ("ARDUINO MEGA 2560", 0.1016, 0.0533), "uno": ("ARDUINO UNO", 0.0686, 0.0533),
          "nano": ("ARDUINO NANO", 0.045, 0.018)}
STATE_RGB = {"OK": (0.18, 0.8, 0.35), "IDLE": (0.1, 0.7, 0.75), "BY_EYE": (0.6, 0.6, 0.6),
             "SILENT": (1.0, 0.6, 0.1), "ERROR": (0.95, 0.2, 0.2), "NEVER": (0.45, 0.45, 0.45),
             "NOT_IN_SKETCH": (0.45, 0.45, 0.45), "NO_BOARD": (0.45, 0.45, 0.45), "": (0.55, 0.55, 0.6)}
GAP = 0.07          # metres between parts
BAR_H = 0.06        # a full bar


def load_parts(path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8")) if path else []
    if isinstance(data, dict):
        data = data.get("parts", [])
    return {p["id"]: p for p in data if p.get("id")}


def scale(pid: str, value: float) -> tuple[float, str]:
    """0..1 for the bar, and the label text."""
    if pid.endswith("raw"):
        return min(max(value / 1023, 0), 1), f"{value:.0f}"
    if pid.endswith(("dry", "alarm", "flag")):
        return (1.0 if value >= 0.5 else 0.0), ("YES" if value >= 0.5 else "no")
    if 0 <= value <= 100:
        return value / 100, f"{value:.1f} %"
    return min(abs(value) / 1000, 1), f"{value:g}"


def is_light(pid: str, part: dict) -> bool:
    t = f"{pid} {part.get('type', '')} {part.get('label', '')}".lower()
    return any(w in t for w in ("led", "lamp", "light", "buzzer"))


def is_soil(pid: str, part: dict) -> bool:
    t = f"{pid} {part.get('type', '')} {part.get('label', '')}".lower()
    return "soil" in t or "moist" in t


def soil_rgb(pct: float) -> tuple:
    f = min(max(pct / 100, 0), 1)
    dry, wet = (0.55, 0.35, 0.15), (0.15, 0.45, 0.95)
    return tuple(d + (w - d) * f for d, w in zip(dry, wet))


def world_sdf(parts: dict, board: str = "mega") -> str:
    """A Gazebo (Harmonic) world with the build on a table and a camera looking at it.
    The camera picture goes to the gz topic /arduino/gazebo/image (bridged to ROS 2)."""
    scene = build_scene(parts, {}, {"x": {}}, {}, board)
    for d in scene:                    # a real module board is green, not "unknown" grey
        if d["ns"] == "parts" and d["type"] == "cube":
            d["rgba"] = (0.1, 0.5, 0.25, 1)
    boxes = []
    for i, d in enumerate(x for x in scene if x["type"] in ("cube", "sphere") and x["ns"] not in ("bars", "bars_frame")):
        geo = (f"<sphere><radius>{d['scale'][0] / 2:.4f}</radius></sphere>" if d["type"] == "sphere" else
               "<box><size>{:.4f} {:.4f} {:.4f}</size></box>".format(*d["scale"]))
        r, g, b, a = d["rgba"]
        boxes.append(f"""
      <link name="{d['ns']}_{d['id']}_{i}"><pose>{d['pos'][0]:.4f} {d['pos'][1]:.4f} {d['pos'][2] + 0.75:.4f} 0 0 0</pose>
        <visual name="v"><geometry>{geo}</geometry>
          <material><diffuse>{r:.2f} {g:.2f} {b:.2f} {a:.2f}</diffuse><ambient>{r * .6:.2f} {g * .6:.2f} {b * .6:.2f} 1</ambient></material></visual></link>""")
    xs = [d["pos"][0] + k * d["scale"][0] / 2 for d in scene if d["type"] in ("cube", "sphere") for k in (-1, 1)]
    cx = (min(xs) + max(xs)) / 2
    return f"""<?xml version="1.0"?>
<sdf version="1.9">
  <world name="arduino_project">
    <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
    <plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
    <plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors"><render_engine>ogre2</render_engine></plugin>
    <light type="directional" name="sun"><pose>0 0 3 0 0 0</pose><diffuse>1 1 1 1</diffuse><direction>-0.4 0.3 -1</direction></light>
    <model name="table"><static>true</static><pose>0.1 0 0.37 0 0 0</pose>
      <link name="top"><visual name="v"><geometry><box><size>0.6 0.4 0.74</size></box></geometry>
        <material><diffuse>0.45 0.32 0.22 1</diffuse><ambient>0.3 0.2 0.15 1</ambient></material></visual></link></model>
    <model name="project"><static>true</static>{''.join(boxes)}
    </model>
    <model name="camera"><static>true</static><pose>{cx:.3f} -0.24 0.9 0 0.56 1.5708</pose>
      <link name="link"><sensor name="cam" type="camera"><always_on>1</always_on><update_rate>10</update_rate>
        <topic>arduino/gazebo/image</topic>
        <camera><horizontal_fov>1.0</horizontal_fov><image><width>640</width><height>480</height></image>
          <clip><near>0.02</near><far>10</far></clip></camera></sensor></link></model>
  </world>
</sdf>
"""


def build_scene(parts: dict, values: dict, health: dict, cmds: dict, board: str = "mega", t: float = 0.0) -> list:
    """The whole picture as plain dicts (no ROS): {ns, id, type, pos, scale, rgba, text?, points?}."""
    name, bw, bh = BOARDS.get(board.lower(), BOARDS["mega"])
    out = [dict(ns="board", id=0, type="cube", pos=(0, 0, 0.0008), scale=(bw, bh, 0.0016), rgba=(0.0, 0.45, 0.5, 1)),
           dict(ns="board", id=1, type="cube", pos=(-bw / 2 + 0.008, 0.012, 0.0045), scale=(0.016, 0.012, 0.007),
                rgba=(0.75, 0.75, 0.78, 1)),     # USB socket
           dict(ns="board", id=2, type="cube", pos=(0.01, 0, 0.0025), scale=(0.018, 0.018, 0.002),
                rgba=(0.1, 0.1, 0.12, 1)),       # the chip
           dict(ns="board", id=3, type="text", pos=(0, -bh / 2 - 0.012, 0.004), scale=(0, 0, 0.012),
                rgba=(1, 1, 1, 1), text=name)]
    # group sub-topics under their part: soil_raw and soil_dry belong to soil
    roots = [p for p in parts if p.split("_")[0] == p or p.split("_")[0] not in parts]
    for p in list(values) + list(health):
        if p not in parts and p.split("_")[0] not in parts and p not in roots:
            roots.append(p)
    status = []
    for i, root in enumerate(roots):
        part = parts.get(root, {})
        x, y = bw / 2 + 0.04 + GAP * i, 0.0
        h = health.get(root, {})
        state = h.get("state", "")
        rgb = STATE_RGB.get(state, STATE_RGB[""])
        kind = part.get("kind") or h.get("kind") or "sensor"
        base = i * 100
        out.append(dict(ns="wires", id=base, type="line", pos=(0, 0, 0), scale=(0.0012, 0, 0), rgba=(0.2, 0.6, 1.0, 1),
                        points=[(bw / 2, 0.01 - 0.006 * i, 0.002), (x - 0.012, 0.01 - 0.006 * i, 0.002), (x - 0.012, y, 0.002)]))
        if kind == "actuator" and is_light(root, part):
            c = cmds.get(root)
            if c is not None and c < 0:           # auto: follow the part's own dry/alarm flag if there is one
                c = next((values[k] for k in values if k.endswith(("dry", "alarm"))), 0.0)
            on = bool(c and c > 0)
            glow = 0.6 + 0.4 * math.sin(t * 6) if on else 0
            out.append(dict(ns="parts", id=base, type="sphere", pos=(x, y, 0.008), scale=(0.012, 0.012, 0.012),
                            rgba=(1.0, 0.15 + 0.2 * glow, 0.1, 1.0) if on else (0.35, 0.08, 0.08, 0.9)))
            label = f"{part.get('label') or root}: {'ON' if on else 'off'}" + (" (auto)" if cmds.get(root, 0) < 0 else "")
        else:
            col = rgb
            if is_soil(root, part) and state in ("OK", "") and root in values:
                col = soil_rgb(values[root])        # dry brown .. wet blue
            out.append(dict(ns="parts", id=base, type="cube", pos=(x, y, 0.003), scale=(0.022, 0.03, 0.006),
                            rgba=(*col, 1)))
            if is_soil(root, part):                 # the fork-shaped probe under the module
                for k in (-1, 1):
                    out.append(dict(ns="probe", id=base + (k > 0), type="cube", pos=(x + 0.005 * k, y - 0.005, -0.02),
                                    scale=(0.003, 0.002, 0.04), rgba=(0.85, 0.7, 0.3, 1)))
            label = part.get("label") or root
        out.append(dict(ns="labels", id=base, type="text", pos=(x, y - 0.035 - 0.014 * (i % 2), 0.004), scale=(0, 0, 0.011),
                        rgba=(1, 1, 1, 1), text=f"{label} [{state or '...'}]"))
        # one live bar per value that belongs to this part
        subs = [k for k in sorted(values) if k == root or k.split("_")[0] == root]
        for j, k in enumerate(subs):
            frac, txt = scale(k, values[k])
            hgt = max(BAR_H * frac, 0.001)
            bx = x - 0.012 + 0.012 * j
            hk = health.get(k, h).get("state", state)
            out.append(dict(ns="bars", id=base + j, type="cube", pos=(bx, y + 0.03, hgt / 2), scale=(0.008, 0.008, hgt),
                            rgba=(*STATE_RGB.get(hk, rgb), 0.95)))
            out.append(dict(ns="bars_frame", id=base + j, type="cube", pos=(bx, y + 0.03, BAR_H / 2),
                            scale=(0.009, 0.009, BAR_H), rgba=(1, 1, 1, 0.12)))
            out.append(dict(ns="values", id=base + j, type="text", pos=(bx, y + 0.03, BAR_H + 0.01 + 0.012 * j),
                            scale=(0, 0, 0.01), rgba=(1, 1, 0.6, 1), text=f"{k.split('_', 1)[-1] if k != root else root} {txt}"))
            status.append(f"{k} {txt}")
        if not subs:
            status.append(f"{root} {state or '...'}")
    right = bw / 2 + 0.04 + GAP * max(len(roots) - 1, 0)
    out.append(dict(ns="status", id=0, type="text", pos=((-bw / 2 + right) / 2, 0, 0.13 + 0.006 * len(status)),
                    scale=(0, 0, 0.011), rgba=(1, 1, 1, 1), text="\n".join(status) or "waiting for the board..."))
    return out


def split_words(scene: list) -> list:
    """RViz2 on some PCs (WSLg) draws a text marker's spaces so wide that only one word shows. So every
    word (and every line) becomes its own text marker, placed side by side along x."""
    out = []
    for d in scene:
        if d["type"] != "text":
            out.append(d)
            continue
        h = d["scale"][2]
        lines = d["text"].split("\n")
        for li, line in enumerate(lines):
            words = line.split()
            cw = 0.55 * h                                   # about one character wide
            width = sum(len(w) for w in words) * cw + max(len(words) - 1, 0) * cw
            x = d["pos"][0] - width / 2
            z = d["pos"][2] + (len(lines) - 1 - li) * 1.3 * h
            for k, w in enumerate(words):
                out.append(dict(d, id=d["id"] * 1000 + li * 40 + k, text=w,
                                pos=(x + len(w) * cw / 2, d["pos"][1], z)))
                x += (len(w) + 1) * cw
    return out


def rviz_config(camera: bool, gazebo: bool = False) -> str:
    """An RViz2 config: dark background, the markers, and a picture panel per camera."""
    cams = ([("Webcam", "/arduino/camera/image_raw")] if camera else []) + \
           ([("Gazebo camera", "/arduino/gazebo/image")] if gazebo else [])
    cam = "".join(f"""
    - Class: rviz_default_plugins/Image
      Enabled: true
      Name: {name}
      Topic:
        Depth: 1
        Durability Policy: Volatile
        Reliability Policy: Best Effort
        Value: {topic}
      Value: true""" for name, topic in cams)
    return f"""Panels:
  - Class: rviz_common/Displays
    Name: Displays
Visualization Manager:
  Class: ""
  Displays:
    - Class: rviz_default_plugins/Grid
      Enabled: true
      Name: Grid
      Cell Size: 0.05
      Plane Cell Count: 12
      Color: 60; 90; 95
      Value: true
    - Class: rviz_default_plugins/MarkerArray
      Enabled: true
      Name: Arduino project
      Topic:
        Depth: 5
        Durability Policy: Volatile
        Reliability Policy: Reliable
        Value: /arduino/markers
      Value: true{cam}
  Enabled: true
  Global Options:
    Background Color: 20; 30; 34
    Fixed Frame: {FRAME}
    Frame Rate: 30
  Name: root
  Tools:
    - Class: rviz_default_plugins/Interact
    - Class: rviz_default_plugins/MoveCamera
  Value: true
  Views:
    Current:
      Class: rviz_default_plugins/Orbit
      Distance: 0.3
      Focal Point:
        X: 0.05
        Y: 0
        Z: 0.02
      Pitch: 0.75
      Yaw: 4.2
      Name: Current View
      Target Frame: <Fixed Frame>
      Value: Orbit (rviz)
Window Geometry:
  Height: 760
  Width: 1200
  Hide Left Dock: false
"""


class CameraPipe:
    """Frames from a webcam: on Windows through camera_pipe.py (run with the Windows Python when ROS 2
    is in WSL, since WSL can't see the webcam). Each frame: b"FRM0" + w, h (uint16) + n (uint32) + n RGB bytes."""

    def __init__(self, cmd: list):
        self.p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def frames(self):
        f = self.p.stdout
        while True:
            head = f.read(12)
            if len(head) < 12:
                err = self.p.stderr.read().decode(errors="replace").strip()
                raise EOFError(err or "camera closed")
            magic, w, h, n = struct.unpack("<4sHHI", head)
            if magic != b"FRM0":
                raise EOFError(f"camera sent something else: {head!r}")
            yield w, h, f.read(n)

    def close(self):
        self.p.terminate()


def camera_cmd(args) -> list:
    here = Path(__file__).resolve().parent / "camera_pipe.py"
    if args.win_python and Path("/proc/version").exists() and "microsoft" in Path("/proc/version").read_text().lower():
        win = subprocess.run(["wslpath", "-w", str(here)], capture_output=True, text=True).stdout.strip()
        return [args.win_python, "-u", win, str(args.camera)]
    return [sys.executable, "-u", str(here), str(args.camera)]


def run_ros(args) -> int:
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data, QoSProfile, DurabilityPolicy
    from rclpy.executors import ExternalShutdownException
    from std_msgs.msg import Float32, String
    from visualization_msgs.msg import Marker, MarkerArray
    from geometry_msgs.msg import Point

    parts = load_parts(args.parts)
    TYPES = {"cube": Marker.CUBE, "sphere": Marker.SPHERE, "text": Marker.TEXT_VIEW_FACING, "line": Marker.LINE_STRIP}

    class Viz(Node):
        def __init__(self):
            super().__init__("arduino_viz")
            self.values, self.health, self.cmds, self.subs = {}, {}, {}, {}
            self.pub = self.create_publisher(MarkerArray, "/arduino/markers", 5)
            self.create_subscription(String, "/arduino/health", self.on_health, 5)
            self.create_timer(0.2, self.draw)
            self.create_timer(2.0, self.discover)
            self.t0 = time.time()
            try:     # the "arduino" frame exists for RViz (no "Global Status: Warn")
                from tf2_ros import StaticTransformBroadcaster
                from geometry_msgs.msg import TransformStamped
                tf = TransformStamped()
                tf.header.frame_id, tf.child_frame_id = "map", FRAME
                tf.header.stamp = self.get_clock().now().to_msg()
                tf.transform.rotation.w = 1.0
                self.tf = StaticTransformBroadcaster(self)
                self.tf.sendTransform(tf)
            except ImportError:
                pass
            for pid in parts:
                self.watch(pid)
            if args.camera is not None:
                from sensor_msgs.msg import Image
                self.img_pub = self.create_publisher(Image, "/arduino/camera/image_raw", qos_profile_sensor_data)
                threading.Thread(target=self.camera, args=(Image,), daemon=True).start()
            self.get_logger().info(f"live view of {len(parts)} parts on /arduino/markers")

        def watch(self, pid):
            if pid in self.subs or "/" in pid:
                return
            latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.subs[pid] = (
                self.create_subscription(Float32, f"/arduino/{pid}", lambda m, p=pid: self.values.__setitem__(p, m.data), 10),
                self.create_subscription(Float32, f"/arduino/{pid}/cmd", lambda m, p=pid: self.cmds.__setitem__(p, m.data), 10),
                # the bridge keeps the last command here, so one sent before the view started still counts
                self.create_subscription(Float32, f"/arduino/{pid}/state", lambda m, p=pid: self.cmds.__setitem__(p, m.data), latched))

        def discover(self):          # topics the board adds later (e.g. soil_raw) get watched too
            for name, _ in self.get_topic_names_and_types():
                if name.startswith("/arduino/") and name.count("/") == 2 and name not in ("/arduino/health", "/arduino/markers", "/arduino/camera", "/arduino/gazebo"):
                    self.watch(name.split("/")[2])

        def on_health(self, m):
            try:
                self.health = json.loads(m.data)
            except ValueError:
                pass
            for pid in self.health:
                self.watch(pid)

        def draw(self):
            arr = MarkerArray()
            stamp = self.get_clock().now().to_msg()
            for d in split_words(build_scene(parts, self.values, self.health, self.cmds, args.board, time.time() - self.t0)):
                m = Marker()
                m.header.frame_id, m.header.stamp = FRAME, stamp
                m.ns, m.id, m.type, m.action = d["ns"], d["id"], TYPES[d["type"]], Marker.ADD
                m.pose.position.x, m.pose.position.y, m.pose.position.z = map(float, d["pos"])
                m.pose.orientation.w = 1.0
                m.scale.x, m.scale.y, m.scale.z = (float(v) for v in d["scale"])
                m.color.r, m.color.g, m.color.b, m.color.a = (float(v) for v in d["rgba"])
                m.lifetime.sec = 1
                if "text" in d:
                    m.text = d["text"]
                for p in d.get("points", []):
                    m.points.append(Point(x=float(p[0]), y=float(p[1]), z=float(p[2])))
                arr.markers.append(m)
            self.pub.publish(arr)

        def camera(self, Image):
            try:
                cam = CameraPipe(camera_cmd(args))
                for w, h, data in cam.frames():
                    img = Image()
                    img.header.frame_id, img.header.stamp = "camera", self.get_clock().now().to_msg()
                    img.height, img.width, img.encoding, img.step, img.data = h, w, "rgb8", w * 3, data
                    self.img_pub.publish(img)
            except Exception as e:
                self.get_logger().error(f"camera: {e}")

    rclpy.init()
    node = Viz()
    rv = None
    if args.rviz:
        cfg = Path(args.parts).resolve().parent / "view.rviz"
        cfg.write_text(rviz_config(args.camera is not None, args.gazebo), encoding="utf-8")
        rv = subprocess.Popen(["rviz2", "-d", str(cfg)])
    try:
        while rclpy.ok() and (rv is None or rv.poll() is None):    # closing RViz ends the view
            rclpy.spin_once(node, timeout_sec=0.2)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if rv and rv.poll() is None:
            rv.terminate()
        node.destroy_node()
        rclpy.try_shutdown()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--parts", default="parts.json")
    ap.add_argument("--board", default="mega")
    ap.add_argument("--rviz", action="store_true", help="also open RViz2 with a ready view")
    ap.add_argument("--camera", type=int, default=None, help="webcam number (0 = the laptop camera)")
    ap.add_argument("--win-python", default="python.exe", help="Windows Python for the webcam when ROS 2 is in WSL")
    ap.add_argument("--gazebo", action="store_true", help="the RViz view also shows the Gazebo camera picture")
    ap.add_argument("--print", action="store_true", help="print the scene once without ROS (test)")
    ap.add_argument("--values", default="{}", help="with --print: JSON of values, e.g. '{\"soil\": 40}'")
    args = ap.parse_args(argv)
    if args.print:
        for d in build_scene(load_parts(args.parts), json.loads(args.values), {}, {}, args.board):
            print(d["ns"], d["type"], d.get("text", ""))
        return 0
    return run_ros(args)


if __name__ == "__main__":
    sys.exit(main())

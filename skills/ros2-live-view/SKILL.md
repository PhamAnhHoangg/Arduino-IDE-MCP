---
name: ros2-live-view
description: This skill should be used when the user wants to see their Arduino project live in ROS 2, RViz2 or Gazebo, e.g. "show my project in RViz", "live 3D view", "open Gazebo", "show the camera", "live taskbar in rviz2", "see the sensor values in ROS".
---

Show an Arduino project live in ROS 2 with the `arduino` tools. RViz2 draws the board and every part of the project; parts are coloured by health, every sensor value has a bar and a number, an LED glows when it is on, and a status line lists all values.

0. A project named by the user: pass its name as sketch_path. Never guess the board.
1. The sketch must use RosBridge (`#include "RosBridge.h"`, bridge.sensor / bridge.data / bridge.actuator). If it doesn't, `ros2` setup and add the calls (see the arduino-dev skill), keep the header index correct, then `check_sketch`.
2. Open the view only because the user asked for it: the RViz2 window comes to the front (WSLg windows can't be kept behind), so say so one line before. `ros2` action `view` with sketch_path. With the board plugged in, pass its port (e.g. COM5) so the bridge runs on the real board. Without a port the bridge starts with a PRETEND board: say so in the reply, every time.
3. Camera:
   - The laptop webcam picture: camera=0 (captured on Windows and passed into WSL; says if OpenCV or the camera is missing, or another app uses it).
   - Gazebo: gazebo=True runs a Gazebo world of the build on a table with a camera looking at it; its picture shows in RViz2. gazebo_gui=True also opens the Gazebo window. Gazebo is heavy: on a PC with little free RAM, offer RViz2 only first.
4. Reply in one or two lines: what is shown, whether the values are real or pretend, how to close it (close the RViz2 window, or `ros2` action `view_stop`). Ask the user for a screenshot only if they want one in the chat.
5. Switching a part from ROS 2 by hand: `ros2 topic pub -w 1 --once /arduino/led/cmd std_msgs/msg/Float32 "{data: 1}"` (-w 1 waits for the bridge; plain --once can be lost).
6. Values don't move: `ros2` action `topics` shows what ROS 2 receives; `ros2` check explains parts that don't answer. Errors: read ros2/view.log and ros2/bridge.log in the project folder.
7. Done: `ros2` action `view_stop`; `ros2` action `stop` ends the bridge and the view.

Never close the user's other apps; never move their mouse or keyboard focus. Uploading to the board still needs the user's OK.

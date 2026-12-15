"""Webcam frames to stdout for the ROS 2 live view (runs with the Windows Python, because WSL can't
see the laptop camera). Usage: python camera_pipe.py [camera number] [width] [fps]
Each frame: b"FRM0" + width, height (uint16) + size (uint32) + RGB bytes. Errors go to stderr."""
import struct
import sys
import time


def main() -> int:
    cam = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    width = int(sys.argv[2]) if len(sys.argv) > 2 else 320
    fps = float(sys.argv[3]) if len(sys.argv) > 3 else 10
    try:
        import cv2
    except ImportError:
        print("camera needs OpenCV in this Python: python -m pip install opencv-python", file=sys.stderr)
        return 2
    cap = cv2.VideoCapture(cam, cv2.CAP_DSHOW) if sys.platform == "win32" else cv2.VideoCapture(cam)
    if not cap.isOpened():
        print(f"camera {cam} did not open (in use by another app, or no camera)", file=sys.stderr)
        return 1
    out = sys.stdout.buffer
    try:
        while True:
            t = time.time()
            ok, frame = cap.read()
            if not ok:
                print("camera stopped sending pictures", file=sys.stderr)
                return 1
            h, w = frame.shape[:2]
            frame = cv2.resize(frame, (width, int(h * width / w)))
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            data = rgb.tobytes()
            out.write(struct.pack("<4sHHI", b"FRM0", rgb.shape[1], rgb.shape[0], len(data)) + data)
            out.flush()
            time.sleep(max(0, 1 / fps - (time.time() - t)))
    except (BrokenPipeError, OSError):
        return 0
    finally:
        cap.release()


if __name__ == "__main__":
    sys.exit(main())

"""Windows side of the WSL link: passes a COM port through stdin/stdout.

ROS 2 runs in WSL, which can't open Windows COM ports without usbipd-win (an admin install,
and the board must be attached again every time). Instead the bridge node, from inside WSL,
starts THIS script with the Windows Python (WSL can run Windows programs) and talks to the
board through its stdin/stdout. No network, no firewall prompt, no admin.

    python.exe serial_pipe.py COM5 115200
"""
import sys
import threading

import serial


def main() -> int:
    port = sys.argv[1]
    baud = int(sys.argv[2]) if len(sys.argv) > 2 else 115200
    try:
        ser = serial.Serial(port, baud, timeout=0.1)
    except Exception as e:  # tell the node why, in a line it shows
        sys.stdout.write(f"@PIPE_ERROR {port}: {e}\n")
        sys.stdout.flush()
        return 1
    out = sys.stdout.buffer

    def board_to_pc():
        while True:
            data = ser.read(256)
            if data:
                out.write(data)
                out.flush()

    threading.Thread(target=board_to_pc, daemon=True).start()
    for line in sys.stdin.buffer:      # PC -> board; ends when the node stops
        ser.write(line)
    ser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

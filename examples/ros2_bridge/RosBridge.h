// RosBridge.h - tiny Arduino side of the Arduino MCP ROS 2 serial bridge.
// Works on any board (Mega 2560, Uno, Nano, Nano 33 IoT). No extra library.
//
//   #include "RosBridge.h"
//   RosBridge bridge;
//   void setServo(float v) { servo.write((int)v); bridge.ok("servo"); }
//   void setup() {
//     Serial.begin(115200);
//     bridge.begin(Serial);
//     bridge.sensor("us");                 // -> ROS 2 topic /arduino/us
//     bridge.actuator("servo", setServo);  // <- ROS 2 topic /arduino/servo/cmd
//   }
//   void loop() {
//     bridge.update();                     // reads commands, says which parts exist
//     long cm = readDistance();
//     if (cm > 0) bridge.data("us", cm); else bridge.error("us", "no echo");
//   }
//
// Lines start with '@' so your own Serial.println() debug lines still work.
#pragma once
#include <Arduino.h>

typedef void (*RosCmdFn)(float value);

class RosBridge {
 public:
  static const uint8_t MAX_PARTS = 10;

  void begin(Stream &io) { _io = &io; _lastParts = 0; _n = 0; _len = 0; }

  void sensor(const char *id) { add(id, 's', 0); }
  void actuator(const char *id, RosCmdFn fn) { add(id, 'a', fn); }

  void data(const char *id, float value) {
    if (!_io) return;
    _io->print(F("@D ")); _io->print(id); _io->print(' '); _io->println(value, 3);
  }
  void ok(const char *id) {
    if (!_io) return;
    _io->print(F("@OK ")); _io->println(id);
  }
  void error(const char *id, const char *why) {
    if (!_io) return;
    _io->print(F("@ERR ")); _io->print(id); _io->print(' '); _io->println(why);
  }

  // Call every loop(). Sends the part list every 2 s and runs commands.
  void update() {
    if (!_io) return;
    if (millis() - _lastParts > 2000 || _lastParts == 0) {
      _lastParts = millis() | 1;
      _io->print(F("@PARTS "));
      for (uint8_t i = 0; i < _n; i++) {
        if (i) _io->print(',');
        _io->print(_id[i]); _io->print(':'); _io->print(_kind[i]);
      }
      _io->println();
    }
    while (_io->available()) {
      char c = _io->read();
      if (c == '\n' || c == '\r') {
        _buf[_len] = 0;
        if (_len) handle();
        _len = 0;
      } else if (_len < sizeof(_buf) - 1) {
        _buf[_len++] = c;
      }
    }
  }

 private:
  Stream *_io = 0;
  const char *_id[MAX_PARTS];
  char _kind[MAX_PARTS];
  RosCmdFn _fn[MAX_PARTS];
  uint8_t _n = 0;
  unsigned long _lastParts = 0;
  char _buf[40];
  uint8_t _len = 0;

  void add(const char *id, char kind, RosCmdFn fn) {
    if (_n >= MAX_PARTS) return;
    _id[_n] = id; _kind[_n] = kind; _fn[_n] = fn; _n++;
  }

  void handle() {  // "@C <id> <value>"
    if (_buf[0] != '@' || _buf[1] != 'C' || _buf[2] != ' ') return;
    char *id = _buf + 3;
    char *sp = strchr(id, ' ');
    if (!sp) return;
    *sp = 0;
    float v = atof(sp + 1);
    for (uint8_t i = 0; i < _n; i++) {
      if (_fn[i] && strcmp(_id[i], id) == 0) { _fn[i](v); return; }
    }
    error(id, "unknown part");
  }
};

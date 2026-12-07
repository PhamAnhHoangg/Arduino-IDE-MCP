// ROS 2 bridge example: HC-SR04 distance sensor + SG90 servo + on-board LED.
// Works on the Mega 2560 / Uno / Nano 33 IoT. Run arduino_bridge_node.py on the PC.
//   /arduino/us          distance in cm (std_msgs/Float32)
//   /arduino/servo/cmd   angle 0-180   (std_msgs/Float32)
//   /arduino/led/cmd     0 = off, 1 = on
#include <Servo.h>
#include "RosBridge.h"

// PART: HC-SR04 ultrasonic sensor -> D7/D6
// PART: SG90 servo -> D3
const int TRIG_PIN = 7;
const int ECHO_PIN = 6;
const int SERVO_PIN = 3;

RosBridge bridge;
Servo servo;

void setServo(float angle) {
  servo.write(constrain((int)angle, 0, 180));
  bridge.ok("servo");  // a servo can't say if it moved: watch it
}

void setLed(float v) {
  digitalWrite(LED_BUILTIN, v > 0.5 ? HIGH : LOW);
  bridge.ok("led");
}

long readCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long us = pulseIn(ECHO_PIN, HIGH, 30000UL);  // 0 = no echo
  return us ? (long)(us / 58UL) : -1;
}

void setup() {
  Serial.begin(115200);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(LED_BUILTIN, OUTPUT);
  servo.attach(SERVO_PIN);
  bridge.begin(Serial);
  bridge.sensor("us");
  bridge.actuator("servo", setServo);
  bridge.actuator("led", setLed);
  setServo(90);
  setLed(0);
}

unsigned long lastRead = 0;

void loop() {
  bridge.update();
  if (millis() - lastRead >= 100) {
    lastRead = millis();
    long cm = readCm();
    if (cm > 0) bridge.data("us", cm);
    else bridge.error("us", "no echo (check VCC, GND, TRIG, ECHO)");
  }
}

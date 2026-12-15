/*
  SOIL MOISTURE DETECTOR with ROS 2 (Arduino Mega 2560)

  LIBRARIES NEEDED: none to install. RosBridge.h is a small file in this
  folder (the ROS 2 link); the rest (pinMode, digitalWrite, analogRead,
  map, constrain, delay, Serial) is built into the Arduino core.

  WIRING
    Sensor AO  -> A0       (the moisture signal)
    Sensor VCC -> pin 7    (powered only while reading, so it corrodes less)
    Sensor GND -> GND
    LED        -> built-in on pin 13 (nothing to wire)

  WHAT IT DOES
    Every second: power the sensor, read it, turn the reading into 0-100 %,
    light the LED if the soil is dry (below 30 %), and print the values.
    ROS 2 (arduino_bridge_node.py on the PC) gets them as topics:
      /arduino/soil      moisture in %        /arduino/soil_raw  0..1023
      /arduino/soil_dry  1 = dry, 0 = ok      /arduino/led/cmd   -1 auto, 0 off, 1 on

  INDEX: which lines do what
    Lines 31-36  [1] Pins and the ROS 2 bridge
    Lines 38-42  [2] Settings: dry/wet calibration and the 'dry' limit
    Lines 44-48  [3] setLed(): what ROS 2 asks the LED to do
    Lines 50-61  [4] setup(): starts Serial, the bridge, and sets the pins
    Lines 63-70  [5] readMoisture(): powers the sensor, reads it, powers it off
    Lines 72-79  [6] loop(): converts to %, switches the LED
    Lines 81-91  [7] Sends the values to ROS 2 and prints them for the live plot
*/

// [1] PINS AND THE ROS 2 BRIDGE -------------------------------------------
#include "RosBridge.h"       // the ROS 2 link over the USB cable (file in this folder)
const int SENSOR_PIN = A0;   // sensor signal (AO) is read here
const int POWER_PIN = 7;     // gives the sensor power only while reading
const int LED_PIN = 13;      // built-in LED: on = soil is dry
RosBridge bridge;            // talks to arduino_bridge_node.py on the PC

// [2] SETTINGS: change after testing your sensor in air (dry) and in water (wet)
const int DRY_VALUE = 1023;  // raw reading in dry air
const int WET_VALUE = 300;   // raw reading in water
const int DRY_PERCENT = 30;  // below this %, the soil needs water
int ledMode = -1;            // -1 = automatic (on when dry), 0 = off, 1 = on

// [3] LED COMMAND from ROS 2: /arduino/led/cmd -----------------------------
void setLed(float value) {
  ledMode = value < 0 ? -1 : (value > 0.5 ? 1 : 0);  // -1 auto, 0 off, 1 on
  bridge.ok("led");                                   // tell ROS 2 the LED answered
}

// [4] SETUP: runs once when the board starts --------------------------------
void setup() {
  Serial.begin(115200);           // USB serial, 115200 baud (ROS 2 bridge / live plot)
  pinMode(POWER_PIN, OUTPUT);     // pin 7 powers the sensor
  pinMode(LED_PIN, OUTPUT);       // pin 13 drives the LED
  digitalWrite(POWER_PIN, LOW);   // sensor off until we read it
  bridge.begin(Serial);           // the bridge uses the same USB serial
  bridge.sensor("soil");          // -> /arduino/soil (moisture %)
  bridge.sensor("soil_raw");      // -> /arduino/soil_raw (0..1023)
  bridge.sensor("soil_dry");      // -> /arduino/soil_dry (1 = dry)
  bridge.actuator("led", setLed); // <- /arduino/led/cmd
}

// [5] READ THE SENSOR: power on, wait, read, power off -----------------------
int readMoisture() {
  digitalWrite(POWER_PIN, HIGH);  // sensor on
  delay(10);                      // let the reading settle
  int raw = analogRead(SENSOR_PIN);  // 0..1023 (high = dry, low = wet)
  digitalWrite(POWER_PIN, LOW);   // sensor off again, so it corrodes less
  return raw;
}

// [6] LOOP: runs again and again, once a second ------------------------------
void loop() {
  bridge.update();                // runs ROS 2 commands, lists the parts every 2 s
  int raw = readMoisture();
  int percent = constrain(map(raw, DRY_VALUE, WET_VALUE, 0, 100), 0, 100);  // raw -> 0..100 %
  bool dry = percent < DRY_PERCENT;
  bool ledOn = ledMode == -1 ? dry : ledMode == 1;   // automatic, or what ROS 2 asked
  digitalWrite(LED_PIN, ledOn ? HIGH : LOW);

  // [7] SEND to ROS 2, then PRINT: e.g. "raw:640 moisture:50 OK" (live plot)
  bridge.data("soil", percent);
  bridge.data("soil_raw", raw);
  bridge.data("soil_dry", dry ? 1 : 0);
  Serial.print("raw:");
  Serial.print(raw);
  Serial.print(" moisture:");
  Serial.print(percent);
  Serial.println(dry ? " DRY" : " OK");
  delay(1000);                    // wait 1 s before the next reading
}

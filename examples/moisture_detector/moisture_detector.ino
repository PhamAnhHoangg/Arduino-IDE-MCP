/*
  SOIL MOISTURE DETECTOR (Arduino Mega 2560)

  LIBRARIES NEEDED: none. Everything used (pinMode, digitalWrite, analogRead,
  map, constrain, delay, Serial) is built into the Arduino core.

  WIRING
    Sensor AO  -> A0       (the moisture signal)
    Sensor VCC -> pin 7    (powered only while reading, so it corrodes less)
    Sensor GND -> GND
    LED        -> built-in on pin 13 (nothing to wire)

  WHAT IT DOES
    Every second: power the sensor, read it, turn the reading into 0-100 %,
    light the LED if the soil is dry (below 30 %), and print the values.

  INDEX: which lines do what
    Lines 26-29  [1] Pins: which pin is used for what
    Lines 31-34  [2] Settings: dry/wet calibration and the 'dry' limit
    Lines 36-42  [3] setup(): starts Serial and sets the pins
    Lines 44-51  [4] readMoisture(): powers the sensor, reads it, powers it off
    Lines 53-58  [5] loop(): converts to %, switches the LED
    Lines 60-67  [6] Prints raw value, moisture % and DRY/OK over USB
*/

// [1] PINS ---------------------------------------------------------------
const int SENSOR_PIN = A0;   // sensor signal (AO) is read here
const int POWER_PIN = 7;     // gives the sensor power only while reading
const int LED_PIN = 13;      // built-in LED: on = soil is dry

// [2] SETTINGS: change after testing your sensor in air (dry) and in water (wet)
const int DRY_VALUE = 1023;  // raw reading in dry air
const int WET_VALUE = 300;   // raw reading in water
const int DRY_PERCENT = 30;  // below this %, the soil needs water

// [3] SETUP: runs once when the board starts --------------------------------
void setup() {
  Serial.begin(115200);           // USB serial, 115200 baud (Serial Monitor / live plot)
  pinMode(POWER_PIN, OUTPUT);     // pin 7 powers the sensor
  pinMode(LED_PIN, OUTPUT);       // pin 13 drives the LED
  digitalWrite(POWER_PIN, LOW);   // sensor off until we read it
}

// [4] READ THE SENSOR: power on, wait, read, power off -----------------------
int readMoisture() {
  digitalWrite(POWER_PIN, HIGH);  // sensor on
  delay(10);                      // let the reading settle
  int raw = analogRead(SENSOR_PIN);  // 0..1023 (high = dry, low = wet)
  digitalWrite(POWER_PIN, LOW);   // sensor off again, so it corrodes less
  return raw;
}

// [5] LOOP: runs again and again, once a second ------------------------------
void loop() {
  int raw = readMoisture();
  int percent = constrain(map(raw, DRY_VALUE, WET_VALUE, 0, 100), 0, 100);  // raw -> 0..100 %
  bool dry = percent < DRY_PERCENT;
  digitalWrite(LED_PIN, dry ? HIGH : LOW);   // LED on when dry

  // [6] PRINT: e.g. "raw:640 moisture:50 OK" (numbers for the live plot)
  Serial.print("raw:");
  Serial.print(raw);
  Serial.print(" moisture:");
  Serial.print(percent);
  Serial.println(dry ? " DRY" : " OK");
  delay(1000);                    // wait 1 s before the next reading
}

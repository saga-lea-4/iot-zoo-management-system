// Enclosure node: temperature, humidity, light level and the lamp, all on one ESP32 DevKit.
//   - reads the DHT22 and posts it to /api/device/reading
//   - reports the lamp state and whether the room is dark to /api/device/light/<enclosure>
//   - the server answers with the schedule and mode, and this board switches the lamp:
//       auto = follow the schedule, force_on / force_off = staff override
// Board: ESP32 Dev Module.  Libraries: "DHT sensor library" (Adafruit) and "Adafruit Unified Sensor".
//
// Wiring (3.3V): DHT22 VCC->3V3, GND->GND, DATA->GPIO 4
//                LDR: 3V3 -> LDR -> GPIO 34 -> 10k -> GND
//                Lamp: relay IN1 -> GPIO 26 (relay VCC -> 5V/VIN, GND -> GND), or an LED + 220 ohm on GPIO 26
//
// If the lamp should not run on the relay yet, use an LED and set LAMP_ACTIVE_LOW to 0 in config.h.

#include <WiFi.h>
#include <HTTPClient.h>
#include <DHT.h>
#include <time.h>
#include "config.h"

DHT dht(DHT_PIN, DHT22);

String mode = "auto";           // auto / force_on / force_off, from the server
String onTime = "07:00";
String offTime = "19:00";
bool lampOn = false;
bool timeKnown = false;
unsigned long lastSend = 0;
bool firstLoop = true;

void setLamp(bool on) {
  lampOn = on;
  bool level = LAMP_ACTIVE_LOW ? !on : on;
  digitalWrite(LAMP_PIN, level ? HIGH : LOW);
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("Connecting to WiFi");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) { delay(500); Serial.print("."); }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("\nConnected, IP: "); Serial.println(WiFi.localIP());
    configTime(19800, 0, "pool.ntp.org", "time.google.com");   // India time, UTC+5:30
  } else {
    Serial.println("\nWiFi not connected, will retry");
  }
}

int minutesNow() {
  struct tm t;
  if (!getLocalTime(&t, 50)) return -1;
  timeKnown = true;
  return t.tm_hour * 60 + t.tm_min;
}

int toMinutes(const String &hhmm) {
  return hhmm.substring(0, 2).toInt() * 60 + hhmm.substring(3, 5).toInt();
}

// The same rule as the server's lighting.py, including schedules that cross midnight.
bool shouldBeOn(int nowMin) {
  if (mode == "force_on") return true;
  if (mode == "force_off") return false;
  if (nowMin < 0) return lampOn;                     // clock not set yet: keep the current state
  int on = toMinutes(onTime), off = toMinutes(offTime);
  if (on == off) return false;
  if (on < off) return nowMin >= on && nowMin < off;
  return nowMin >= on || nowMin < off;
}

// Pull a string value out of a small JSON reply such as {"mode":"auto","on_time":"07:00"}
String jsonString(const String &json, const char *key) {
  String k = String("\"") + key + "\":\"";
  int i = json.indexOf(k);
  if (i < 0) return "";
  i += k.length();
  int j = json.indexOf('"', i);
  return j < 0 ? "" : json.substring(i, j);
}

void sendReading() {
  float humidity = dht.readHumidity();
  float temp = dht.readTemperature();
  if (isnan(humidity) || isnan(temp)) {
    Serial.println("DHT read failed, check wiring");
    return;
  }
  char body[128];
  snprintf(body, sizeof(body), "{\"enclosure_id\":\"%s\",\"temp\":%.1f,\"humidity\":%.1f}", ENCLOSURE_ID, temp, humidity);
  HTTPClient http;
  http.begin(String(SERVER_BASE) + "/api/device/reading");
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  int code = http.POST((uint8_t *)body, strlen(body));
  Serial.printf("%s -> HTTP %d\n", body, code);
  http.end();
}

void reportLight() {
  int ldr = analogRead(LDR_PIN);
  bool dark = LDR_ENABLED && ldr < LDR_DARK_BELOW;
  char body[96];
  snprintf(body, sizeof(body), "{\"state\":\"%s\",\"ldr_dark\":%s}", lampOn ? "on" : "off", dark ? "true" : "false");
  HTTPClient http;
  http.begin(String(SERVER_BASE) + "/api/device/light/" + ENCLOSURE_ID);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  int code = http.POST((uint8_t *)body, strlen(body));
  Serial.printf("light %s, LDR %d (%s) -> HTTP %d\n", lampOn ? "ON" : "OFF", ldr, !LDR_ENABLED ? "LDR off" : (dark ? "dark" : "bright"), code);
  if (code == 200) {
    String reply = http.getString();
    String m = jsonString(reply, "mode"), a = jsonString(reply, "on_time"), b = jsonString(reply, "off_time");
    if (m.length()) mode = m;
    if (a.length() == 5) onTime = a;
    if (b.length() == 5) offTime = b;
  }
  http.end();
}

void setup() {
  Serial.begin(115200);
  pinMode(LAMP_PIN, OUTPUT);
  setLamp(false);
  analogReadResolution(12);
  dht.begin();
  delay(2000);
  connectWiFi();
}

void loop() {
  connectWiFi();
  if (firstLoop || millis() - lastSend >= SEND_INTERVAL_MS) {
    firstLoop = false;
    lastSend = millis();
    if (WiFi.status() == WL_CONNECTED) {
      sendReading();
      reportLight();
    } else {
      Serial.println("No WiFi, skipping this round");
    }
  }
  bool want = shouldBeOn(minutesNow());
  if (want != lampOn) {
    setLamp(want);
    Serial.printf("Lamp -> %s (mode %s, schedule %s-%s)\n", want ? "ON" : "OFF", mode.c_str(), onTime.c_str(), offTime.c_str());
  }
  delay(200);
}

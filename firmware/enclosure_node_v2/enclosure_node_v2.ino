// Enclosure node v2: DHT22 + DS3231 clock + LDR module + LED strip lamp on one ESP32 DevKit.
//   - posts temperature and humidity to /api/device/reading
//   - switches the lamp by schedule, and uses the LDR to check that it really lit
//   - keeps running the lamp schedule with no WiFi and no server: the time comes from the
//     DS3231, and the last schedule is kept in flash memory
// Board: ESP32 Dev Module.
// Libraries: "DHT sensor library", "Adafruit Unified Sensor", "RTClib" (all by Adafruit), "FastLED".
//
// Wiring:
//   DHT22       VCC->3V3  GND->GND  DATA->GPIO 4  (bare 4-pin sensor: also 10k from DATA to 3V3)
//   ZS-042      VCC->3V3  GND->GND  SDA->GPIO 21  SCL->GPIO 22
//   LDR module  VCC->3V3  GND->GND  AO->GPIO 34   (DO is not used)
//   LED strip   5V->3V3   GND->GND  DI->GPIO 26   (the DI end, never DO; on VIN this strip ignores the 3.3V data)

#include <WiFi.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <Wire.h>
#include <time.h>
#include <esp_sntp.h>
#include <DHT.h>
#include <RTClib.h>
#include <FastLED.h>
#include "config.h"

#if LAMP_IS_STRIP
CRGB pixels[LAMP_PIXELS];
#endif

const unsigned long WIFI_RETRY_MS = 20000;
const unsigned long OVERRIDE_MAX_MS = 3UL * 60 * 60 * 1000;   // same 3 hours as the server
const long IST_OFFSET = 19800;                                // UTC+5:30

DHT dht(DHT_PIN, DHT22);
RTC_DS3231 rtc;
Preferences prefs;

bool rtcFound = false;
volatile bool ntpArrived = false;
String mode = "auto";            // auto / force_on / force_off
String onTime = "07:00";
String offTime = "19:00";
bool lampOn = false;
unsigned long lampChangedAt = 0;
unsigned long lastSend = 0;
unsigned long lastWifiTry = 0;
unsigned long lastServerOk = 0;
bool wasConnected = false;
bool firstLoop = true;

// ---------- clock ----------
void onNtp(struct timeval *) { ntpArrived = true; }

// Local time from the DS3231, or from NTP if the module is missing. False = time unknown.
bool localNow(DateTime &out) {
  if (rtcFound && !rtc.lostPower()) {
    DateTime t = rtc.now();
    if (t.isValid() && t.year() >= 2025 && t.year() < 2090) { out = t; return true; }
  }
  time_t utc = time(nullptr);
  if (utc < 1735689600) return false;             // before 2025: NTP has not answered yet
  out = DateTime((uint32_t)(utc + IST_OFFSET));
  return true;
}

String timeText() {
  DateTime t;
  if (!localNow(t)) return "time unknown";
  char s[20];
  snprintf(s, sizeof(s), "%04d-%02d-%02d %02d:%02d:%02d", t.year(), t.month(), t.day(), t.hour(), t.minute(), t.second());
  return s;
}

// ---------- lamp ----------
void driveLamp() {
#if LAMP_IS_STRIP
  fill_solid(pixels, LAMP_PIXELS, lampOn ? CRGB(255, 180, 100) : CRGB::Black);   // warm white
  FastLED.show();
#else
  digitalWrite(LAMP_PIN, (LAMP_ACTIVE_LOW ? !lampOn : lampOn) ? HIGH : LOW);
#endif
}

void setLamp(bool on) {
  lampOn = on;
  lampChangedAt = millis();
  driveLamp();
}

int toMinutes(const String &hhmm) {
  return hhmm.substring(0, 2).toInt() * 60 + hhmm.substring(3, 5).toInt();
}

// The same rule as the server's lighting.py, including schedules that cross midnight.
bool lampWanted() {
  if (mode == "force_on") return true;
  if (mode == "force_off") return false;
  DateTime t;
  if (!localNow(t)) return lampOn;                // time unknown: leave the lamp as it is
  int now = t.hour() * 60 + t.minute();
  int on = toMinutes(onTime), off = toMinutes(offTime);
  if (on == off) return false;
  if (on < off) return now >= on && now < off;
  return now >= on || now < off;
}

void updateLamp() {
  // The server ends an override after 3 hours. Do the same here if the server is unreachable.
  if (mode != "auto" && millis() - lastServerOk > OVERRIDE_MAX_MS) {
    mode = "auto";
    Serial.println("Override expired while offline, back to auto");
  }
  bool want = lampWanted();
  if (want != lampOn) {
    setLamp(want);
    Serial.printf("[%s] Lamp -> %s (mode %s, schedule %s-%s)\n", timeText().c_str(),
                  want ? "ON" : "OFF", mode.c_str(), onTime.c_str(), offTime.c_str());
  }
}

// Always returns a bigger number for brighter light, whichever way the module works.
int readLdr() {
  long sum = 0;
  for (int i = 0; i < 16; i++) { sum += analogRead(LDR_PIN); delay(2); }
  int raw = sum / 16;
  return LDR_INVERTED ? 4095 - raw : raw;
}

// ---------- network ----------
// Never waits for WiFi, so the lamp keeps working while the hotspot is off.
void keepWiFi() {
  bool up = WiFi.status() == WL_CONNECTED;
  if (up && !wasConnected) {
    Serial.print("WiFi connected, IP: ");
    Serial.println(WiFi.localIP());
  }
  if (!up && wasConnected) Serial.println("WiFi lost, running on its own");
  wasConnected = up;
  if (!up && (lastWifiTry == 0 || millis() - lastWifiTry > WIFI_RETRY_MS)) {
    lastWifiTry = millis();
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  }
}

int postJson(const String &path, const char *body, String *reply = nullptr) {
  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(3000);
  http.begin(String(SERVER_BASE) + path);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  int code = http.POST((uint8_t *)body, strlen(body));
  if (code == 200 && reply) *reply = http.getString();
  http.end();
  return code;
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

void applySettings(const String &reply) {
  String m = jsonString(reply, "mode"), a = jsonString(reply, "on_time"), b = jsonString(reply, "off_time");
  if (m.length()) mode = m;
  if (a.length() == 5 && b.length() == 5 && (a != onTime || b != offTime)) {
    onTime = a;
    offTime = b;
    prefs.putString("on", onTime);               // remembered through a restart
    prefs.putString("off", offTime);
    Serial.printf("New schedule saved: %s-%s\n", onTime.c_str(), offTime.c_str());
  }
}

void measureAndSend() {
  driveLamp();                                   // a strip that lost power needs its colours again
  bool online = WiFi.status() == WL_CONNECTED;
  float humidity = dht.readHumidity();
  float temp = dht.readTemperature();
  bool dhtOk = !isnan(humidity) && !isnan(temp);
  int ldr = readLdr();
  bool settled = millis() - lampChangedAt > 1000;
  bool dark = LDR_ENABLED && settled && ldr < LDR_DARK_BELOW;

  Serial.printf("[%s] ", timeText().c_str());
  if (dhtOk) Serial.printf("%.1f C, %.1f %%", temp, humidity);
  else Serial.print("DHT22 FAILED (check wiring)");
  Serial.printf(" | LDR %d %s | lamp %s%s", ldr, dark ? "dark" : "bright", lampOn ? "ON" : "OFF",
                lampOn && dark ? " <- LAMP FAULT" : "");
  if (!online) { Serial.println(" | no WiFi"); return; }

  char body[128];
  int readingCode = 0;
  if (dhtOk) {
    snprintf(body, sizeof(body), "{\"enclosure_id\":\"%s\",\"temp\":%.1f,\"humidity\":%.1f}", ENCLOSURE_ID, temp, humidity);
    readingCode = postJson("/api/device/reading", body);
  }
  snprintf(body, sizeof(body), "{\"state\":\"%s\",\"ldr_dark\":%s}", lampOn ? "on" : "off", dark ? "true" : "false");
  String reply;
  int lightCode = postJson(String("/api/device/light/") + ENCLOSURE_ID, body, &reply);
  if (lightCode == 200) {
    lastServerOk = millis();
    applySettings(reply);
  }
  Serial.printf(" | reading HTTP %d, light HTTP %d\n", readingCode, lightCode);
}

// ---------- start ----------
void selfTest() {
  Serial.printf("\n=== Enclosure node v2: %s ===\n", ENCLOSURE_ID);
  if (!rtcFound) Serial.println("RTC   : NOT FOUND (check SDA 21, SCL 22, 3V3)");
  else if (rtc.lostPower()) Serial.println("RTC   : found, time not set (will be set from the internet)");
  else Serial.printf("RTC   : OK, %s\n", timeText().c_str());

  float t = dht.readTemperature(), h = dht.readHumidity();
  if (isnan(t) || isnan(h)) Serial.println("DHT22 : FAILED (check DATA on GPIO 4)");
  else Serial.printf("DHT22 : OK, %.1f C, %.1f %%\n", t, h);

  setLamp(false);
  delay(400);
  int off = readLdr();
  setLamp(true);
  delay(400);
  int on = readLdr();
  setLamp(false);
  Serial.printf("LDR   : lamp off = %d, lamp on = %d\n", off, on);
  if (on - off > 200) Serial.printf("        OK. Suggested LDR_DARK_BELOW: %d\n", (on + off) / 2);
  else if (off - on > 200) Serial.printf("        Reads backwards: change LDR_INVERTED to %d in config.h\n", LDR_INVERTED ? 0 : 1);
  else Serial.println("        Too little change: point the LED at the LDR and shade both from room light");
  Serial.println("==============================");
}

void setup() {
  Serial.begin(115200);
#if LAMP_IS_STRIP
  FastLED.addLeds<WS2812B, LAMP_PIN, GRB>(pixels, LAMP_PIXELS);
  FastLED.setMaxPowerInVoltsAndMilliamps(5, LAMP_MAX_MA);     // dims itself to stay below this
#else
  pinMode(LAMP_PIN, OUTPUT);
#endif
  setLamp(false);
  analogReadResolution(12);
  dht.begin();
  Wire.begin(RTC_SDA_PIN, RTC_SCL_PIN);
  rtcFound = rtc.begin();
  prefs.begin("node", false);
  onTime = prefs.getString("on", onTime);
  offTime = prefs.getString("off", offTime);
  delay(2000);                                   // the DHT22 needs 2 seconds after power-up
  selfTest();

  WiFi.mode(WIFI_STA);
  sntp_set_time_sync_notification_cb(onNtp);
  configTime(0, 0, "pool.ntp.org", "time.google.com");   // system clock in UTC, IST added above
}

void loop() {
  keepWiFi();
  if (ntpArrived) {
    ntpArrived = false;
    if (rtcFound) {
      rtc.adjust(DateTime((uint32_t)(time(nullptr) + IST_OFFSET)));
      Serial.printf("RTC set from the internet: %s\n", timeText().c_str());
    }
  }
  updateLamp();
  if (firstLoop || millis() - lastSend >= SEND_INTERVAL_MS) {
    firstLoop = false;
    lastSend = millis();
    measureAndSend();
  }
  delay(100);
}

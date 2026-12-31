// Enclosure node v4: v3 plus the SOS button and buzzer, on one board (Penguin Pool, Lion Den).
//   - measures temperature and humidity, stamps them with the DS3231 time, sends them to the gateway
//   - switches the lamp by schedule, also with no gateway (the last schedule is kept in flash memory)
//   - SOS: hold the button for 2 seconds. While holding: steady tone. Sent: a short beep every second.
//     Staff acknowledged: two long beeps, then quiet.
//   - optional LDR: checks that the lamp really lit (LDR_ENABLED in config.h)
// Board: ESP32 Dev Module.
// Libraries: "DHT sensor library", "Adafruit Unified Sensor", "RTClib" (all by Adafruit), "FastLED".
//
// Wiring:
//   DHT22       VCC->3V3  GND->GND  DATA->GPIO 4  (bare 4-pin sensor: also 10k from DATA to 3V3)
//   ZS-042      VCC->3V3  GND->GND  SDA->GPIO 21  SCL->GPIO 22
//   LED strip   5V->3V3   GND->GND  DI->GPIO 26   (the DI end, never DO; on VIN this strip ignores the 3.3V data)
//   SOS button  GPIO 27 and GND
//   Buzzer      + -> GPIO 33   - -> GND           (active buzzer)
//   LDR module  VCC->3V3  GND->GND  AO->GPIO 34   (DO is not used)

#include <WiFi.h>
#include <Preferences.h>
#include <Wire.h>
#include <time.h>
#include <DHT.h>
#include <RTClib.h>
#include <FastLED.h>
#include "config.h"
#include "zoo_link.h"

#if LAMP_IS_STRIP
CRGB pixels[LAMP_PIXELS];
#endif

const unsigned long OVERRIDE_MAX_MS = 3UL * 60 * 60 * 1000;   // same 3 hours as the server
const long IST_OFFSET = 19800;                                // UTC+5:30

DHT dht(DHT_PIN, DHT22);
RTC_DS3231 rtc;
Preferences prefs;

bool rtcFound = false;
String mode = "auto";            // auto / force_on / force_off
String onTime = "07:00";
String offTime = "19:00";
bool lampOn = false;
unsigned long lampChangedAt = 0;
unsigned long lastSend = 0;
unsigned long lastServerOk = 0;
uint8_t channel = 1;             // the gateway's radio channel, found by trying them all
uint32_t seq = 0;
bool linked = false;
QueueHandle_t replies;
bool firstLoop = true;

uint8_t sosState = SOS_NONE;
bool pressing = false, sentThisPress = false, sosWaiting = false;
unsigned long pressedAt = 0, lastPoll = 0, goodNewsAt = 0;

// ---------- clock ----------
// Local time from the DS3231, or from the gateway if the module is missing. False = time unknown.
bool localNow(DateTime &out) {
  if (rtcFound && !rtc.lostPower()) {
    DateTime t = rtc.now();
    if (t.isValid() && t.year() >= 2025 && t.year() < 2090) { out = t; return true; }
  }
  time_t utc = time(nullptr);
  if (utc < 1735689600) return false;             // before 2025: the gateway has not told us yet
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
  if (on != lampOn) lampChangedAt = millis();
  lampOn = on;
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

// ---------- SOS button and buzzer ----------
// Runs all the time, also while waiting for the radio, so a press is never missed.
void buttonAndSound() {
  static unsigned long upSince = 0;
  bool down = digitalRead(BUTTON_PIN) == LOW;
  if (down) {
    upSince = 0;
    if (!pressing) { pressing = true; sentThisPress = false; pressedAt = millis(); Serial.println("Button pressed, keep holding"); }
    if (!sentThisPress && millis() - pressedAt >= HOLD_MS) { sentThisPress = true; sosWaiting = true; Serial.println("SOS!"); }
  } else if (pressing) {
    if (!upSince) upSince = millis();
    if (millis() - upSince > 40) pressing = false;         // ignore contact bounce
  }
  bool buzz = false;
  if (pressing && !sentThisPress) buzz = true;
  else if (sosWaiting || sosState == SOS_OPEN) buzz = millis() % 1000 < 150;
  else if (goodNewsAt && millis() - goodNewsAt < 1600) buzz = (millis() - goodNewsAt) % 800 < 500;
  digitalWrite(BUZZER_PIN, buzz ? HIGH : LOW);
}

// ---------- radio link to the gateway ----------
void onRadio(const esp_now_recv_info_t *, const uint8_t *data, int len) {
  if (len == sizeof(GatewayMsg)) xQueueSend(replies, data, 0);
}

bool sendOnce(NodeMsg &m, GatewayMsg &reply, int waitMs) {
  xQueueReset(replies);
  if (!linkSend(m)) return false;
  unsigned long start = millis();
  while (millis() - start < (unsigned long)waitMs) {
    buttonAndSound();
    if (xQueueReceive(replies, &reply, pdMS_TO_TICKS(5)) == pdTRUE && linkValid(reply, MSG_REPLY) &&
        !strcmp(reply.id, m.id) && reply.seq == m.seq) return true;
  }
  return false;
}

// Try the known channel first, then search all of them (the hotspot may have moved).
bool sendToGateway(NodeMsg &m, GatewayMsg &reply) {
  for (int i = 0; i < 4; i++) if (sendOnce(m, reply, 80)) return true;
  uint8_t old = channel;
  for (uint8_t c = 1; c <= 13; c++) {
    if (esp_wifi_set_channel(c, WIFI_SECOND_CHAN_NONE) != ESP_OK) continue;
    for (int i = 0; i < 2; i++)
      if (sendOnce(m, reply, 60)) {
        channel = c;
        Serial.printf("Found the gateway on channel %d\n", c);
        return true;
      }
  }
  esp_wifi_set_channel(old, WIFI_SECOND_CHAN_NONE);
  return false;
}

String hhmm(int minutes) {
  char s[6];
  snprintf(s, sizeof(s), "%02d:%02d", (minutes / 60) % 24, minutes % 60);
  return s;
}

void applyReply(const GatewayMsg &r) {
  if (r.utc) {                                   // correct our clock if it is more than 2 seconds off
    struct timeval tv = {(time_t)r.utc, 0};
    settimeofday(&tv, nullptr);
    if (rtcFound && (rtc.lostPower() || labs((long)rtc.now().unixtime() - (long)(r.utc + IST_OFFSET)) > 2)) {
      rtc.adjust(DateTime(r.utc + IST_OFFSET));
      Serial.printf("RTC set from the gateway: %s\n", timeText().c_str());
    }
  }
  if (!r.serverOnline) return;                   // old settings: keep running on our own
  lastServerOk = millis();
  mode = r.mode == MODE_FORCE_ON ? "force_on" : r.mode == MODE_FORCE_OFF ? "force_off" : "auto";
  String a = hhmm(r.onMin), b = hhmm(r.offMin);
  if (a != onTime || b != offTime) {
    onTime = a;
    offTime = b;
    prefs.putString("on", onTime);               // remembered through a restart
    prefs.putString("off", offTime);
    Serial.printf("New schedule saved: %s-%s\n", onTime.c_str(), offTime.c_str());
  }
}

void measureAndSend() {
  driveLamp();                                   // a strip that lost power needs its colours again
  float humidity = dht.readHumidity();
  float temp = dht.readTemperature();
  bool dhtOk = !isnan(humidity) && !isnan(temp);
  int ldr = LDR_ENABLED ? readLdr() : 0;
  bool settled = millis() - lampChangedAt > 1000;
  bool dark = LDR_ENABLED && settled && ldr < LDR_DARK_BELOW;

  Serial.printf("[%s] ", timeText().c_str());
  if (dhtOk) Serial.printf("%.1f C, %.1f %%", temp, humidity);
  else Serial.print("DHT22 FAILED (check wiring)");
  if (LDR_ENABLED) Serial.printf(" | LDR %d %s", ldr, dark ? "dark" : "bright");
  Serial.printf(" | lamp %s%s\n", lampOn ? "ON" : "OFF", lampOn && dark ? " <- LAMP FAULT" : "");

  NodeMsg m = {};
  m.magic = LINK_MAGIC;
  m.type = MSG_READING;
  strlcpy(m.id, ENCLOSURE_ID, sizeof(m.id));
  m.seq = ++seq;
  DateTime t;
  m.utc = localNow(t) ? t.unixtime() - IST_OFFSET : 0;
  m.temp10 = dhtOk ? lroundf(temp * 10) : NO_VALUE;
  m.hum10 = dhtOk ? lroundf(humidity * 10) : NO_VALUE;
  m.lampOn = lampOn;
  m.dark = dark;
  GatewayMsg reply;
  linked = sendToGateway(m, reply);
  if (!linked) { Serial.println("   NO GATEWAY, running on its own"); return; }
  Serial.printf("   gateway OK, server %s\n", reply.serverOnline ? "OK" : "offline");
  applyReply(reply);
}

// Sends a waiting SOS, or asks the gateway whether staff have answered.
void sosLink() {
  bool sos = sosWaiting;
  // With no gateway every try searches all channels, so check in less often then.
  if (!sos && lastPoll && millis() - lastPoll < (linked ? POLL_MS : 10000UL)) return;
  lastPoll = millis();
  NodeMsg m = {};
  m.magic = LINK_MAGIC;
  m.type = sos ? MSG_SOS : MSG_SOS_POLL;
  strlcpy(m.id, POST_ID, sizeof(m.id));
  m.seq = ++seq;
  m.temp10 = m.hum10 = NO_VALUE;
  GatewayMsg r;
  linked = sendToGateway(m, r);
  if (sos) Serial.printf("SOS -> %s\n", !linked ? "NO GATEWAY, trying again" : r.serverOnline ? "gateway OK, server OK" : "gateway OK, server offline");
  if (!linked) return;
  if (sos) sosWaiting = false;                   // the gateway has it, and sounds its siren
  if (r.mode != sosState) {
    if (r.mode == SOS_ACKNOWLEDGED) goodNewsAt = millis();
    sosState = r.mode;
    Serial.println(sosState == SOS_OPEN ? "SOS is open, waiting for staff" : sosState == SOS_ACKNOWLEDGED ? "Staff acknowledged, help is on the way" : "SOS closed");
  }
}

// ---------- start ----------
void selfTest() {
  Serial.printf("\n=== Enclosure node v4: %s, SOS post %s ===\n", ENCLOSURE_ID, POST_ID);
  if (!rtcFound) Serial.println("RTC   : NOT FOUND (check SDA 21, SCL 22, 3V3)");
  else if (rtc.lostPower()) Serial.println("RTC   : found, time not set (the gateway will set it)");
  else Serial.printf("RTC   : OK, %s\n", timeText().c_str());

  float t = dht.readTemperature(), h = dht.readHumidity();
  if (isnan(t) || isnan(h)) Serial.println("DHT22 : FAILED (check DATA on GPIO 4)");
  else Serial.printf("DHT22 : OK, %.1f C, %.1f %%\n", t, h);

  int off = LDR_ENABLED ? readLdr() : 0;
  setLamp(true);
  delay(700);
  int on = LDR_ENABLED ? readLdr() : 0;
  setLamp(false);
  Serial.println("LAMP  : it should have flashed once");
  if (!LDR_ENABLED) Serial.println("LDR   : not used (LDR_ENABLED is 0)");
  else {
    Serial.printf("LDR   : lamp off = %d, lamp on = %d\n", off, on);
    if (on - off > 200) Serial.printf("        OK. Suggested LDR_DARK_BELOW: %d\n", (on + off) / 2);
    else if (off - on > 200) Serial.printf("        Reads backwards: change LDR_INVERTED to %d in config.h\n", LDR_INVERTED ? 0 : 1);
    else Serial.println("        Too little change: point the LED at the LDR and shade both from room light");
  }
  digitalWrite(BUZZER_PIN, HIGH); delay(100); digitalWrite(BUZZER_PIN, LOW);
  Serial.println("BUZZER: it should have beeped once");
  Serial.println(digitalRead(BUTTON_PIN) == LOW ? "BUTTON: reads as pressed already, check its wiring" : "BUTTON: not pressed (correct)");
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
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  dht.begin();
  Wire.begin(RTC_SDA_PIN, RTC_SCL_PIN);
  rtcFound = rtc.begin();
  prefs.begin("node", false);
  onTime = prefs.getString("on", onTime);
  offTime = prefs.getString("off", offTime);
  delay(2000);                                   // the DHT22 needs 2 seconds after power-up
  selfTest();

  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);                           // radio on, but not joined to any WiFi
  WiFi.setSleep(false);
  replies = xQueueCreate(4, sizeof(GatewayMsg));
  seq = esp_random();
  if (!replies || !linkStart(onRadio)) { Serial.println("Radio failed, restarting"); delay(3000); ESP.restart(); }
}

void loop() {
  static unsigned long lampCheck = 0;
  buttonAndSound();
  if (millis() - lampCheck >= 100) { lampCheck = millis(); updateLamp(); }
  sosLink();                                     // before the reading: an SOS goes first
  if (firstLoop || millis() - lastSend >= SEND_INTERVAL_MS) {
    firstLoop = false;
    lastSend = millis();
    measureAndSend();
  }
  delay(5);
}

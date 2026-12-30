// SOS post: hold the button for 2 seconds and staff are alerted.
//   Idle: both LEDs off.   RED + beeping: alert sent, waiting for staff.
//   GREEN: a staff member acknowledged, help is on the way.
// The post also checks in with the server every 2 seconds; a silent post is flagged on the staff page.
// Board: ESP32 Dev Module. No extra libraries.
//
// Wiring: button between GPIO 27 and GND (the board's internal pull-up is used)
//         red LED + 220 ohm on GPIO 25, green LED + 220 ohm on GPIO 26, active buzzer on GPIO 33.

#include <WiFi.h>
#include <HTTPClient.h>
#include "config.h"

String state = "none";          // none / open / acknowledged
unsigned long pressedAt = 0;
bool pressing = false;
bool sentThisPress = false;
unsigned long lastPoll = 0;

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("Connecting to WiFi");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) { delay(500); Serial.print("."); }
  if (WiFi.status() == WL_CONNECTED) { Serial.print("\nConnected, IP: "); Serial.println(WiFi.localIP()); }
  else Serial.println("\nWiFi not connected, will retry");
}

int postJson(const String &path, String *reply) {
  HTTPClient http;
  http.begin(String(SERVER_BASE) + path);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  String body = String("{\"post_id\":\"") + POST_ID + "\"}";
  int code = http.POST((uint8_t *)body.c_str(), body.length());
  if (code > 0 && reply) *reply = http.getString();
  http.end();
  return code;
}

void sendSos() {
  int code = postJson("/api/device/sos", nullptr);
  Serial.printf("SOS sent -> HTTP %d\n", code);
  if (code == 200) state = "open";
}

void pollServer() {
  String reply;
  int code = postJson(String("/api/device/sos/") + POST_ID + "/poll", &reply);
  if (code != 200) { Serial.printf("poll -> HTTP %d\n", code); return; }
  String s = "none";
  if (reply.indexOf("\"open\"") >= 0) s = "open";
  else if (reply.indexOf("\"acknowledged\"") >= 0) s = "acknowledged";
  if (s != state) { state = s; Serial.println("state -> " + state); }
}

void showLeds() {
  bool red = false, green = false, buzz = false;
  if (state == "open") { red = true; buzz = (millis() % 1000) < 150; }       // short beep every second
  if (state == "acknowledged") green = true;
  if (pressing && !sentThisPress) buzz = true;                               // sounds while you hold the button
  digitalWrite(LED_RED_PIN, red);
  digitalWrite(LED_GREEN_PIN, green);
  digitalWrite(BUZZER_PIN, buzz);
}

void setup() {
  Serial.begin(115200);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(LED_RED_PIN, OUTPUT);
  pinMode(LED_GREEN_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  connectWiFi();
}

void loop() {
  connectWiFi();
  bool down = digitalRead(BUTTON_PIN) == LOW;
  if (down && !pressing) { pressing = true; sentThisPress = false; pressedAt = millis(); Serial.println("button pressed (hold 2 seconds to send an SOS)"); }
  if (!down && pressing) { Serial.println("button released"); }
  if (!down) { pressing = false; sentThisPress = false; }
  if (pressing && !sentThisPress && millis() - pressedAt >= HOLD_MS) {
    sentThisPress = true;
    if (WiFi.status() == WL_CONNECTED) sendSos(); else Serial.println("No WiFi, SOS not sent");
  }
  if (millis() - lastPoll >= POLL_MS && WiFi.status() == WL_CONNECTED) {
    lastPoll = millis();
    pollServer();
  }
  showLeds();
  delay(20);
}

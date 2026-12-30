// SOS post v2: hold the button for 2 seconds and the gateway's siren sounds, with or without WiFi.
// It talks to the gateway by radio (ESP-NOW). The gateway tells the server, which alerts staff.
//   While holding: steady tone.   SOS sent: a short beep every second.
//   Staff acknowledged: two long beeps, then quiet (help is on the way).
// Board: ESP32 Dev Module. No extra libraries.
// Wiring: button between GPIO 27 and GND.  Active buzzer: + -> GPIO 33, - -> GND.

#include <WiFi.h>
#include "config.h"
#include "zoo_link.h"

uint8_t state = SOS_NONE;
uint8_t channel = 1;
uint32_t seq = 0;
bool pressing = false, sentThisPress = false, sosWaiting = false, linked = false;
unsigned long pressedAt = 0, lastPoll = 0, goodNewsAt = 0;
QueueHandle_t replies;

void onRadio(const esp_now_recv_info_t *, const uint8_t *data, int len) {
  if (len == sizeof(GatewayMsg)) xQueueSend(replies, data, 0);
}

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
  else if (sosWaiting || state == SOS_OPEN) buzz = millis() % 1000 < 150;
  else if (goodNewsAt && millis() - goodNewsAt < 1600) buzz = (millis() - goodNewsAt) % 800 < 500;
  digitalWrite(BUZZER_PIN, buzz);
  digitalWrite(LED_RED_PIN, sosWaiting || state == SOS_OPEN);
  digitalWrite(LED_GREEN_PIN, state == SOS_ACKNOWLEDGED);
}

bool sendOnce(NodeMsg &m, GatewayMsg &reply, int waitMs) {
  xQueueReset(replies);
  if (!linkSend(m)) return false;
  unsigned long start = millis();
  while (millis() - start < (unsigned long)waitMs) {
    buttonAndSound();
    if (xQueueReceive(replies, &reply, pdMS_TO_TICKS(5)) == pdTRUE && linkValid(reply, MSG_REPLY) &&
        !strcmp(reply.id, POST_ID) && reply.seq == m.seq) return true;
  }
  return false;
}

bool sendToGateway(uint8_t type, GatewayMsg &reply) {
  NodeMsg m = {};
  m.magic = LINK_MAGIC;
  m.type = type;
  strlcpy(m.id, POST_ID, sizeof(m.id));
  m.seq = ++seq;
  m.temp10 = m.hum10 = NO_VALUE;
  for (int i = 0; i < 4; i++) if (sendOnce(m, reply, 80)) return true;
  uint8_t old = channel;
  for (uint8_t c = 1; c <= 13; c++) {            // the hotspot may have moved: search all channels
    if (esp_wifi_set_channel(c, WIFI_SECOND_CHAN_NONE) != ESP_OK) continue;
    for (int i = 0; i < 2; i++) if (sendOnce(m, reply, 60)) { channel = c; return true; }
  }
  esp_wifi_set_channel(old, WIFI_SECOND_CHAN_NONE);
  return false;
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.printf("\n=== SOS post v2: %s ===\n", POST_ID);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(LED_RED_PIN, OUTPUT);
  pinMode(LED_GREEN_PIN, OUTPUT);
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);                           // radio on, but not joined to any WiFi
  WiFi.setSleep(false);
  replies = xQueueCreate(4, sizeof(GatewayMsg));
  seq = esp_random();
  if (!replies || !linkStart(onRadio)) { Serial.println("Radio failed, restarting"); delay(3000); ESP.restart(); }
  digitalWrite(BUZZER_PIN, HIGH); delay(100); digitalWrite(BUZZER_PIN, LOW);     // one short beep: ready
  if (digitalRead(BUTTON_PIN) == LOW) Serial.println("The button reads as pressed already: check its wiring");
}

void loop() {
  buttonAndSound();
  if (sosWaiting || lastPoll == 0 || millis() - lastPoll >= POLL_MS) {
    lastPoll = millis();
    bool sos = sosWaiting;
    GatewayMsg r;
    bool ok = sendToGateway(sos ? MSG_SOS : MSG_SOS_POLL, r);
    if (ok != linked || sos) Serial.printf("%s%s\n", sos ? "SOS -> " : "", ok ? (r.serverOnline ? "gateway OK, server OK" : "gateway OK, server offline") : "NO GATEWAY, trying again");
    linked = ok;
    if (ok) {
      if (sos) sosWaiting = false;               // the siren is on
      if (r.mode != state) {
        if (r.mode == SOS_ACKNOWLEDGED) goodNewsAt = millis();
        state = r.mode;
        Serial.println(state == SOS_OPEN ? "SOS is open, waiting for staff" : state == SOS_ACKNOWLEDGED ? "Staff acknowledged, help is on the way" : "SOS closed");
      }
    }
  }
  delay(5);
}

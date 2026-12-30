// Gateway: receives the nodes' radio messages (ESP-NOW) and passes them to the server over WiFi.
//   - WiFi or server down: readings are queued here with their measured time, then sent later
//   - answers every node with the time, lamp mode and schedule
//   - SOS from a post: sounds the alarm here at once, even with no WiFi and no server
// Wiring: active buzzer + -> GPIO 33, - -> GND.  Silence button (optional): GPIO 27 -> button -> GND
// Board: ESP32 Dev Module. No extra libraries needed. Blue LED (GPIO 2) = server reachable.
// The queue is in memory: it survives a WiFi or server outage, but not a power cut to this board.

#include <WiFi.h>
#include <HTTPClient.h>
#include <time.h>
#include "config.h"
#include "zoo_link.h"

const int MAX_QUEUE = 2000;                      // about 2.5 hours for two nodes
const int BATCH = 20;
const int MAX_NODES = 6;

struct Reading { uint8_t node; uint32_t utc; int16_t temp10, hum10; };
struct Node {
  char id[16];
  uint32_t lastSeq;
  unsigned long seenAt, settingsAt;
  bool lampOn, dark, reportDue, haveSettings, silent;
  uint8_t mode;
  uint16_t onMin, offMin;
};

struct Post {
  char id[16];
  uint32_t lastSeq;
  unsigned long seenAt;
  bool toSend, pollDue, siren, silent;             // toSend = the server does not know about this SOS yet
  uint8_t state;
};

Reading *queue;
int head = 0, count = 0;
unsigned long lost = 0;
Node nodes[MAX_NODES];
int nodeCount = 0;
const int MAX_POSTS = 4;
Post posts[MAX_POSTS];
int postCount = 0;
SemaphoreHandle_t lock;                          // guards everything above
QueueHandle_t inbox;
volatile bool serverOk = false;

struct Guard { Guard() { xSemaphoreTake(lock, portMAX_DELAY); } ~Guard() { xSemaphoreGive(lock); } };

uint32_t utcNow() { time_t t = time(nullptr); return t > 1735689600 ? (uint32_t)t : 0; }

void onRadio(const esp_now_recv_info_t *, const uint8_t *data, int len) {
  if (len == sizeof(NodeMsg)) xQueueSend(inbox, data, 0);
}

// ---------- radio side (loop) ----------
int findNode(const char *id) {                   // call with the lock held
  for (int i = 0; i < nodeCount; i++) if (!strcmp(nodes[i].id, id)) return i;
  if (nodeCount == MAX_NODES) return -1;
  Node &n = nodes[nodeCount];
  n = Node();
  strlcpy(n.id, id, sizeof(n.id));
  return nodeCount++;
}

void handleMessage(const NodeMsg &m) {
  GatewayMsg r = {};
  bool isNew;
  int waiting;
  {
    Guard g;
    int i = findNode(m.id);
    if (i < 0) return;
    Node &n = nodes[i];
    isNew = n.seenAt == 0 || n.lastSeq != m.seq;  // a repeat means our answer got lost
    n.seenAt = millis();
    n.lastSeq = m.seq;
    n.silent = false;
    if (isNew) {
      n.lampOn = m.lampOn; n.dark = m.dark; n.reportDue = true;
      uint32_t when = m.utc ? m.utc : utcNow();
      if (when && m.temp10 != NO_VALUE && m.hum10 != NO_VALUE) {
        if (count == MAX_QUEUE) { head = (head + 1) % MAX_QUEUE; count--; lost++; }   // full: drop the oldest
        queue[(head + count++) % MAX_QUEUE] = {(uint8_t)i, when, m.temp10, m.hum10};
      }
    }
    waiting = count;
    r.serverOnline = serverOk && n.haveSettings && millis() - n.settingsAt < 30000;
    r.mode = n.mode; r.onMin = n.onMin; r.offMin = n.offMin;
  }
  r.magic = LINK_MAGIC; r.type = MSG_REPLY; r.seq = m.seq; r.utc = utcNow();
  strlcpy(r.id, m.id, sizeof(r.id));
  linkSend(r);
  if (isNew) Serial.printf("[%s] %.1f C, %.1f %%, lamp %s | queue %d | server %s\n", m.id, m.temp10 / 10.0, m.hum10 / 10.0,
                           m.lampOn ? "ON" : "OFF", waiting, serverOk ? "OK" : "OFFLINE, storing");
}

// An SOS post pressed its button or checked in. The siren starts here, before any WiFi is involved.
void handlePost(const NodeMsg &m) {
  GatewayMsg r = {};
  bool pressed = false;
  {
    Guard g;
    int i = 0;
    while (i < postCount && strcmp(posts[i].id, m.id)) i++;
    if (i == postCount) {
      if (postCount == MAX_POSTS) return;
      posts[postCount] = Post();
      strlcpy(posts[postCount++].id, m.id, sizeof(posts[0].id));
    }
    Post &p = posts[i];
    bool isNew = p.seenAt == 0 || p.lastSeq != m.seq;
    p.seenAt = millis();
    p.lastSeq = m.seq;
    p.silent = false;
    p.pollDue = true;
    if (isNew && m.type == MSG_SOS) {
      pressed = true;
      p.siren = true;
      if (p.state == SOS_NONE) { p.state = SOS_OPEN; p.toSend = true; }
    }
    r.mode = p.state;
  }
  r.magic = LINK_MAGIC; r.type = MSG_REPLY; r.seq = m.seq; r.utc = utcNow(); r.serverOnline = serverOk;
  strlcpy(r.id, m.id, sizeof(r.id));
  linkSend(r);
  if (pressed) Serial.printf("*** SOS from %s *** siren on, server %s\n", m.id, serverOk ? "OK" : "OFFLINE, will be told later");
}

// Siren pattern, and the button that silences it. The SOS itself stays open until staff close it.
void runSiren() {
  static unsigned long downSince = 0;
  bool on = false;
  {
    Guard g;
    for (int i = 0; i < postCount; i++) on |= posts[i].siren;
    if (digitalRead(SILENCE_PIN) == LOW) {
      if (!downSince) downSince = millis();
      if (on && millis() - downSince > 60) {
        for (int i = 0; i < postCount; i++) posts[i].siren = false;
        on = false;
        Serial.println("Siren silenced with the button");
      }
    } else downSince = 0;
  }
  digitalWrite(BUZZER_PIN, on && millis() % 400 < 250 ? HIGH : LOW);
}

// ---------- network side (its own task, so slow WiFi never blocks the radio) ----------
int postJson(const String &path, const String &body, String *reply = nullptr) {
  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(5000);
  http.begin(String(SERVER_BASE) + path);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  int code = http.POST(body);
  if (code == 200 && reply) *reply = http.getString();
  http.end();
  return code;
}

String jsonString(const String &json, const char *key) {
  String k = String("\"") + key + "\":\"";
  int i = json.indexOf(k);
  if (i < 0) return "";
  i += k.length();
  int j = json.indexOf('"', i);
  return j < 0 ? "" : json.substring(i, j);
}

int toMinutes(const String &t) { return t.substring(0, 2).toInt() * 60 + t.substring(3, 5).toInt(); }

// Look for the hotspot on the current channel, and on all channels only every 6th time.
// A full search leaves the nodes' channel for a moment, so it must stay rare.
void keepWiFi() {
  static int tries = 0;
  static bool was = false;
  static unsigned long last = 0;
  bool up = WiFi.status() == WL_CONNECTED;
  if (up != was) {
    was = up;
    if (up) Serial.printf("WiFi connected, IP %s, channel %d\n", WiFi.localIP().toString().c_str(), WiFi.channel());
    else { Serial.println("WiFi lost, still listening to the nodes"); serverOk = false; }
  }
  if (up || (last && millis() - last < 5000)) return;
  uint8_t channel; wifi_second_chan_t second;
  esp_wifi_get_channel(&channel, &second);
  bool full = tries++ % 6 == 0;
  WiFi.disconnect();
  int found = WiFi.scanNetworks(false, false, false, 150, full ? 0 : channel);
  int target = 0;
  for (int i = 0; i < found; i++) if (WiFi.SSID(i) == WIFI_SSID) target = WiFi.channel(i);
  WiFi.scanDelete();
  if (target) {
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD, target);
    for (int i = 0; i < 50 && WiFi.status() != WL_CONNECTED; i++) delay(200);
    if (WiFi.status() != WL_CONNECTED) Serial.println("Hotspot found but it did not let us in (password?)");
  } else {
    esp_wifi_set_channel(channel, WIFI_SECOND_CHAN_NONE);     // back to where the nodes are
    if (full) Serial.println("Hotspot not found (it must be 2.4 GHz)");
  }
  last = millis();
}

void sendReadings() {
  String body = "{\"readings\":[";
  int n, first;
  {
    Guard g;
    n = min(count, BATCH);
    first = head;
    for (int k = 0; k < n; k++) {
      Reading &q = queue[(head + k) % MAX_QUEUE];
      char s[120];
      snprintf(s, sizeof(s), "%s{\"enclosure_id\":\"%s\",\"temp\":%.1f,\"humidity\":%.1f,\"utc\":%lu}", k ? "," : "",
               nodes[q.node].id, q.temp10 / 10.0, q.hum10 / 10.0, (unsigned long)q.utc);
      body += s;
    }
  }
  if (n == 0) return;
  int code = postJson("/api/device/readings", body + "]}");
  serverOk = code == 200;
  if (code == 200 || code == 400) {               // 400 would fail forever, so do not keep it
    Guard g;
    int already = (head - first + MAX_QUEUE) % MAX_QUEUE;     // dropped meanwhile because the queue was full
    int drop = max(0, n - already);
    head = (head + drop) % MAX_QUEUE;
    count -= drop;
    if (count > 0) Serial.printf("Catching up: sent %d, %d left\n", n, count);
  }
  if (code != 200) { Serial.printf("Server: readings HTTP %d\n", code); delay(2000); }
}

void sendLamps() {
  for (int i = 0; i < MAX_NODES; i++) {
    String id; bool on, dark;
    {
      Guard g;
      if (i >= nodeCount || !nodes[i].reportDue) continue;
      nodes[i].reportDue = false;
      id = nodes[i].id; on = nodes[i].lampOn; dark = nodes[i].dark;
    }
    String reply;
    int code = postJson("/api/device/light/" + id, String("{\"state\":\"") + (on ? "on" : "off") + "\",\"ldr_dark\":" + (dark ? "true" : "false") + "}", &reply);
    if (code != 200) { Serial.printf("Server: lamp %s HTTP %d\n", id.c_str(), code); if (code < 0) serverOk = false; continue; }
    serverOk = true;
    String m = jsonString(reply, "mode"), a = jsonString(reply, "on_time"), b = jsonString(reply, "off_time");
    if (a.length() != 5 || b.length() != 5) continue;
    Guard g;
    Node &n = nodes[i];
    n.mode = m == "force_on" ? MODE_FORCE_ON : m == "force_off" ? MODE_FORCE_OFF : MODE_AUTO;
    n.onMin = toMinutes(a); n.offMin = toMinutes(b);
    n.haveSettings = true; n.settingsAt = millis();
  }
}

void sendPosts() {
  for (int i = 0; i < MAX_POSTS; i++) {
    String id; bool sos;
    {
      Guard g;
      if (i >= postCount || !(posts[i].toSend || posts[i].pollDue)) continue;
      id = posts[i].id; sos = posts[i].toSend;
      posts[i].pollDue = false;
    }
    if (sos) {
      int code = postJson("/api/device/sos", "{\"post_id\":\"" + id + "\"}");
      Serial.printf("Server: SOS from %s HTTP %d\n", id.c_str(), code);
      if (code == 200 || code == 404) { Guard g; posts[i].toSend = false; }      // 404 = no such post on the server
      if (code != 200) continue;                 // not delivered: tried again on the next round
      serverOk = true;
    }
    String reply;
    int code = postJson("/api/device/sos/" + id + "/poll", "{}", &reply);
    if (code != 200) { if (code < 0) serverOk = false; continue; }
    serverOk = true;
    String s = jsonString(reply, "state");
    uint8_t state = s == "open" ? SOS_OPEN : s == "acknowledged" ? SOS_ACKNOWLEDGED : SOS_NONE;
    Guard g;
    if (posts[i].toSend) continue;               // pressed again while we were asking
    if (state != posts[i].state) Serial.printf("[%s] SOS is now: %s\n", id.c_str(), s.c_str());
    posts[i].state = state;
    if (state != SOS_OPEN) posts[i].siren = false;
  }
}

void networkTask(void *) {
  for (;;) {
    keepWiFi();
    if (WiFi.status() == WL_CONNECTED) { sendPosts(); sendLamps(); sendPosts(); sendReadings(); }
    digitalWrite(LED_PIN, serverOk ? HIGH : LOW);
    delay(100);
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== Zoo gateway ===");
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  pinMode(SILENCE_PIN, INPUT_PULLUP);
  lock = xSemaphoreCreateMutex();
  inbox = xQueueCreate(16, sizeof(NodeMsg));
  queue = (Reading *)malloc(sizeof(Reading) * MAX_QUEUE);
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);                  // keepWiFi() does it without leaving the channel
  WiFi.setSleep(false);                          // a sleeping radio would miss the nodes
  if (!lock || !inbox || !queue || !linkStart(onRadio)) {
    Serial.println("Start failed, restarting"); delay(3000); ESP.restart();
  }
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  xTaskCreatePinnedToCore(networkTask, "network", 10240, nullptr, 1, nullptr, 0);
  Serial.println("Listening for nodes");
}

void loop() {
  NodeMsg m;
  if (xQueueReceive(inbox, &m, pdMS_TO_TICKS(20)) == pdTRUE) {
    if (linkValid(m, MSG_READING)) handleMessage(m);
    else if (linkValid(m, MSG_SOS) || linkValid(m, MSG_SOS_POLL)) handlePost(m);
  }
  runSiren();
  Guard g;
  for (int i = 0; i < nodeCount; i++)
    if (!nodes[i].silent && millis() - nodes[i].seenAt > 60000) {
      nodes[i].silent = true;
      Serial.printf("[%s] NODE SILENT for 60 seconds\n", nodes[i].id);
    }
  for (int i = 0; i < postCount; i++)
    if (!posts[i].silent && millis() - posts[i].seenAt > 60000) {
      posts[i].silent = true;
      Serial.printf("[%s] SOS POST SILENT for 60 seconds\n", posts[i].id);
    }
}

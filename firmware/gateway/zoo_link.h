// The radio messages between the nodes and the gateway (ESP-NOW).
// The same file is in the gateway and node folders: change both together.
#pragma once
#include <Arduino.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include <mbedtls/md.h>

const uint32_t LINK_MAGIC = 0x315A4F4F;
const uint8_t LINK_BROADCAST[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
const int16_t NO_VALUE = INT16_MIN;              // sensor failed

// SOS posts use NodeMsg too: MSG_SOS = button held, MSG_SOS_POLL = "I am here, any news?"
enum : uint8_t { MSG_READING = 1, MSG_REPLY = 2, MSG_SOS = 3, MSG_SOS_POLL = 4 };
enum : uint8_t { SOS_NONE = 0, SOS_OPEN = 1, SOS_ACKNOWLEDGED = 2 };   // GatewayMsg.mode in answers to a post
enum : uint8_t { MODE_AUTO = 0, MODE_FORCE_ON = 1, MODE_FORCE_OFF = 2 };

struct __attribute__((packed)) NodeMsg {         // node -> gateway
  uint32_t magic;
  uint8_t type;
  char id[16];                                   // enclosure ID
  uint32_t seq;
  uint32_t utc;                                  // when it was measured, 0 = clock not set
  int16_t temp10, hum10;                         // 28.5 is sent as 285
  uint8_t lampOn, dark;
  uint8_t tag[8];
};

struct __attribute__((packed)) GatewayMsg {      // gateway -> node
  uint32_t magic;
  uint8_t type;
  char id[16];
  uint32_t seq;                                  // the message being answered
  uint32_t utc;                                  // gateway's time, 0 = unknown
  uint8_t serverOnline;                          // the settings below come from the server just now
  uint8_t mode;
  uint16_t onMin, offMin;                        // minutes since midnight
  uint8_t tag[8];
};

// Signature made with DEVICE_KEY, so the boards ignore messages from strangers.
template <typename T> void linkTag(const T &m, uint8_t out[8]) {
  uint8_t full[32];
  mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), (const uint8_t *)DEVICE_KEY, strlen(DEVICE_KEY),
                  (const uint8_t *)&m, sizeof(T) - 8, full);
  memcpy(out, full, 8);
}

template <typename T> bool linkSend(T &m) {
  linkTag(m, m.tag);
  return esp_now_send(LINK_BROADCAST, (const uint8_t *)&m, sizeof(T)) == ESP_OK;
}

template <typename T> bool linkValid(const T &m, uint8_t type) {
  uint8_t want[8];
  if (m.magic != LINK_MAGIC || m.type != type || m.id[sizeof(m.id) - 1] != 0) return false;
  linkTag(m, want);
  return memcmp(want, m.tag, 8) == 0;
}

inline bool linkStart(esp_now_recv_cb_t onReceive) {
  // India allows channels 1 to 13. The default stops at 11, but phone hotspots do use 12 and 13.
  wifi_country_t india = {};
  memcpy(india.cc, "IN", 2);
  india.schan = 1;
  india.nchan = 13;
  india.policy = WIFI_COUNTRY_POLICY_MANUAL;
  if (esp_wifi_set_country(&india) != ESP_OK) Serial.println("Could not set the WiFi country");
  if (esp_now_init() != ESP_OK) return false;
  esp_now_peer_info_t peer = {};
  memcpy(peer.peer_addr, LINK_BROADCAST, 6);
  peer.channel = 0;                              // whatever channel the radio is on
  peer.ifidx = WIFI_IF_STA;
  return esp_now_add_peer(&peer) == ESP_OK && esp_now_register_recv_cb(onReceive) == ESP_OK;
}

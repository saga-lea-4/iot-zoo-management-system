// Environment node: reads a DHT22 and posts temperature and humidity to the Flask server.
// Board: ESP32 Dev Module.  Libraries (Library Manager):
//   "DHT sensor library" by Adafruit, and "Adafruit Unified Sensor".
//
// Wiring (3.3V):  DHT22 VCC -> 3V3,  GND -> GND,  DATA -> GPIO 4.
//   - A 3-pin DHT22 module already has the pull-up resistor.
//   - A bare 4-pin DHT22 needs a 10k resistor between VCC and DATA; pin 3 stays unconnected.

#include <WiFi.h>
#include <HTTPClient.h>
#include <DHT.h>
#include "config.h"

#define DHT_PIN  4
#define DHT_TYPE DHT22

DHT dht(DHT_PIN, DHT_TYPE);
unsigned long lastSend = 0;
bool firstLoop = true;

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("Connecting to WiFi");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("\nConnected, IP: ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("\nWiFi not connected, will retry");
  }
}

void sendReading() {
  float humidity = dht.readHumidity();
  float temp = dht.readTemperature();         // degrees Celsius
  if (isnan(humidity) || isnan(temp)) {
    Serial.println("DHT read failed, check wiring");
    return;
  }
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("No WiFi, skipping this reading");
    return;
  }

  char body[128];
  snprintf(body, sizeof(body),
           "{\"enclosure_id\":\"%s\",\"temp\":%.1f,\"humidity\":%.1f}",
           ENCLOSURE_ID, temp, humidity);

  HTTPClient http;
  http.begin(SERVER_URL);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  int code = http.POST((uint8_t *)body, strlen(body));
  Serial.printf("%s -> HTTP %d\n", body, code);
  http.end();
}

void setup() {
  Serial.begin(115200);
  dht.begin();
  delay(2000);                                // let the sensor settle
  connectWiFi();
}

void loop() {
  connectWiFi();
  if (firstLoop || millis() - lastSend >= SEND_INTERVAL_MS) {
    firstLoop = false;
    lastSend = millis();
    sendReading();
  }
  delay(200);
}

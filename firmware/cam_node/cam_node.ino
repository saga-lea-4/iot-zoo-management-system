// Camera node: takes a picture every few seconds and posts it to the Flask server,
// which counts the people and throws the picture away. Nothing is stored on the camera.
//
// Board: "AI Thinker ESP32-CAM" (Tools > Board > esp32).  No extra libraries needed.
// Upload: put the camera on its USB base board (or FTDI: IO0 to GND while uploading, then
// remove the wire and press reset). Serial Monitor: 115200 baud.

#include "esp_camera.h"
#include "img_converters.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include "config.h"

// Pin map of the AI Thinker ESP32-CAM
#define PWDN_GPIO_NUM   32
#define RESET_GPIO_NUM  -1
#define XCLK_GPIO_NUM    0
#define SIOD_GPIO_NUM   26
#define SIOC_GPIO_NUM   27
#define Y9_GPIO_NUM     35
#define Y8_GPIO_NUM     34
#define Y7_GPIO_NUM     39
#define Y6_GPIO_NUM     36
#define Y5_GPIO_NUM     21
#define Y4_GPIO_NUM     19
#define Y3_GPIO_NUM     18
#define Y2_GPIO_NUM      5
#define VSYNC_GPIO_NUM  25
#define HREF_GPIO_NUM   23
#define PCLK_GPIO_NUM   22
#define FLASH_LED_PIN    4   // the bright white LED; kept off

unsigned long lastSend = 0;
bool firstLoop = true;

bool useJpegSensor = true;   // false for sensors without JPEG output (GC2145, OV7670...)

bool tryCamera(bool jpeg) {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM;  c.pin_d1 = Y3_GPIO_NUM;  c.pin_d2 = Y4_GPIO_NUM;  c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM;  c.pin_d5 = Y7_GPIO_NUM;  c.pin_d6 = Y8_GPIO_NUM;  c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM;  c.pin_pclk = PCLK_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM;  c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM;  c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM;  c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000;
  c.fb_count = 1;
  if (jpeg) {
    c.pixel_format = PIXFORMAT_JPEG;
    c.frame_size = FRAMESIZE_VGA;      // 640 x 480 is enough for counting people
    c.jpeg_quality = 12;               // 10 = best quality, 63 = smallest file
  } else {
    // Raw colour picture, converted to JPEG on the ESP32 before sending.
    c.pixel_format = PIXFORMAT_RGB565;
    c.fb_location = CAMERA_FB_IN_PSRAM;
    c.frame_size = psramFound() ? FRAMESIZE_VGA : FRAMESIZE_QVGA;
  }
  return esp_camera_init(&c) == ESP_OK;
}

bool startCamera() {
  if (tryCamera(true)) {
    useJpegSensor = true;
    Serial.println("Camera ready (JPEG sensor)");
    return true;
  }
  esp_camera_deinit();
  Serial.println("No JPEG output on this sensor, switching to RGB565 + software JPEG");
  if (tryCamera(false)) {
    useJpegSensor = false;
    Serial.println("Camera ready (RGB565 mode)");
    return true;
  }
  Serial.println("Camera start failed. Check that the ribbon cable latch is closed.");
  return false;
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.print("Connecting to WiFi");
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);              // steadier uploads
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("\nConnected, IP: ");
    Serial.println(WiFi.localIP());
    Serial.printf("Sending pictures to %s (enclosure %s)\n", SERVER_BASE, ENCLOSURE_ID);
  } else {
    Serial.println("\nWiFi not connected, will retry (the network must be 2.4 GHz)");
  }
}

void sendPicture() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("No WiFi, skipping this picture");
    return;
  }
  // The camera keeps one old frame in its buffer. Throw it away so the count is about now.
  camera_fb_t *old = esp_camera_fb_get();
  if (old) esp_camera_fb_return(old);

  camera_fb_t *fb = esp_camera_fb_get();
  if (!fb) {
    Serial.println("Could not take a picture");
    return;
  }

  uint8_t *jpgBuf = fb->buf;
  size_t jpgLen = fb->len;
  bool converted = false;
  if (!useJpegSensor) {
    if (!frame2jpg(fb, 80, &jpgBuf, &jpgLen)) {
      Serial.println("JPEG conversion failed");
      esp_camera_fb_return(fb);
      return;
    }
    converted = true;
  }

  String url = String(SERVER_BASE) + "/api/device/camera/" + ENCLOSURE_ID;
  HTTPClient http;
  http.begin(url);
  http.setTimeout(30000);            // counting can take a few seconds on a laptop
  http.addHeader("Content-Type", "image/jpeg");
  http.addHeader("X-Device-Key", DEVICE_KEY);
  int code = http.POST(jpgBuf, jpgLen);
  Serial.printf("%u bytes -> HTTP %d  %s\n", (unsigned)jpgLen, code, code > 0 ? http.getString().c_str() : "(no answer from server)");
  http.end();
  if (converted) free(jpgBuf);
  esp_camera_fb_return(fb);
}

void setup() {
  Serial.begin(115200);
  pinMode(FLASH_LED_PIN, OUTPUT);
  digitalWrite(FLASH_LED_PIN, LOW);
  delay(500);
  if (!startCamera()) {
    delay(5000);
    ESP.restart();
  }
  connectWiFi();
}

void loop() {
  connectWiFi();
  if (firstLoop || millis() - lastSend >= SEND_INTERVAL_MS) {
    firstLoop = false;
    lastSend = millis();
    sendPicture();
  }
  delay(200);
}
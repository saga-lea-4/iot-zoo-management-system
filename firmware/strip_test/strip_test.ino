// LED strip test: the strip changes red, green, blue, off, once per second.
// Wiring: 5V -> 3V3, GND -> GND, DI -> GPIO 26 (the DI end of the strip, not DO).
// Upload enclosure_node_v2 again when the strip works.
#include <FastLED.h>

#define STRIP_PIN 26
#define PIXELS    9

CRGB pixels[PIXELS];

void show(const CRGB &colour, const char *name) {
  fill_solid(pixels, PIXELS, colour);
  FastLED.show();
  Serial.println(name);
  delay(1000);
}

void setup() {
  Serial.begin(115200);
  FastLED.addLeds<WS2812B, STRIP_PIN, GRB>(pixels, PIXELS);
  FastLED.setBrightness(60);
}

void loop() {
  show(CRGB::Red, "red");
  show(CRGB::Green, "green");
  show(CRGB::Blue, "blue");
  show(CRGB::Black, "off");
}

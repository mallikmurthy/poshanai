#include <WiFi.h>
#include <HTTPClient.h>
#include <SPI.h>
#include <MFRC522.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "HX711.h"

// --- Wi-Fi & Server Settings ---
const char* ssid = "vivo Y72 5G";
const char* password = "Mallik@07";
const char* serverUrl = "http://10.121.27.116:5000/serve";

// --- Pin Definitions (Safe ESP32 Pins) ---
#define SS_PIN         5
#define RST_PIN        4
#define HX_DT          26
#define HX_SCK         27
#define BUZZER_PIN     15

MFRC522 rfid(SS_PIN, RST_PIN);
HX711 scale;
Adafruit_SSD1306 display(128, 64, &Wire, -1);

// --- Positive Calibration Factor ---
// Set to positive so 117500 raw counts convert properly into grams
float calibration_factor = 500.0; 

void beep(int duration) {
  digitalWrite(BUZZER_PIN, HIGH);
  delay(duration);
  digitalWrite(BUZZER_PIN, LOW);
}

void updateOLED(String line1, String line2) {
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(WHITE);
  display.setCursor(0, 10);
  display.println(line1);
  display.setCursor(0, 35);
  display.println(line2);
  display.display();
}

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n[BOOT] Starting Station 1 (3kg Load Cell)...");
  
  pinMode(BUZZER_PIN, OUTPUT);

  if(!display.begin(SSD1306_SWITCHCAPVCC, 0x3C)) {
    Serial.println("[ERROR] OLED allocation failed!");
    while(true);
  }
  updateOLED("Station 1", "Connecting WiFi...");

  // Wi-Fi connection with a 10-second timeout
  WiFi.begin(ssid, password);
  unsigned long wifiStart = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - wifiStart < 10000) {
    delay(500);
    Serial.print(".");
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("\n[OK] WiFi Connected!");
    updateOLED("WiFi Connected", "Initializing Scale");
  } else {
    Serial.println("\n[WARNING] WiFi Connection Failed. Continuing offline.");
    updateOLED("WiFi Failed", "Continuing Offline");
    delay(2000);
  }
  beep(150);

  Serial.println("[INIT] Initializing SPI and RFID...");
  SPI.begin();
  rfid.PCD_Init();
  
  // Initialize scale on safe pins (DT: 26, SCK: 27)
  Serial.println("[INIT] Initializing HX711 Scale on Pins 26/27...");
  scale.begin(HX_DT, HX_SCK);
  scale.set_scale(calibration_factor);
  
  // Tare the scale on boot (Ensure your empty plate is sitting on the scale when powering on!)
  scale.tare(); 

  Serial.println("[READY] Station 1 Setup Complete.");
  updateOLED("Station 1 Ready", "Scan RFID Card");
}

void loop() {
  // Wait for RFID card scan
  if (!rfid.PICC_IsNewCardPresent() || !rfid.PICC_ReadCardSerial()) {
    delay(100);
    return;
  }

  String uid = "";
  for (byte i = 0; i < rfid.uid.size; i++) {
    uid += String(rfid.uid.uidByte[i], HEX);
  }
  uid.toUpperCase();
  Serial.println("\n[RFID] Scanned UID: " + uid);
  beep(100);

  updateOLED("Card Scanned!", "Reading weight...");

  // Read net weight directly because scale.tare() zeroed out the empty plate at boot
  float food_weight = scale.get_units(5); 
  if (food_weight < 0) food_weight = 0;
  
  Serial.println("[SCALE] Measured Food Weight: " + String(food_weight) + "g");

  String studentName = "Student";

  if (WiFi.status() == WL_CONNECTED) {
    HTTPClient http;
    http.begin(serverUrl);
    http.addHeader("Content-Type", "application/json");

    String jsonPayload = "{\"uid\":\"" + uid + "\",\"served_weight\":" + String(food_weight, 2) + "}";
    int httpResponseCode = http.POST(jsonPayload);

    if (httpResponseCode > 0) {
      String response = http.getString();
      Serial.println("[SERVER] Response: " + response);
      
      // Parse student name from server response
      int nameIndex = response.indexOf("\"name\":\"");
      if (nameIndex != -1) {
        int startIndex = nameIndex + 8;
        int endIndex = response.indexOf("\"", startIndex);
        if (endIndex != -1) {
          studentName = response.substring(startIndex, endIndex);
        }
      }

      updateOLED("Welcome, " + studentName, "Food: " + String(food_weight, 1) + "g");
      beep(100); delay(100); beep(100);
    } else {
      Serial.println("[ERROR] HTTP POST failed, code: " + String(httpResponseCode));
      updateOLED("Server Error", "Check Laptop IP");
      beep(500);
    }
    http.end();
  } else {
    updateOLED("No WiFi", "Food: " + String(food_weight, 1) + "g");
    beep(300);
  }

  rfid.PICC_HaltA();
  delay(3000);
  updateOLED("Station 1 Ready", "Scan RFID Card");
}

const int RED_PIN = 27;
const int YELLOW_PIN = 26;
const int GREEN_PIN = 25;
const int PIR_PIN = 33;

// HC-SR501 持续没有检测到人体后，超过这个时间才判定离开；
// 这样可以避免人坐着不动时因为短暂无触发就马上切到 absent。
const unsigned long ABSENT_TIMEOUT_MS = 20000;

String status = "IDLE";

unsigned long lastBlink = 0;
unsigned long lastCycle = 0;
unsigned long lastMotionAt = 0;
bool blinkState = false;
bool presenceKnown = false;
bool isPresent = false;
int cycleIndex = 0;

void allOff() {
  digitalWrite(RED_PIN, LOW);
  digitalWrite(YELLOW_PIN, LOW);
  digitalWrite(GREEN_PIN, LOW);
}

void resetAnimationState() {
  lastBlink = 0;
  lastCycle = 0;
  blinkState = false;
  cycleIndex = 0;
}

void reportPresence(bool present) {
  isPresent = present;
  presenceKnown = true;

  Serial.print("PRESENCE ");
  Serial.println(present ? "PRESENT" : "ABSENT");
}

void setup() {
  Serial.begin(115200);

  pinMode(RED_PIN, OUTPUT);
  pinMode(YELLOW_PIN, OUTPUT);
  pinMode(GREEN_PIN, OUTPUT);
  pinMode(PIR_PIN, INPUT);

  allOff();
  digitalWrite(GREEN_PIN, HIGH);

  bool motionDetected = digitalRead(PIR_PIN) == HIGH;
  lastMotionAt = millis();
  reportPresence(motionDetected);
}

void loop() {
  readCommand();
  updatePresence();
  renderLight();
}

void readCommand() {
  if (!Serial.available()) {
    return;
  }

  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  cmd.toUpperCase();

  if (
    cmd == "IDLE" ||
    cmd == "WORKING" ||
    cmd == "ATTENTION" ||
    cmd == "BLOCKED" ||
    cmd == "SUCCESS" ||
    cmd == "FAILED" ||
    cmd == "OFF"
  ) {
    status = cmd;

    Serial.print("OK ");
    Serial.println(status);

    resetAnimationState();
  }
}

void updatePresence() {
  unsigned long now = millis();
  bool motionDetected = digitalRead(PIR_PIN) == HIGH;

  if (motionDetected) {
    lastMotionAt = now;

    if (!presenceKnown || !isPresent) {
      reportPresence(true);
    }
    return;
  }

  if (!presenceKnown) {
    reportPresence(false);
    return;
  }

  if (isPresent && now - lastMotionAt >= ABSENT_TIMEOUT_MS) {
    reportPresence(false);
  }
}

void renderLight() {
  if (status == "OFF") {
    allOff();
    return;
  }

  if (status == "IDLE" || status == "SUCCESS") {
    allOff();
    digitalWrite(GREEN_PIN, HIGH);
    return;
  }

  if (status == "FAILED") {
    allOff();
    digitalWrite(RED_PIN, HIGH);
    return;
  }

  if (status == "ATTENTION") {
    blinkOne(YELLOW_PIN, 500);
    return;
  }

  if (status == "BLOCKED") {
    blinkOne(RED_PIN, 300);
    return;
  }

  if (status == "WORKING") {
    cycleLight(600);
    return;
  }
}

void blinkOne(int pin, int intervalMs) {
  unsigned long now = millis();

  if (now - lastBlink >= intervalMs) {
    lastBlink = now;
    blinkState = !blinkState;
  }

  allOff();
  digitalWrite(pin, blinkState ? HIGH : LOW);
}

void cycleLight(int intervalMs) {
  unsigned long now = millis();

  if (now - lastCycle >= intervalMs) {
    lastCycle = now;
    cycleIndex = (cycleIndex + 1) % 3;
  }

  allOff();

  if (cycleIndex == 0) {
    digitalWrite(GREEN_PIN, HIGH);
  } else if (cycleIndex == 1) {
    digitalWrite(YELLOW_PIN, HIGH);
  } else {
    digitalWrite(RED_PIN, HIGH);
  }
}

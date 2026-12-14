// HOVA display: монитор привода на ESP32 + GC9A01 (круглый, 240x240).
// Получает от HOVA по USB-Serial строки JSON (протокол в tapebk/display.py) и рисует состояние.
// Кадр собирается в памяти (спрайт 240x240) и выводится целиком: без мерцания.
//
// Шаблоны (поле "th" в кадре, настройка в HOVA):
//   0 RING   - кольцо прогресса + кольцо свободного места
//   1 REEL   - две бобины с лентой, вращаются со скоростью записи
//   2 RADAR  - радар: луч с шлейфом, точки-"находки" по мере выполнения
//   3 SCOPE  - график скорости за минуту + полоса прогресса
//   4 TANK   - ёмкость с волнами, уровень = прогресс (в простое: свободное место)
//   5 AUTO   - шаблоны по кругу, смена каждые 12 секунд
// Тревоги, "нет связи", "нет кассеты", "готово" рисует общий пульсирующий экран.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <TFT_eSPI.h>
#include <math.h>

static const int W = 240, CX = 120, CY = 120;
static const uint32_t LINK_TIMEOUT_MS = 4000;
static const int ARC_FROM = 30, ARC_TO = 330;
static const int THEMES = 5;
static const uint32_t AUTO_MS = 12000;

TFT_eSPI tft = TFT_eSPI();
TFT_eSprite spr = TFT_eSprite(&tft);

struct Frame {
  char mode[12] = "idle";
  float pct = -1;
  int speed = 0, temp = -1, freePct = -1, alerts = 0, ses = 0, sesOf = 0, eta = -1, theme = 0;
  float doneGib = 0;
  char label[16] = "";
  char note[20] = "";
} fr;

uint32_t lastFrameMs = 0;
bool everSeen = false;
float shownPct = 0, shownFree = 0, shownSpeed = 0;
float angL = 0, angR = 0;
uint32_t prevMs = 0, lastHist = 0;
uint8_t hist[60];
String line;
uint16_t BG, TRACK, TXT, DIM, RED, AMBER, TEAL;

static uint16_t C(uint8_t r, uint8_t g, uint8_t b) { return tft.color565(r, g, b); }

struct Theme { const char* title; uint16_t color; };

Theme themeFor(const char* m, bool linkLost) {
  if (linkLost) return {"NO LINK", C(120, 120, 130)};
  if (!strcmp(m, "write")) return {"WRITING", C(226, 70, 140)};
  if (!strcmp(m, "verify")) return {"VERIFY", C(70, 150, 240)};
  if (!strcmp(m, "restore")) return {"RESTORE", C(70, 200, 130)};
  if (!strcmp(m, "scan")) return {"SCANNING", C(240, 180, 60)};
  if (!strcmp(m, "init")) return {"INIT TAPE", C(240, 180, 60)};
  if (!strcmp(m, "busy")) return {"BUSY", C(240, 180, 60)};
  if (!strcmp(m, "needs_tape")) return {"CHANGE TAPE", C(255, 170, 40)};
  if (!strcmp(m, "failed")) return {"FAILED", C(240, 70, 70)};
  if (!strcmp(m, "done")) return {"DONE", C(70, 200, 130)};
  if (!strcmp(m, "nocart")) return {"NO TAPE", C(150, 150, 165)};
  if (!strcmp(m, "offline")) return {"NO DRIVE", C(240, 70, 70)};
  if (!strcmp(m, "error")) return {"DRIVE ERROR", C(240, 70, 70)};
  return {"READY", C(90, 190, 190)};
}

bool isActive(const char* m) {
  return !strcmp(m, "write") || !strcmp(m, "verify") || !strcmp(m, "restore") || !strcmp(m, "scan") ||
         !strcmp(m, "init") || !strcmp(m, "busy");
}

const char* subFor(const char* m, bool linkLost, bool everSeen) {
  if (linkLost) return everSeen ? "check USB cable" : "waiting for HOVA";
  if (!strcmp(m, "needs_tape")) return "insert next cartridge";
  if (!strcmp(m, "failed")) return "see HOVA log";
  if (!strcmp(m, "done")) return "operation finished";
  if (!strcmp(m, "nocart")) return "insert cartridge";
  if (!strcmp(m, "offline")) return "check FC / power";
  if (!strcmp(m, "error")) return "see HOVA log";
  return "";
}

void parseLine(const String& s) {
  JsonDocument doc;
  if (deserializeJson(doc, s)) return;
  if ((doc["v"] | 0) < 1) return;
  strlcpy(fr.mode, doc["m"] | "idle", sizeof(fr.mode));
  fr.pct = doc["p"] | -1.0f;
  fr.speed = doc["s"] | 0;
  fr.temp = doc["t"] | -1;
  fr.freePct = doc["f"] | -1;
  fr.alerts = doc["a"] | 0;
  fr.ses = doc["i"] | 0;
  fr.sesOf = doc["n"] | 0;
  fr.eta = doc["e"] | -1;
  fr.theme = doc["th"] | 0;
  fr.doneGib = doc["d"] | 0.0f;
  strlcpy(fr.label, doc["l"] | "", sizeof(fr.label));
  strlcpy(fr.note, doc["g"] | "", sizeof(fr.note));
  lastFrameMs = millis();
  everSeen = true;
}

void pollSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      if (line.length()) parseLine(line);
      line = "";
    } else if (c != '\r') {
      if (line.length() < 400) line += c;
    }
  }
}

void fmtEta(char* out, size_t n, int sec) {
  if (sec < 0) { out[0] = 0; return; }
  if (sec >= 3600) snprintf(out, n, "ETA %dh%02dm", sec / 3600, (sec % 3600) / 60);
  else if (sec >= 60) snprintf(out, n, "ETA %dm%02ds", sec / 60, sec % 60);
  else snprintf(out, n, "ETA %ds", sec);
}

// строка "скорость  сеанс  время" для малых шаблонов
void infoLine(char* buf, size_t n, bool withSpeed = true) {
  char eta[16];
  fmtEta(eta, sizeof(eta), fr.eta);
  buf[0] = 0;
  if (withSpeed && fr.speed > 0) snprintf(buf, n, "%d MB/s", fr.speed);
  if (fr.ses > 0) {
    char t[20];
    if (fr.sesOf > 0) snprintf(t, sizeof(t), "  S%d/%d", fr.ses, fr.sesOf);
    else snprintf(t, sizeof(t), "  S%d", fr.ses);
    strlcat(buf, t, n);
  }
  if (eta[0]) { strlcat(buf, "  ", n); strlcat(buf, eta, n); }
}

// температура/TapeAlert и метка кассеты внизу
void footer(int yInfo, int yLabel) {
  char buf[24];
  spr.setTextDatum(MC_DATUM);
  if (fr.alerts > 0) {
    snprintf(buf, sizeof(buf), "ALERT %d", fr.alerts);
    spr.setTextColor(RED);
    spr.drawString(buf, CX, yInfo, 2);
  } else if (fr.temp >= 0) {
    snprintf(buf, sizeof(buf), "%d C", fr.temp);
    spr.setTextColor(fr.temp >= 55 ? AMBER : DIM);
    spr.drawString(buf, CX, yInfo, 2);
  }
  spr.setTextColor(TXT);
  spr.drawString(fr.label[0] ? fr.label : "no tape", CX, yLabel, 2);
}

void drawArc(int r, int ir, float frac, uint16_t col, uint16_t track) {
  spr.drawSmoothArc(CX, CY, r, ir, ARC_FROM, ARC_TO, track, BG, false);
  if (frac < 0) frac = 0;
  if (frac > 1) frac = 1;
  int end = ARC_FROM + (int)((ARC_TO - ARC_FROM) * frac);
  if (end > ARC_FROM) spr.drawSmoothArc(CX, CY, r, ir, ARC_FROM, end, col, BG, true);
}

struct Ctx {
  uint32_t now;
  float dt;
  bool active;
  const char* m;
  Theme th;
  float val;       // большое число: процент выполнения или (в простое) свободное место
  bool showVal;
  bool hasPct;     // есть настоящий процент выполнения
};

void bigValue(const Ctx& c, int x, int y, int font, bool withCaption) {
  char buf[12];
  spr.setTextDatum(MC_DATUM);
  spr.setTextColor(TXT);
  snprintf(buf, sizeof(buf), "%d", (int)(c.val + 0.5f));
  spr.drawString(buf, x, y, font);
  if (withCaption) {
    spr.setTextColor(DIM);
    if (c.active) spr.drawString("%", x + 66, y + 14, 4);
    else spr.drawString("% free", x + 6, y + 40, 2);
  }
}

// ---------- общий экран тревог/состояний: пульсирующие волны ----------
void drawStatus(const Ctx& c, bool linkLost) {
  spr.fillSprite(BG);
  bool blink = (c.now / 500) % 2;
  uint16_t col = c.th.color;
  if (!strcmp(c.m, "needs_tape") || !strcmp(c.m, "failed")) col = blink ? c.th.color : C(120, 60, 40);
  for (int k = 0; k < 3; k++) {
    int r = (int)((c.now / 14 + k * 40) % 120);
    if (r < 8) continue;
    uint8_t a = 255 - r * 2;
    spr.drawSmoothArc(CX, CY, r, r - 3, 0, 360, tft.alphaBlend(a, col, BG), BG, false);
  }
  spr.setTextDatum(MC_DATUM);
  spr.setTextColor(col);
  spr.drawString(c.th.title, CX, 102, 4);
  spr.setTextColor(DIM);
  spr.drawString(subFor(c.m, linkLost, everSeen), CX, 134, 2);
  if (!linkLost) footer(190, 218);
}

// ---------- шаблон 0: кольцо ----------
void drawRing(const Ctx& c) {
  spr.fillSprite(BG);
  uint16_t ringCol = c.th.color;
  if (c.hasPct && c.active) {
    drawArc(118, 106, shownPct / 100.0f, ringCol, TRACK);
  } else {
    spr.drawSmoothArc(CX, CY, 118, 106, ARC_FROM, ARC_TO, TRACK, BG, false);
    if (c.active) {
      int a = ARC_FROM + (int)((c.now / 12) % (ARC_TO - ARC_FROM - 40));
      spr.drawSmoothArc(CX, CY, 118, 106, a, a + 40, ringCol, BG, true);
    }
  }
  if (fr.freePct >= 0) {
    uint16_t fc = fr.freePct < 5 ? RED : (fr.freePct < 15 ? AMBER : TEAL);
    drawArc(97, 92, shownFree / 100.0f, fc, TRACK);
  }
  spr.setTextDatum(MC_DATUM);
  spr.setTextColor(c.th.color);
  spr.drawString(c.th.title, CX, 52, 4);
  if (c.active && c.hasPct) bigValue(c, CX - 8, 108, 7, true);
  else if (!strcmp(c.m, "scan") && fr.note[0]) { spr.setTextColor(TXT); spr.drawString(fr.note, CX, 108, 4); }
  else if (!c.active && fr.freePct >= 0) bigValue(c, CX - 8, 108, 7, true);
  if (c.active) {
    spr.setTextColor(TXT);
    if (fr.speed > 0) {
      char b[16];
      snprintf(b, sizeof(b), "%d MB/s", fr.speed);
      spr.drawString(b, CX, 150, 4);
    }
    char b[40];
    infoLine(b, sizeof(b), false);
    spr.setTextColor(DIM);
    spr.drawString(b, CX, 176, 2);
    float ang = (c.now % 3000) / 3000.0f * 2.0f * PI;
    spr.fillCircle(CX + (int)(112 * sinf(ang)), CY - (int)(112 * cosf(ang)), 2, BG);
  }
  footer(198, 224);
}

// ---------- шаблон 1: бобины ----------
void reel(int x, int y, float ang, float packR, uint16_t tapeCol) {
  spr.fillSmoothCircle(x, y, (int)packR, tapeCol, BG);                    // намотка ленты
  spr.fillSmoothCircle(x, y, 17, BG, tapeCol);                           // окно ступицы
  spr.drawSmoothArc(x, y, 18, 15, 0, 360, DIM, BG, false);
  for (int k = 0; k < 3; k++) {                                          // спицы
    float a = ang + k * 2.0944f;
    spr.drawWedgeLine(x, y, x + 13 * sinf(a), y - 13 * cosf(a), 2.5, 1.5, TXT, BG);
  }
  spr.fillSmoothCircle(x, y, 4, TXT, BG);
  float m = ang * 0.5f + 0.7f;                                           // отметка на пачке: видно вращение
  spr.fillSmoothCircle(x + (packR - 4) * sinf(m), y - (packR - 4) * cosf(m), 2, TXT, tapeCol);
}

void drawReel(const Ctx& c) {
  spr.fillSprite(BG);
  float omega = fr.speed > 0 && c.active ? 1.2f + fr.speed / 38.0f : (c.active ? 1.0f : 0.0f);
  angL -= omega * c.dt;       // подающая крутится в одну сторону
  angR -= omega * c.dt;
  float f = c.hasPct ? shownPct / 100.0f : 0;
  float pl = 22 + 20 * (1 - f), pr = 22 + 20 * f;
  uint16_t tape = tft.alphaBlend(150, c.th.color, BG);
  const int LX = 66, RX = 174, RY = 106;
  // путь ленты
  spr.drawLine(LX + 2, RY + (int)pl, 96, 152, TXT);
  spr.drawLine(96, 152, 144, 152, TXT);
  spr.drawLine(144, 152, RX - 2, RY + (int)pr, TXT);
  spr.fillRoundRect(106, 148, 28, 8, 2, DIM);                             // головка
  reel(LX, RY, angL, pl, tape);
  reel(RX, RY, angR, pr, tape);
  spr.setTextDatum(MC_DATUM);
  spr.setTextColor(c.th.color);
  spr.drawString(c.th.title, CX, 20, 2);
  char b[40];
  if (c.active) { infoLine(b, sizeof(b)); spr.setTextColor(DIM); spr.drawString(b, CX, 38, 2); }
  bigValue(c, CX - 6, 184, 7, false);
  spr.setTextColor(DIM);
  spr.drawString(c.active ? "%" : "% free", CX + (c.active ? 62 : 70), 190, c.active ? 4 : 2);
  footer(222, 238);
}

// ---------- шаблон 2: радар ----------
void drawRadar(const Ctx& c) {
  spr.fillSprite(BG);
  float sw = fmodf(c.now * 0.18f, 360.0f);                               // градусов, оборот ~2 с
  if (c.active || !strcmp(c.m, "idle")) {
    for (int k = 0; k < 46; k++) {
      float a1 = (sw - k * 2.0f) * DEG_TO_RAD, a2 = (sw - (k + 1) * 2.0f) * DEG_TO_RAD;
      uint8_t al = (uint8_t)((c.active ? 190 : 70) - k * (c.active ? 4 : 1.5f));
      spr.fillTriangle(CX, CY, CX + (int)(112 * sinf(a1)), CY - (int)(112 * cosf(a1)),
                       CX + (int)(112 * sinf(a2)), CY - (int)(112 * cosf(a2)), tft.alphaBlend(al, c.th.color, BG));
    }
  }
  for (int r = 28; r <= 112; r += 28) spr.drawSmoothCircle(CX, CY, r, TRACK, BG);
  spr.drawLine(CX, CY - 112, CX, CY + 112, TRACK);
  spr.drawLine(CX - 112, CY, CX + 112, CY, TRACK);
  // точки: чем больше выполнено, тем больше "находок"; подсвечиваются при проходе луча
  int n = c.hasPct && c.active ? (int)(shownPct / 4) : 0;
  for (int i = 0; i < n && i < 25; i++) {
    float ang = fmodf(i * 137.5f, 360.0f);
    float rad = 30 + (i * 53) % 78;
    float diff = fmodf(sw - ang + 720.0f, 360.0f);
    uint8_t al = diff < 90 ? 255 - (int)(diff * 2.6f) : 45;
    spr.fillSmoothCircle(CX + (int)(rad * sinf(ang * DEG_TO_RAD)), CY - (int)(rad * cosf(ang * DEG_TO_RAD)), 3,
                         tft.alphaBlend(al, c.th.color, BG), BG);
  }
  float la = sw * DEG_TO_RAD;
  spr.drawLine(CX, CY, CX + (int)(112 * sinf(la)), CY - (int)(112 * cosf(la)), c.th.color);
  if (c.hasPct && c.active) drawArc(118, 114, shownPct / 100.0f, c.th.color, TRACK);
  else spr.drawSmoothArc(CX, CY, 118, 114, ARC_FROM, ARC_TO, TRACK, BG, false);
  spr.fillSmoothCircle(CX, CY, 48, BG, TRACK);                            // тёмный диск под текст
  spr.drawSmoothArc(CX, CY, 48, 46, 0, 360, c.th.color, BG, false);
  spr.setTextDatum(MC_DATUM);
  bigValue(c, CX, 112, 7, false);
  spr.setTextColor(DIM);
  char b[16];
  if (c.active && fr.speed > 0) snprintf(b, sizeof(b), "%d MB/s", fr.speed);
  else snprintf(b, sizeof(b), c.active ? "%%" : "%% free");
  spr.drawString(b, CX, 146, 2);
  spr.setTextColor(c.th.color);
  spr.fillRoundRect(CX - 48, 8, 96, 20, 4, BG);
  spr.drawString(c.th.title, CX, 18, 2);
  footer(212, 228);
}

// ---------- шаблон 3: график скорости ----------
void drawScope(const Ctx& c) {
  spr.fillSprite(BG);
  spr.setTextDatum(MC_DATUM);
  spr.setTextColor(c.th.color);
  spr.drawString(c.th.title, CX, 20, 2);
  char b[40];
  if (c.active) { infoLine(b, sizeof(b)); spr.setTextColor(DIM); spr.drawString(b, CX, 38, 2); }
  const int X0 = 30, Y1 = 128, H = 70;                                    // график 60 точек по 3 px
  int mx = 160;
  for (int i = 0; i < 60; i++) if (hist[i] > mx) mx = hist[i];
  for (int g = 0; g <= 2; g++) spr.drawFastHLine(X0, Y1 - g * H / 2, 180, TRACK);
  int px = -1, py = 0;
  for (int i = 0; i < 60; i++) {
    int h = hist[i] * H / mx;
    int x = X0 + i * 3;
    uint8_t al = 70 + i * 3;
    if (h > 0) spr.fillRect(x, Y1 - h, 2, h, tft.alphaBlend(al, c.th.color, BG));
    if (px >= 0) spr.drawLine(px, py, x, Y1 - h, TXT);
    px = x;
    py = Y1 - h;
  }
  // бегущий "курсор" в правом краю
  if (c.active) spr.fillSmoothCircle(X0 + 59 * 3 + 1, py, 3, TXT, BG);
  spr.setTextColor(DIM);
  spr.drawString("MB/s", X0 + 14, 56, 2);
  bigValue(c, CX - 8, 166, 7, false);
  spr.setTextColor(DIM);
  spr.drawString(c.active ? "%" : "% free", CX + (c.active ? 64 : 72), 172, c.active ? 4 : 2);
  // полоса прогресса
  spr.fillRoundRect(60, 196, 120, 8, 4, TRACK);
  int wf = (int)(120 * (c.val / 100.0f));
  if (wf > 2) spr.fillRoundRect(60, 196, wf, 8, 4, c.active ? c.th.color : TEAL);
  footer(214, 230);
}

// ---------- шаблон 4: ёмкость с волнами ----------
void drawTank(const Ctx& c) {
  spr.fillSprite(BG);
  float t = c.now / 1000.0f;
  float lvl = c.val / 100.0f;
  if (lvl < 0) lvl = 0;
  if (lvl > 1) lvl = 1;
  const int top = 22, bot = 218;
  float ys0 = bot - lvl * (bot - top);
  uint16_t front = tft.alphaBlend(210, c.active ? c.th.color : TEAL, BG);
  uint16_t back = tft.alphaBlend(110, c.active ? c.th.color : TEAL, BG);
  float amp = c.active ? 1.0f + fr.speed / 60.0f : 0.8f;                  // быстрее запись - сильнее волны
  if (lvl > 0.002f) {
    for (int x = 24; x <= 216; x++) {
      float dx = x - CX;
      float h = sqrtf(96.0f * 96.0f - dx * dx);
      int y0 = (int)(CY - h), y1 = (int)(CY + h);
      int yb = (int)(ys0 + amp * 3.5f * sinf(dx * 0.06f + t * 1.5f + 2.0f));
      int yf = (int)(ys0 + amp * 4.0f * sinf(dx * 0.07f + t * 2.4f) + amp * 1.8f * sinf(dx * 0.16f - t * 3.2f));
      if (yb < y0) yb = y0;
      if (yf < y0) yf = y0;
      if (yb < y1) spr.drawFastVLine(x, yb, y1 - yb, back);
      if (yf < y1) spr.drawFastVLine(x, yf, y1 - yf, front);
    }
    for (int i = 0; i < 7; i++) {                                         // пузырьки
      float ph = fmodf(t * (0.12f + 0.03f * (i % 3)) + i * 0.14f, 1.0f);
      float bx = CX + 62 * sinf(i * 2.3f + t * 0.4f) * (0.5f + 0.5f * cosf(i * 1.7f));
      float by = bot - 8 - ph * (bot - 8 - ys0);
      if (by > ys0 + 6) spr.drawCircle((int)bx, (int)by, 2 + i % 3, TXT);
    }
  }
  spr.drawSmoothArc(CX, CY, 108, 101, 0, 360, tft.alphaBlend(200, c.th.color, BG), BG, false);
  spr.setTextDatum(MC_DATUM);
  spr.setTextColor(TXT);
  spr.drawString(c.th.title, CX, 38, 2);
  bigValue(c, CX - 8, 100, 7, false);
  spr.drawString(c.active ? "%" : "% free", CX + (c.active ? 64 : 70), c.active ? 114 : 116, c.active ? 4 : 2);
  if (c.active) {
    char b[40];
    infoLine(b, sizeof(b));
    spr.drawString(b, CX, 148, 2);
  }
  footer(182, 202);
}

void render() {
  uint32_t now = millis();
  float dt = prevMs ? (now - prevMs) / 1000.0f : 0.03f;
  if (dt > 0.2f) dt = 0.2f;
  prevMs = now;
  bool linkLost = !everSeen || (now - lastFrameMs > LINK_TIMEOUT_MS);
  Ctx c;
  c.now = now;
  c.dt = dt;
  c.m = linkLost ? "idle" : fr.mode;
  c.th = themeFor(fr.mode, linkLost);
  c.active = !linkLost && isActive(c.m);
  c.hasPct = c.active && fr.pct >= 0 && strcmp(c.m, "scan") && strcmp(c.m, "init") && strcmp(c.m, "busy");

  shownPct += ((fr.pct >= 0 ? fr.pct : 0) - shownPct) * 0.25f;
  shownFree += ((fr.freePct >= 0 ? fr.freePct : 0) - shownFree) * 0.2f;
  c.val = c.hasPct ? shownPct : (c.active ? 0 : shownFree);

  if (c.active && now - lastHist >= 1000) {                               // история скорости раз в секунду
    lastHist = now;
    memmove(hist, hist + 1, 59);
    hist[59] = (uint8_t)(fr.speed > 255 ? 255 : fr.speed);
  } else if (!c.active && now - lastHist >= 1000) {
    lastHist = now;
    memmove(hist, hist + 1, 59);
    hist[59] = 0;
  }

  bool statusMode = linkLost || !strcmp(c.m, "failed") || !strcmp(c.m, "needs_tape") || !strcmp(c.m, "offline") ||
                    !strcmp(c.m, "error") || !strcmp(c.m, "nocart") || !strcmp(c.m, "done");
  if (!linkLost) {
    // состояние в c.m для тревог берём из кадра
    c.m = fr.mode;
    statusMode = !c.active && strcmp(c.m, "idle");
  }
  if (statusMode) {
    drawStatus(c, linkLost);
  } else {
    int th = fr.theme;
    if (th >= THEMES) th = (now / AUTO_MS) % THEMES;
    switch (th) {
      case 1: drawReel(c); break;
      case 2: drawRadar(c); break;
      case 3: drawScope(c); break;
      case 4: drawTank(c); break;
      default: drawRing(c); break;
    }
  }
  spr.pushSprite(0, 0);
}

void setup() {
  Serial.setRxBufferSize(1024);               // до begin(), иначе игнорируется
  Serial.begin(115200);
  tft.init();
  tft.setRotation(0);
  // заставка: по ней видно, что экран, проводка и подсветка живы
  uint16_t cols[4] = {TFT_RED, TFT_GREEN, TFT_BLUE, TFT_WHITE};
  for (int i = 0; i < 4; i++) { tft.fillScreen(cols[i]); delay(350); }
  tft.fillScreen(TFT_BLACK);
  tft.setTextColor(TFT_WHITE, TFT_BLACK);
  tft.setTextDatum(MC_DATUM);
  tft.drawString("HOVA", 120, 100, 4);
  tft.drawString("display", 120, 135, 2);
  BG = C(8, 8, 14); TRACK = C(40, 38, 54); TXT = C(235, 235, 240); DIM = C(140, 140, 160);
  RED = C(240, 70, 70); AMBER = C(255, 170, 40); TEAL = C(90, 190, 190);
  // 16 бит (115 КБ) на классическом ESP32 часто не находит сплошного блока кучи: пробуем 16, затем 8 бит (58 КБ)
  spr.setColorDepth(16);
  bool ok = spr.createSprite(W, W);
  int depth = 16;
  if (!ok) {
    spr.setColorDepth(8);
    ok = spr.createSprite(W, W);
    depth = 8;
  }
  Serial.printf("HOVA display: sprite %s depth=%d heap=%u maxblock=%u\n", ok ? "ok" : "FAIL", depth, ESP.getFreeHeap(),
                ESP.getMaxAllocHeap());
  if (!ok) {
    tft.setTextColor(TFT_RED);
    tft.drawString("no RAM for sprite", 120, 170, 2);
    while (true) delay(1000);
  }
  delay(800);
}

void loop() {
  static uint32_t lastDraw = 0;
  pollSerial();
  if (millis() - lastDraw >= 40) {
    lastDraw = millis();
    render();
  }
}

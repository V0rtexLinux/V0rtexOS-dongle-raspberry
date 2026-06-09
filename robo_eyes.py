"""
robo_eyes.py — Animação de olhos para OLED SSD1306 128×64
Equivalente à biblioteca FluxGarage RoboEyes do firmware ESP8266.

Dependências:
    pip install luma.oled Pillow
"""

import time
import math
import random
import threading
from typing import Optional

try:
    from PIL import Image, ImageDraw
    from luma.core.interface.serial import i2c
    from luma.oled.device import ssd1306
    LUMA_OK = True
except ImportError:
    LUMA_OK = False

from v0rtex_types import EyeMood, EyePosition, OLED_ADDR, OLED_W, OLED_H


# ─────────────────────────────────────────────────────────────────────────────
# CONSTANTES DE GEOMETRIA DOS OLHOS
# ─────────────────────────────────────────────────────────────────────────────

EYE_W      = 28       # largura de cada olho
EYE_H      = 28       # altura de cada olho
EYE_RADIUS = 8        # raio dos cantos
EYE_GAP    = 14       # espaço entre os dois olhos
CENTER_Y   = OLED_H // 2 - EYE_H // 2 + 4

LEFT_X  = OLED_W // 2 - EYE_GAP // 2 - EYE_W
RIGHT_X = OLED_W // 2 + EYE_GAP // 2

PUPIL_R  = 5          # raio da pupila
SWEAT_R  = 3          # raio das gotas de suor


# ─────────────────────────────────────────────────────────────────────────────
# CLASSE PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

class RoboEyes:
    """
    Animação de olhos robóticos em display OLED SSD1306.
    Thread-safe: inicia um loop de 30 FPS em background.
    """

    def __init__(self, device=None):
        self._device      = device
        self._lock        = threading.Lock()
        self._running     = False
        self._thread: Optional[threading.Thread] = None

        # Estado atual
        self.mood        = EyeMood.DEFAULT
        self.position    = EyePosition.DEFAULT
        self.auto_blink  = True
        self.idle_mode   = True
        self.sweat       = False
        self.curiosity   = False
        self.closed      = False
        self.confused    = False          # animação de shake

        # Internos de animação
        self._blink_timer   = time.monotonic() + random.uniform(2.0, 5.0)
        self._blink_closing = False
        self._blink_open    = 1.0         # 0.0=fechado, 1.0=aberto
        self._idle_timer    = time.monotonic() + random.uniform(2.0, 6.0)
        self._idle_offset_x = 0
        self._idle_offset_y = 0
        self._idle_target_x = 0
        self._idle_target_y = 0
        self._confused_until = 0.0
        self._confused_phase = 0

    # ── Controle público ──────────────────────────────────────────────────────

    def set_mood(self, mood: EyeMood):
        with self._lock:
            self.mood = mood

    def set_position(self, pos: EyePosition):
        with self._lock:
            self.position = pos
            self._idle_offset_x = 0
            self._idle_offset_y = 0

    def set_autoblinker(self, on: bool):
        with self._lock:
            self.auto_blink = on

    def set_idle_mode(self, on: bool):
        with self._lock:
            self.idle_mode = on

    def set_sweat(self, on: bool):
        with self._lock:
            self.sweat = on

    def set_curiosity(self, on: bool):
        with self._lock:
            self.curiosity = on

    def open_eyes(self):
        with self._lock:
            self.closed = False
            self._blink_open = 1.0

    def close_eyes(self):
        with self._lock:
            self.closed = True
            self._blink_open = 0.0

    def anim_confused(self):
        """Agita os olhos por ~0.7 s (equivalente a anim_confused() do RoboEyes)."""
        with self._lock:
            self._confused_until = time.monotonic() + 0.7
            self._confused_phase = 0

    def reset_all(self):
        with self._lock:
            self.mood       = EyeMood.DEFAULT
            self.position   = EyePosition.DEFAULT
            self.auto_blink = True
            self.idle_mode  = True
            self.sweat      = False
            self.curiosity  = False
            self.closed     = False
            self._blink_open = 1.0

    # ── Loop de renderização ──────────────────────────────────────────────────

    def start(self):
        if not LUMA_OK or self._device is None:
            return
        self._running = True
        self._thread = threading.Thread(target=self._render_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)

    def _render_loop(self):
        frame_s = 1.0 / 30.0
        while self._running:
            t0 = time.monotonic()
            try:
                self._tick()
            except Exception:
                pass
            elapsed = time.monotonic() - t0
            wait = frame_s - elapsed
            if wait > 0:
                time.sleep(wait)

    def _tick(self):
        now = time.monotonic()

        with self._lock:
            mood      = self.mood
            position  = self.position
            auto_blink = self.auto_blink
            idle_mode  = self.idle_mode
            sweat      = self.sweat
            curiosity  = self.curiosity
            closed     = self.closed
            confused_until = self._confused_until

            # Auto-blink
            blink_open = self._blink_open
            if auto_blink and not closed:
                if now >= self._blink_timer and not self._blink_closing:
                    self._blink_closing = True
                elif self._blink_closing:
                    self._blink_open = max(0.0, self._blink_open - 0.25)
                    blink_open = self._blink_open
                    if self._blink_open <= 0.0:
                        self._blink_closing = False
                        self._blink_open = 0.0
                        self._blink_timer = now + random.uniform(2.0, 5.0)
                elif self._blink_open < 1.0:
                    self._blink_open = min(1.0, self._blink_open + 0.25)
                    blink_open = self._blink_open
            elif closed:
                blink_open = 0.0

            # Idle
            idle_dx = self._idle_offset_x
            idle_dy = self._idle_offset_y
            if idle_mode and not closed and position == EyePosition.DEFAULT:
                if now >= self._idle_timer:
                    self._idle_target_x = random.randint(-4, 4)
                    self._idle_target_y = random.randint(-3, 3)
                    self._idle_timer = now + random.uniform(1.5, 4.0)
                dx = self._idle_target_x - self._idle_offset_x
                dy = self._idle_target_y - self._idle_offset_y
                self._idle_offset_x += dx * 0.1
                self._idle_offset_y += dy * 0.1
                idle_dx = int(self._idle_offset_x)
                idle_dy = int(self._idle_offset_y)

            # Confused shake
            if confused_until > 0 and now < confused_until:
                self._confused_phase = (self._confused_phase + 1) % 6
                confused = True
                c_dx = 4 if self._confused_phase < 3 else -4
            else:
                confused = False
                c_dx = 0
                if self._confused_until > 0 and now >= self._confused_until:
                    self._confused_until = 0.0

        # Calcular posição dos olhos baseado em EyePosition
        pos_dx, pos_dy = self._position_offset(position)
        offset_x = pos_dx + idle_dx + c_dx
        offset_y = pos_dy + idle_dy

        self._draw_frame(mood, blink_open, offset_x, offset_y, sweat, curiosity)

    def _position_offset(self, pos: EyePosition):
        offsets = {
            EyePosition.DEFAULT: (0,  0),
            EyePosition.N:       (0, -5),
            EyePosition.NE:      (4, -5),
            EyePosition.E:       (4,  0),
            EyePosition.SE:      (4,  5),
            EyePosition.S:       (0,  5),
            EyePosition.SW:      (-4, 5),
            EyePosition.W:       (-4, 0),
            EyePosition.NW:      (-4,-5),
        }
        return offsets.get(pos, (0, 0))

    def _draw_frame(self, mood: EyeMood, blink_open: float,
                    offset_x: int, offset_y: int,
                    sweat: bool, curiosity: bool):
        if self._device is None:
            return

        img  = Image.new("1", (OLED_W, OLED_H), 0)
        draw = ImageDraw.Draw(img)

        eye_h_actual = max(2, int(EYE_H * blink_open))
        y_top_base   = CENTER_Y + (EYE_H - eye_h_actual) // 2

        for side in ("left", "right"):
            x = (LEFT_X if side == "left" else RIGHT_X) + offset_x
            y = y_top_base + offset_y

            # Clipar dentro do display
            x = max(0, min(x, OLED_W - EYE_W))
            y = max(0, min(y, OLED_H - eye_h_actual))

            self._draw_eye(draw, mood, x, y, EYE_W, eye_h_actual,
                           EYE_RADIUS, curiosity, side)

        # Suor (ANGRY mood)
        if sweat:
            sx = LEFT_X - 6 + offset_x
            sy = CENTER_Y - 10 + offset_y
            self._draw_sweat(draw, sx, sy)

        with self._lock:
            if self._device and self._running:
                try:
                    self._device.display(img)
                except Exception:
                    pass

    def _draw_eye(self, draw: ImageDraw.ImageDraw, mood: EyeMood,
                  x: int, y: int, w: int, h: int, r: int,
                  curiosity: bool, side: str):
        """Desenha um olho com a expressão do mood."""

        if mood == EyeMood.DEFAULT:
            self._rounded_rect(draw, x, y, w, h, min(r, h // 2))

        elif mood == EyeMood.HAPPY:
            # Arco para cima (olho semicircular)
            draw.arc([x, y - h // 2, x + w, y + h], start=180, end=360, fill=1)
            draw.chord([x, y - h // 2, x + w, y + h], start=180, end=360, fill=1)

        elif mood == EyeMood.ANGRY:
            # Retângulo com canto superior inclinado
            if side == "left":
                pts = [(x, y + h // 3), (x + w, y), (x + w, y + h), (x, y + h)]
            else:
                pts = [(x, y), (x + w, y + h // 3), (x + w, y + h), (x, y + h)]
            draw.polygon(pts, fill=1)

        elif mood == EyeMood.TIRED:
            # Retângulo com metade superior apagada (cansaço)
            half = max(1, h // 2)
            self._rounded_rect(draw, x, y + half, w, h - half, min(r, (h - half) // 2))

        # Curiosidade: pupila levemente diferente
        if curiosity:
            px = x + w // 2 + (3 if side == "right" else -3)
            py = y + h // 2
            draw.ellipse([px - PUPIL_R, py - PUPIL_R,
                          px + PUPIL_R, py + PUPIL_R], fill=0)

    def _rounded_rect(self, draw: ImageDraw.ImageDraw,
                      x: int, y: int, w: int, h: int, r: int):
        r = max(0, min(r, w // 2, h // 2))
        draw.rectangle([x + r, y, x + w - r, y + h], fill=1)
        draw.rectangle([x, y + r, x + w, y + h - r], fill=1)
        draw.ellipse([x,         y,         x + 2*r, y + 2*r],     fill=1)
        draw.ellipse([x + w-2*r, y,         x + w,   y + 2*r],     fill=1)
        draw.ellipse([x,         y + h-2*r, x + 2*r, y + h],       fill=1)
        draw.ellipse([x + w-2*r, y + h-2*r, x + w,   y + h],       fill=1)

    def _draw_sweat(self, draw: ImageDraw.ImageDraw, x: int, y: int):
        draw.ellipse([x, y, x + SWEAT_R*2, y + SWEAT_R*2], outline=1)
        draw.line([x + SWEAT_R, y, x + SWEAT_R - 3, y - 5], fill=1)


# ─────────────────────────────────────────────────────────────────────────────
# INICIALIZAÇÃO DO DEVICE LUMA
# ─────────────────────────────────────────────────────────────────────────────

def create_oled_device(i2c_port: int = 1) -> Optional[object]:
    """
    Inicializa o display SSD1306 via luma.oled.
    Retorna o device, ou None se o display não for encontrado.
    """
    if not LUMA_OK:
        return None
    try:
        serial = i2c(port=i2c_port, address=OLED_ADDR)
        device = ssd1306(serial, width=OLED_W, height=OLED_H)
        return device
    except Exception:
        return None


def show_text(device, line1: str, line2: str = ""):
    """Exibe texto simples no OLED (fallback quando a animação não está rodando)."""
    if not LUMA_OK or device is None:
        return
    try:
        from luma.core.render import canvas
        from PIL import ImageFont
        with canvas(device) as draw:
            draw.rectangle(device.bounding_box, outline=0, fill=0)
            draw.text((4, 4),  line1, fill=255)
            if line2:
                draw.text((4, 20), line2, fill=255)
    except Exception:
        pass

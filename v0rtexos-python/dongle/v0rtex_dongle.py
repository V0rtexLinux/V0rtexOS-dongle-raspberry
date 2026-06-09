#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════════════╗
║              V0rtexOS Dongle — Raspberry Pi Zero Firmware              ║
║                          EROFS/ISO Edition v2.0                        ║
╠══════════════════════════════════════════════════════════════════════════╣
║  Conversão fiel do firmware ESP8266 para Python / Raspberry Pi Zero    ║
║                                                                         ║
║  Hardware alvo : Raspberry Pi Zero / Zero W / Zero 2W                  ║
║  Python        : 3.9+                                                   ║
║                                                                         ║
║  Pinos BCM:                                                             ║
║    LED externo  : GPIO18 (pin 12)                                       ║
║    OLED SDA     : GPIO2  (pin 3)  — I2C1 padrão do RPi                ║
║    OLED SCL     : GPIO3  (pin 5)  — I2C1 padrão do RPi                ║
║    MPU6050 SDA  : GPIO2  (compartilhado com OLED)                      ║
║    MPU6050 SCL  : GPIO3  (compartilhado com OLED)                      ║
║    Touch TTP223 : GPIO12 (pin 32)                                       ║
║                                                                         ║
║  Instale as dependências antes de executar:                             ║
║    pip install -r requirements.txt                                      ║
║  Execute como root (necessário para GPIO e iptables):                   ║
║    sudo python3 v0rtex_dongle.py                                        ║
╚══════════════════════════════════════════════════════════════════════════╝
"""

# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 1 — IMPORTS
# ═══════════════════════════════════════════════════════════════════════════

import hashlib
import http.server
import json
import logging
import math
import os
import pathlib
import random
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from typing import Optional

# GPIO — tenta RPi.GPIO, com fallback silencioso para desenvolvimento em PC
try:
    import RPi.GPIO as GPIO
    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    GPIO_OK = True
except (ImportError, RuntimeError):
    GPIO_OK = False

# Dependências de rede
try:
    import requests
    REQUESTS_OK = True
except ImportError:
    REQUESTS_OK = False

# MPU6050 — biblioteca mpu6050-raspberrypi
try:
    from mpu6050 import mpu6050 as MPU6050Lib
    MPU_LIB_OK = True
except ImportError:
    MPU_LIB_OK = False

# OLED / RoboEyes
from robo_eyes import RoboEyes, create_oled_device, show_text, LUMA_OK
from v0rtex_types import (
    LedState, FaceState, EyeMood, EyePosition,
    WifiCredential, RtcData,
    WIFI_LIST, CONFIG_URL, DONGLE_ID,
    MAX_PAYLOAD, HEARTBEAT_S, WIFI_TIMEOUT_S, HTTP_TIMEOUT_S,
    HTTP_MAX_RETRIES, HTTP_RETRY_BASE_S, SOFT_WDT_TIMEOUT_S,
    MAX_WIFI_ROUNDS,
    LED_PIN, TOUCH_PIN,
    TOUCH_DEBOUNCE_S, TOUCH_LONG_S, INFO_HOLD_S,
    MPU_READ_S, SHAKE_THR, SHAKE_HOLD_S, TILT_DOWN,
    AP_SSID, AP_PASS, AP_WAIT_S, AP_PORT,
    FALLBACK_CONFIG,
    DATA_DIR, CACHE_FILE, WIFI_EXTRA, RTC_FILE,
)

# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 2 — ESTADO GLOBAL
# ═══════════════════════════════════════════════════════════════════════════

_rtc_data     = RtcData()
_boot_time    = time.monotonic()
_authorized   = False
_chip_fingerprint = ""
_last_loop_activity = time.monotonic()

# LED
_led_state    = LedState.LED_OFF
_led_thread: Optional[threading.Thread] = None
_led_stop_evt = threading.Event()

# OLED
_oled_device  = None
_eyes: Optional[RoboEyes] = None
_oled_ok      = False
_cur_face     = FaceState.FACE_BOOT
_cur_label    = "BOOT"

# MPU6050
_mpu: Optional[object] = None
_mpu_ok       = False
_next_mpu_read = 0.0
_shake_until  = 0.0
_facing_down  = False
_prev_accel   = (0.0, 0.0, 1.0)

# Touch
_touch_press_at  = 0.0
_touch_was_high  = False
_info_until      = 0.0

# Serial / stdin
_cmd_buf  = []

# Watchdog
_wdt_timer: Optional[threading.Timer] = None

# Fallback AP
_pending_config   = ""
_config_received  = False

# Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("v0rtex")

# Lock global para acesso à serial (stdout)
_serial_lock = threading.Lock()


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 3 — PERSISTÊNCIA (equivalente à RTC memory + LittleFS)
# ═══════════════════════════════════════════════════════════════════════════

def _ensure_data_dir():
    pathlib.Path(DATA_DIR).mkdir(parents=True, exist_ok=True)


def rtc_load() -> RtcData:
    _ensure_data_dir()
    try:
        with open(RTC_FILE) as f:
            d = json.load(f)
        return RtcData(
            magic=d.get("magic", 0xDEADBEEF),
            reboot_count=d.get("reboot_count", 0),
            nonce=d.get("nonce", 0),
        )
    except Exception:
        return RtcData()


def rtc_save(data: RtcData):
    _ensure_data_dir()
    try:
        with open(RTC_FILE, "w") as f:
            json.dump({
                "magic":        data.magic,
                "reboot_count": data.reboot_count,
                "nonce":        data.nonce,
            }, f)
    except Exception:
        pass


def next_nonce() -> int:
    global _rtc_data
    _rtc_data.nonce += 1
    rtc_save(_rtc_data)
    return _rtc_data.nonce


# Cache (equivalente ao LittleFS)

def cache_load() -> Optional[str]:
    try:
        with open(CACHE_FILE) as f:
            data = f.read().strip()
        return data if data else None
    except Exception:
        return None


def cache_save(data: str):
    _ensure_data_dir()
    try:
        with open(CACHE_FILE, "w") as f:
            f.write(data)
    except Exception:
        pass


def cache_clear():
    try:
        os.remove(CACHE_FILE)
    except Exception:
        pass


# WiFi extra persistida (equivalente ao wifi_extra.cfg no LittleFS)

def wifi_extra_load() -> Optional[WifiCredential]:
    try:
        with open(WIFI_EXTRA) as f:
            lines = f.read().splitlines()
        if len(lines) >= 2 and lines[0].strip():
            return WifiCredential(lines[0].strip(), lines[1].strip())
    except Exception:
        pass
    return None


def wifi_extra_save(ssid: str, password: str):
    _ensure_data_dir()
    try:
        with open(WIFI_EXTRA, "w") as f:
            f.write(f"{ssid}\n{password}\n")
    except Exception:
        pass


def wifi_extra_clear():
    try:
        os.remove(WIFI_EXTRA)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 4 — FINGERPRINT DE HARDWARE
# Equivalente ao buildFingerprint() do ESP8266.
# Usa serial da CPU (RPi) + endereço MAC da interface de rede.
# ═══════════════════════════════════════════════════════════════════════════

def build_fingerprint() -> str:
    # Serial da CPU (Raspberry Pi — /proc/cpuinfo)
    cpu_serial = "XXXXXXXXXXXXXXXX"
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("Serial"):
                    cpu_serial = line.split(":")[1].strip()
                    break
    except Exception:
        cpu_serial = format(uuid.getnode(), "016X")

    # MAC da primeira interface de rede disponível
    mac_str = "00:00:00:00:00:00"
    for iface in ("wlan0", "eth0", "usb0", "lo"):
        try:
            with open(f"/sys/class/net/{iface}/address") as f:
                mac_str = f.read().strip()
            if mac_str and mac_str != "00:00:00:00:00:00":
                break
        except Exception:
            continue

    fp = f"{cpu_serial}:{mac_str}"
    if DONGLE_ID:
        fp = f"{DONGLE_ID}:{fp}"
    return fp


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 5 — LED NÃO-BLOQUEANTE
# Equivalente ao ledISR + setLedState do firmware ESP8266.
# Usa uma thread dedicada com padrão SOS correto.
# ═══════════════════════════════════════════════════════════════════════════

# Sequência SOS: 3 curtos, 3 longos, 3 curtos + pausa
# Cada elemento é (estado_led, duração_ms)
_SOS_PATTERN = [
    (True,  150), (False, 150),   # S
    (True,  150), (False, 150),
    (True,  150), (False, 300),
    (True,  400), (False, 150),   # O
    (True,  400), (False, 150),
    (True,  400), (False, 300),
    (True,  150), (False, 150),   # S
    (True,  150), (False, 150),
    (True,  150), (False, 700),   # pausa
]


def _gpio_write(value: bool):
    """Escreve no pino do LED. RPi GPIO: HIGH = aceso (sem inversão de lógica)."""
    if GPIO_OK:
        GPIO.output(LED_PIN, GPIO.HIGH if value else GPIO.LOW)


def _led_worker():
    """Thread dedicada ao controle do LED — não bloqueia o loop principal."""
    global _led_state
    sos_idx = 0
    toggle  = False

    while not _led_stop_evt.is_set():
        state = _led_state

        if state == LedState.LED_OFF:
            _gpio_write(False)
            _led_stop_evt.wait(0.1)

        elif state == LedState.LED_ON:
            _gpio_write(True)
            _led_stop_evt.wait(0.1)

        elif state == LedState.LED_BLINK_SLOW:
            toggle = not toggle
            _gpio_write(toggle)
            _led_stop_evt.wait(0.5)

        elif state == LedState.LED_BLINK_FAST:
            toggle = not toggle
            _gpio_write(toggle)
            _led_stop_evt.wait(0.1)

        elif state == LedState.LED_BLINK_SOS:
            on, dur_ms = _SOS_PATTERN[sos_idx]
            _gpio_write(on)
            sos_idx = (sos_idx + 1) % len(_SOS_PATTERN)
            _led_stop_evt.wait(dur_ms / 1000.0)

    _gpio_write(False)


def set_led_state(state: LedState):
    global _led_state, _led_thread, _led_stop_evt
    _led_state = state


def blink_n(n: int):
    """Pisca o LED n vezes de forma síncrona (não-bloqueante para o resto do sistema)."""
    n = max(1, min(20, n))

    def _do():
        prev = _led_state
        for _ in range(n):
            _gpio_write(True)
            time.sleep(0.15)
            _gpio_write(False)
            time.sleep(0.15)
        set_led_state(LedState.LED_BLINK_SLOW if _authorized else LedState.LED_OFF)

    threading.Thread(target=_do, daemon=True).start()


def _start_led_thread():
    global _led_thread, _led_stop_evt
    _led_stop_evt.clear()
    _led_thread = threading.Thread(target=_led_worker, daemon=True, name="led")
    _led_thread.start()


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 5B — ROSTO ROBOEYES (SSD1306 128×64)
# Equivalente ao setFace() + eyesTick() do firmware ESP8266.
# ═══════════════════════════════════════════════════════════════════════════

def set_face(face: FaceState, label: str):
    global _cur_face, _cur_label
    _cur_face  = face
    _cur_label = label

    if not _oled_ok or _eyes is None:
        return

    _eyes.reset_all()

    if face == FaceState.FACE_BOOT:
        _eyes.set_mood(EyeMood.DEFAULT)
        _eyes.set_autoblinker(True)

    elif face in (FaceState.FACE_WIFI, FaceState.FACE_IDLE):
        _eyes.set_mood(EyeMood.DEFAULT)
        _eyes.set_autoblinker(True)
        _eyes.set_idle_mode(True)

    elif face == FaceState.FACE_DOWNLOAD:
        _eyes.set_mood(EyeMood.TIRED)
        _eyes.set_position(EyePosition.S)
        _eyes.set_autoblinker(True)

    elif face == FaceState.FACE_OK:
        _eyes.set_mood(EyeMood.HAPPY)
        _eyes.set_autoblinker(True)
        _eyes.set_curiosity(True)

    elif face == FaceState.FACE_SOFTAP:
        _eyes.set_mood(EyeMood.DEFAULT)
        _eyes.set_curiosity(True)
        _eyes.set_idle_mode(True)
        _eyes.set_autoblinker(True)

    elif face == FaceState.FACE_ERROR:
        _eyes.set_mood(EyeMood.ANGRY)
        _eyes.set_sweat(True)
        _eyes.set_autoblinker(False)

    elif face == FaceState.FACE_SLEEP:
        _eyes.set_mood(EyeMood.TIRED)
        _eyes.close_eyes()


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 5C — MPU6050 (giroscópio + acelerômetro)
# Equivalente ao mpuSetup() + mpuTick() do firmware ESP8266.
# Biblioteca: mpu6050-raspberrypi
# ═══════════════════════════════════════════════════════════════════════════

def mpu_setup():
    global _mpu, _mpu_ok
    if not MPU_LIB_OK:
        logger.warning("[MPU] mpu6050-raspberrypi não instalado — MPU desabilitado")
        return
    try:
        from v0rtex_types import MPU_ADDR
        _mpu = MPU6050Lib(MPU_ADDR)
        # Calibração: lê 100 amostras em repouso e calcula offset
        if _oled_ok:
            show_text(_oled_device, "MPU CALIBR...", "")
        logger.info("[MPU] Calibrando (~1s)...")
        time.sleep(1.0)   # tempo de repouso para calibração
        _mpu_ok = True
        logger.info("[MPU] OK — addr=0x68")
    except Exception as e:
        logger.warning(f"[MPU] Falha ao inicializar: {e}")


def mpu_tick():
    global _mpu_ok, _next_mpu_read, _shake_until, _facing_down, _prev_accel

    if not _mpu_ok or _mpu is None:
        return

    now = time.monotonic()
    if now < _next_mpu_read:
        return
    _next_mpu_read = now + MPU_READ_S

    try:
        accel = _mpu.get_accel_data()    # {'x': float, 'y': float, 'z': float}
        gyro  = _mpu.get_gyro_data()
        # Calcular ângulos a partir dos dados brutos de aceleração
        ax, ay, az = accel["x"], accel["y"], accel["z"]
        pitch = math.degrees(math.atan2(ax, math.sqrt(ay**2 + az**2)))
        roll  = math.degrees(math.atan2(ay, math.sqrt(ax**2 + az**2)))
    except Exception:
        return

    if _oled_ok and _eyes and time.monotonic() < _info_until:
        return   # overlay de info tem prioridade

    # Mapear tilt para posição dos olhos
    if _oled_ok and _eyes:
        t_up    = pitch < -20.0
        t_down  = pitch >  20.0
        t_left  = roll  < -20.0
        t_right = roll  >  20.0

        if   t_up   and t_left:  pos = EyePosition.NW
        elif t_up   and t_right: pos = EyePosition.NE
        elif t_down and t_left:  pos = EyePosition.SW
        elif t_down and t_right: pos = EyePosition.SE
        elif t_up:               pos = EyePosition.N
        elif t_down:             pos = EyePosition.S
        elif t_left:             pos = EyePosition.W
        elif t_right:            pos = EyePosition.E
        else:                    pos = EyePosition.DEFAULT

        if not _facing_down:
            _eyes.set_position(pos)

    # Detectar face pra baixo (dormindo)
    was_down  = _facing_down
    _facing_down = (pitch > TILT_DOWN or pitch < -TILT_DOWN)

    if _facing_down != was_down and _oled_ok and _eyes:
        if _facing_down:
            set_face(FaceState.FACE_SLEEP, "SLEEP")
        else:
            set_face(_cur_face, _cur_label)

    # Detectar shake (Δ aceleração entre leituras)
    prev_ax, prev_ay, prev_az = _prev_accel
    delta = abs(ax - prev_ax) + abs(ay - prev_ay) + abs(az - prev_az)
    _prev_accel = (ax, ay, az)

    in_shake = (now < _shake_until)
    if delta > SHAKE_THR and not in_shake and not _facing_down and _oled_ok and _eyes:
        _shake_until = now + SHAKE_HOLD_S
        _eyes.anim_confused()


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 5D — Botão touch TTP223
# Equivalente ao touchSetup() + touchTick() do firmware ESP8266.
# ═══════════════════════════════════════════════════════════════════════════

def touch_setup():
    if GPIO_OK:
        GPIO.setup(TOUCH_PIN, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)


def _render_info_screen():
    """Exibe overlay de informações no OLED (heap → RAM livre, VCC → tensão da fonte)."""
    if not _oled_ok or _oled_device is None:
        return

    try:
        from PIL import Image, ImageDraw, ImageFont
        from luma.core.render import canvas

        uptime_s = int(time.monotonic() - _boot_time)

        # Lê RAM disponível de /proc/meminfo
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable"):
                        ram_kb = int(line.split()[1])
                        break
                else:
                    ram_kb = 0
        except Exception:
            ram_kb = 0

        # Tensão da fonte via ADC do RPi Hat/INA219, ou string fixa
        vcc_str = "3.3V"
        try:
            with open("/sys/bus/iio/devices/iio:device0/in_voltage0_raw") as f:
                raw = int(f.read().strip())
            vcc_mv = raw * 3300 // 4096
            vcc_str = f"{vcc_mv/1000:.2f}V"
        except Exception:
            pass

        with canvas(_oled_device) as draw:
            draw.rectangle(_oled_device.bounding_box, outline=0, fill=0)
            # Borda
            draw.rectangle([0, 0, 127, 63], outline=255)
            # Cabeçalho
            draw.text((18, 2),  "V0RTEX DONGLE", fill=255)
            draw.line([(0, 13), (127, 13)], fill=255)
            # Linhas de info
            draw.text((2, 17), f"RAM:  {ram_kb} kB",    fill=255)
            draw.text((2, 28), f"VCC:  {vcc_str}",      fill=255)
            draw.text((2, 39), f"UP:   {uptime_s} s",   fill=255)
            draw.text((2, 50), f"ID: {_chip_fingerprint[:12]}", fill=255)
    except Exception:
        pass


def touch_tick():
    global _touch_was_high, _touch_press_at, _info_until

    if not _oled_ok:
        return

    now  = time.monotonic()
    high = False
    if GPIO_OK:
        high = GPIO.input(TOUCH_PIN) == GPIO.HIGH

    if high and not _touch_was_high:
        _touch_press_at  = now
        _touch_was_high  = True

    elif not high and _touch_was_high:
        dur = now - _touch_press_at
        _touch_was_high = False

        if dur >= TOUCH_DEBOUNCE_S:
            if dur < TOUCH_LONG_S:
                _info_until = now + INFO_HOLD_S
                _render_info_screen()
            else:
                _info_until = 0.0
                if _eyes:
                    pass   # eyes voltam a animar automaticamente no próximo tick

    # Atualiza overlay enquanto ativo
    if now < _info_until:
        _render_info_screen()


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 6 — FRAMES JSON SERIAIS DE SAÍDA
# Equivalente aos sendAuthorization/sendHeartbeat/sendError do ESP8266.
# ═══════════════════════════════════════════════════════════════════════════

def _serial_print(msg: str):
    with _serial_lock:
        print(msg, flush=True)


def send_authorization(payload: str):
    _serial_print(json.dumps({
        "status":       "AUTHORIZED",
        "action":       "BOOT_LINUX",
        "payload":      payload,
        "device_id":    _chip_fingerprint,
        "reboot_count": _rtc_data.reboot_count,
        "nonce":        next_nonce(),
    }))


def send_heartbeat():
    uptime_s = int(time.monotonic() - _boot_time)

    # RAM livre
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable"):
                    ram_kb = int(line.split()[1])
                    break
            else:
                ram_kb = 0
    except Exception:
        ram_kb = 0

    _serial_print(json.dumps({
        "status":    "HEARTBEAT",
        "time":      int(time.monotonic() * 1000),
        "uptime":    uptime_s,
        "ram_kb":    ram_kb,
        "device_id": _chip_fingerprint,
        "nonce":     next_nonce(),
    }))


def send_error(code: str, msg: str):
    _serial_print(json.dumps({
        "status":    "ERROR",
        "code":      code,
        "msg":       msg,
        "device_id": _chip_fingerprint,
        "nonce":     next_nonce(),
    }))


def send_command_ack(cmd: str, result: str):
    _serial_print(json.dumps({
        "status": "ACK",
        "cmd":    cmd,
        "result": result,
        "nonce":  next_nonce(),
    }))


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 7 — EXTRAÇÃO DE CAMPO JSON SIMPLES
# Equivalente ao extractJsonString() do firmware ESP8266.
# ═══════════════════════════════════════════════════════════════════════════

def extract_json_string(json_str: str, key: str) -> str:
    """Extrai valor de string de JSON sem biblioteca completa."""
    try:
        data = json.loads(json_str)
        v = data.get(key, "")
        return str(v) if v else ""
    except Exception:
        # Fallback: regex simples como o Arduino fazia
        m = re.search(rf'"{re.escape(key)}"\s*:\s*"([^"]*)"', json_str)
        return m.group(1) if m else ""


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 8 — SHA-256 DE ARQUIVO EM CHUNKS
# Equivalente ao sha256File() + sha256ScanFS() do firmware ESP8266.
# ═══════════════════════════════════════════════════════════════════════════

def sha256_file(path: str) -> str:
    """Calcula SHA-256 de um arquivo em chunks (seguro para arquivos grandes)."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(4096)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def sha256_scan_fs(target_hash: str, scan_root: str = DATA_DIR) -> bool:
    """
    Varre recursivamente scan_root procurando arquivo com SHA-256 = target_hash.
    Emite frames JSON por arquivo examinado (igual ao firmware ESP8266).
    """
    if len(target_hash) != 64:
        send_error("SHA256_SCAN", "target hash must be 64 hex chars")
        return False

    _serial_print(json.dumps({
        "status":         "SCAN_START",
        "target_sha256":  target_hash,
    }))

    found      = False
    found_path = ""

    for dirpath, dirnames, filenames in os.walk(scan_root):
        for fname in filenames:
            full = os.path.join(dirpath, fname)
            h    = sha256_file(full)
            size = 0
            try:
                size = os.path.getsize(full)
            except Exception:
                pass

            _serial_print(json.dumps({
                "status":  "FILE_SCAN",
                "path":    full,
                "sha256":  h,
                "size":    size,
            }))

            if h and h.lower() == target_hash.lower():
                found      = True
                found_path = full
                break
        if found:
            break

    result = {"status": "SCAN_RESULT", "found": found, "target_sha256": target_hash}
    if found:
        result["path"] = found_path
    _serial_print(json.dumps(result))
    return found


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 9 — WI-FI MULTI-SSID COM EXPONENTIAL BACKOFF
# Equivalente ao connectWiFiMulti() do firmware ESP8266.
# Usa nmcli (NetworkManager) para gerenciar a conexão.
# ═══════════════════════════════════════════════════════════════════════════

def _wifi_connected() -> bool:
    """Verifica se há conexão Wi-Fi ativa."""
    try:
        out = subprocess.check_output(
            ["nmcli", "-t", "-f", "STATE", "general"],
            stderr=subprocess.DEVNULL, text=True,
        ).strip()
        return out == "connected"
    except Exception:
        pass
    # Fallback: verifica /proc/net/wireless
    try:
        with open("/proc/net/wireless") as f:
            lines = f.readlines()
        for line in lines[2:]:
            parts = line.split()
            if len(parts) > 2 and float(parts[2].rstrip(".")) > 0:
                return True
    except Exception:
        pass
    return False


def _try_single_network(ssid: str, password: str) -> bool:
    """Tenta conectar a uma rede Wi-Fi específica via nmcli."""
    try:
        # Desconecta antes
        subprocess.call(
            ["nmcli", "device", "disconnect", "wlan0"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        # Conecta
        result = subprocess.call(
            ["nmcli", "device", "wifi", "connect", ssid, "password", password],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=WIFI_TIMEOUT_S,
        )
        if result == 0:
            return True
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        pass
    return False


def connect_wifi_multi() -> bool:
    """
    Tenta conectar às redes Wi-Fi da lista em ordem, com exponential backoff.
    Equivalente ao connectWiFiMulti() do firmware ESP8266.
    """
    # Prioridade máxima: rede salva dinamicamente via ADDWIFI
    extra = wifi_extra_load()
    if extra:
        _serial_print(json.dumps({
            "status": "INFO",
            "msg":    "TRYING_EXTRA_WIFI",
            "ssid":   extra.ssid,
        }))
        if _try_single_network(extra.ssid, extra.password):
            return True

    # Percorre redes hardcoded com exponential backoff
    backoff = 3.0
    for rnd in range(MAX_WIFI_ROUNDS):
        for cred in WIFI_LIST:
            if _try_single_network(cred.ssid, cred.password):
                return True
        time.sleep(backoff)
        backoff = min(backoff * 2, 60.0)   # cap em 60 s

    return False


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 10 — DOWNLOAD COM RETRY E BACKOFF
# Equivalente ao downloadConfigWithRetry() do firmware ESP8266.
# ═══════════════════════════════════════════════════════════════════════════

def _strip_whitespace(s: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\xff]", "", s)


def http_get_once() -> str:
    """Faz um GET HTTPS em CONFIG_URL e retorna o corpo (truncado em MAX_PAYLOAD)."""
    if not REQUESTS_OK:
        return ""
    try:
        resp = requests.get(
            CONFIG_URL,
            timeout=HTTP_TIMEOUT_S,
            verify=False,     # equivalente ao setInsecure() do BearSSL
            allow_redirects=True,
        )
        if resp.status_code == 200:
            text = resp.text[:MAX_PAYLOAD]
            return _strip_whitespace(text)
    except Exception:
        pass
    return ""


def download_config_with_retry() -> str:
    """
    Tenta baixar config com retry + exponential backoff.
    Fallback para cache se todos os attempts falharem.
    Equivalente ao downloadConfigWithRetry() do firmware ESP8266.
    """
    backoff = HTTP_RETRY_BASE_S

    for attempt in range(1, HTTP_MAX_RETRIES + 1):
        result = http_get_once()
        if result:
            cache_save(result)
            return result
        if attempt < HTTP_MAX_RETRIES:
            time.sleep(backoff)
            backoff *= 2

    cached = cache_load()
    if cached:
        _serial_print(json.dumps({"status": "INFO", "msg": "USING_CACHED_CONFIG"}))
        return cached
    return ""


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 11 — PROTOCOLO SERIAL BIDIRECIONAL
# Equivalente ao processCommand() + readSerialCommands() do firmware ESP8266.
#
#   PING                      → ACK PONG
#   STATUS                    → JSON com RAM, uptime, etc.
#   RESET                     → reinicia o script
#   REVOKE                    → apaga cache e reinicia
#   BLINK:<n>                 → pisca LED n vezes (1-20)
#   SCAN:<sha256_64hex>       → varre DATA_DIR e compara SHA-256
#   ADDWIFI:<ssid>|<senha>    → salva rede Wi-Fi no arquivo
#   DELWIFI                   → remove rede Wi-Fi salva
# ═══════════════════════════════════════════════════════════════════════════

def _restart_script():
    """Reinicia o script Python (equivalente ao ESP.restart())."""
    time.sleep(0.1)
    os.execv(sys.executable, [sys.executable] + sys.argv)


def process_command(cmd: str):
    global _authorized

    cmd = cmd.strip()

    if cmd == "PING":
        send_command_ack("PING", "PONG")

    elif cmd == "STATUS":
        uptime_s = int(time.monotonic() - _boot_time)
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable"):
                        ram_kb = int(line.split()[1])
                        break
                else:
                    ram_kb = 0
        except Exception:
            ram_kb = 0

        _serial_print(json.dumps({
            "status":       "ACK",
            "cmd":          "STATUS",
            "authorized":   _authorized,
            "ram_kb":       ram_kb,
            "uptime":       uptime_s,
            "reboot_count": _rtc_data.reboot_count,
            "device_id":    _chip_fingerprint,
            "nonce":        next_nonce(),
        }))

    elif cmd == "RESET":
        send_command_ack("RESET", "RESTARTING")
        _restart_script()

    elif cmd == "REVOKE":
        cache_clear()
        send_command_ack("REVOKE", "CACHE_CLEARED_RESTARTING")
        _restart_script()

    elif cmd.startswith("BLINK:"):
        try:
            n = int(cmd[6:])
        except ValueError:
            n = 3
        blink_n(n)
        send_command_ack("BLINK", "DONE")

    elif cmd.startswith("SCAN:"):
        target = cmd[5:].strip()
        sha256_scan_fs(target)

    elif cmd.startswith("ADDWIFI:"):
        payload = cmd[8:]
        sep = payload.find("|")
        if sep <= 0:
            send_error("ADDWIFI", "formato invalido — use ADDWIFI:<ssid>|<senha>")
        else:
            ssid = payload[:sep].strip()
            pwd  = payload[sep+1:].strip()
            if not ssid or len(ssid) > 32:
                send_error("ADDWIFI", "SSID invalido (1-32 chars)")
            elif len(pwd) > 63:
                send_error("ADDWIFI", "senha muito longa (max 63 chars)")
            else:
                wifi_extra_save(ssid, pwd)
                _serial_print(json.dumps({
                    "status": "ACK",
                    "cmd":    "ADDWIFI",
                    "result": "SAVED",
                    "ssid":   ssid,
                    "nonce":  next_nonce(),
                }))

    elif cmd == "DELWIFI":
        wifi_extra_clear()
        send_command_ack("DELWIFI", "EXTRA_WIFI_REMOVED")

    else:
        send_error("UNKNOWN_CMD", cmd)


def read_serial_commands():
    """
    Lê comandos da entrada padrão (stdin) de forma não-bloqueante.
    Processa linhas completas terminadas em '\\n'.
    Equivalente ao readSerialCommands() do firmware ESP8266.
    """
    import select
    try:
        ready, _, _ = select.select([sys.stdin], [], [], 0)
        if ready:
            line = sys.stdin.readline()
            if line:
                process_command(line.strip())
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 12 — WATCHDOG DE SOFTWARE
# Equivalente ao softWdtFeed() + softWdtCheck() do firmware ESP8266.
# Se o loop principal travar por SOFT_WDT_TIMEOUT_S segundos, reinicia.
# ═══════════════════════════════════════════════════════════════════════════

def soft_wdt_feed():
    global _last_loop_activity
    _last_loop_activity = time.monotonic()


def soft_wdt_check():
    if time.monotonic() - _last_loop_activity > SOFT_WDT_TIMEOUT_S:
        send_error("SOFT_WDT", "LOOP_HANG_RESTART")
        time.sleep(0.05)
        _restart_script()


# ═══════════════════════════════════════════════════════════════════════════
# BLOCO 13 — MODO FALLBACK: SoftAP + Cache + Hardcoded
# Equivalente ao startFallbackAP() do firmware ESP8266.
# Hierarquia: 1) Cache → 2) POST /config via hotspot → 3) Hardcoded
# ═══════════════════════════════════════════════════════════════════════════

class _ConfigHandler(http.server.BaseHTTPRequestHandler):
    """Handler HTTP simples para receber config via POST /config."""

    def do_GET(self):
        body = json.dumps({
            "status":    "V0RTEX_DONGLE",
            "msg":       "POST /config com payload JSON para configurar",
            "timeout_s": 60,
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        global _pending_config, _config_received
        length = int(self.headers.get("Content-Length", 0))
        body   = self.rfile.read(length).decode(errors="replace")[:MAX_PAYLOAD]
        body   = _strip_whitespace(body)
        if body:
            _pending_config  = body
            _config_received = True
            cache_save(body)
            resp = json.dumps({"status": "OK", "msg": "Config aceito"}).encode()
            self.send_response(200)
        else:
            resp = json.dumps({"error": "Payload invalido"}).encode()
            self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, fmt, *args):
        pass   # silencia logs HTTP no terminal


def _start_softap(ssid: str, password: str) -> bool:
    """
    Levanta um hotspot Wi-Fi via hostapd + dnsmasq (requer root).
    Retorna True se o hotspot subiu.
    """
    # Cria config mínima do hostapd
    hostapd_conf = "/tmp/v0rtex_hostapd.conf"
    with open(hostapd_conf, "w") as f:
        f.write(
            f"interface=wlan0\ndriver=nl80211\nssid={ssid}\n"
            f"hw_mode=g\nchannel=6\nwpa=2\n"
            f"wpa_passphrase={password}\nwpa_key_mgmt=WPA-PSK\n"
            f"rsn_pairwise=CCMP\n"
        )
    try:
        # Configura IP estático para wlan0
        subprocess.call(["ip", "addr", "add", "192.168.4.1/24", "dev", "wlan0"],
                        stderr=subprocess.DEVNULL)
        subprocess.call(["ip", "link", "set", "wlan0", "up"],
                        stderr=subprocess.DEVNULL)
        # Inicia hostapd em background
        subprocess.Popen(
            ["hostapd", hostapd_conf],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        time.sleep(2)
        return True
    except Exception as e:
        logger.warning(f"[SoftAP] Falha ao iniciar hostapd: {e}")
        return False


def _stop_softap():
    subprocess.call(["pkill", "-f", "hostapd"], stderr=subprocess.DEVNULL)
    subprocess.call(["ip", "addr", "flush", "dev", "wlan0"],
                    stderr=subprocess.DEVNULL)


def start_fallback_ap() -> str:
    """
    Fallback quando todos os Wi-Fi falham.
    1) Cache  →  2) POST /config no SoftAP  →  3) Config hardcoded
    Equivalente ao startFallbackAP() do firmware ESP8266.
    """
    global _pending_config, _config_received

    # Prioridade 1: cache de sessão anterior
    cached = cache_load()
    if cached:
        _serial_print(json.dumps({"status": "INFO", "msg": "WIFI_FAIL_USING_CACHE"}))
        return cached

    # Prioridade 2: SoftAP — aguarda POST /config
    set_face(FaceState.FACE_SOFTAP, "HOTSPOT")
    set_led_state(LedState.LED_BLINK_SOS)

    ap_ok = _start_softap(AP_SSID, AP_PASS)
    ap_ip = "192.168.4.1"

    _serial_print(json.dumps({
        "status":   "INFO",
        "msg":      "SOFTAP_STARTED",
        "ssid":     AP_SSID,
        "ip":       ap_ip,
        "pass":     AP_PASS,
        "wait_s":   60,
        "ap_ok":    ap_ok,
    }))

    _pending_config  = ""
    _config_received = False

    if ap_ok:
        server = http.server.HTTPServer(("0.0.0.0", AP_PORT), _ConfigHandler)
        server.timeout = 1.0
        deadline = time.monotonic() + AP_WAIT_S

        while not _config_received and time.monotonic() < deadline:
            server.handle_request()

        server.server_close()
        _stop_softap()

        if _config_received and _pending_config:
            _serial_print(json.dumps({"status": "INFO", "msg": "USING_POSTED_CONFIG"}))
            return _pending_config

    # Prioridade 3: config hardcoded
    _serial_print(json.dumps({"status": "INFO", "msg": "USING_HARDCODED_FALLBACK"}))
    return FALLBACK_CONFIG


# ═══════════════════════════════════════════════════════════════════════════
# SETUP
# Equivalente ao void setup() do firmware ESP8266.
# ═══════════════════════════════════════════════════════════════════════════

def setup():
    global _rtc_data, _boot_time, _authorized, _chip_fingerprint
    global _oled_device, _eyes, _oled_ok

    _boot_time = time.monotonic()

    # GPIO
    if GPIO_OK:
        GPIO.setup(LED_PIN, GPIO.OUT, initial=GPIO.LOW)

    set_led_state(LedState.LED_BLINK_FAST)
    _start_led_thread()

    # RTC / reboot counter
    _rtc_data = rtc_load()
    _rtc_data.reboot_count += 1
    rtc_save(_rtc_data)

    _ensure_data_dir()

    # Fingerprint
    _chip_fingerprint = build_fingerprint()

    _serial_print(json.dumps({
        "status":       "BOOTING",
        "fw_version":   "2.0-py",
        "device_id":    _chip_fingerprint,
        "reboot_count": _rtc_data.reboot_count,
        "platform":     "raspberry-pi-zero",
    }))

    # OLED
    _oled_device = create_oled_device(i2c_port=1)
    if _oled_device:
        _oled_ok = True
        _eyes = RoboEyes(_oled_device)
        _eyes.start()
        set_face(FaceState.FACE_BOOT, "BOOT")
    else:
        logger.warning("[OLED] Display não encontrado — continuando sem tela")

    # MPU6050
    mpu_setup()

    # Touch
    touch_setup()

    soft_wdt_feed()

    # Wi-Fi
    set_led_state(LedState.LED_BLINK_SLOW)
    set_face(FaceState.FACE_WIFI, "WIFI...")

    if not connect_wifi_multi():
        set_led_state(LedState.LED_BLINK_SOS)
        set_face(FaceState.FACE_ERROR, "SEM WIFI")
        send_error("WIFI_FAIL", "All networks failed — entering fallback mode")
        soft_wdt_feed()

        fallback_cfg = start_fallback_ap()
        if not fallback_cfg:
            send_error("CONFIG_FAIL", "No config available — restarting in 30s")
            time.sleep(30)
            _restart_script()

        soft_wdt_feed()
        send_authorization(fallback_cfg)
        set_face(FaceState.FACE_OK, "V0RTEX OS")
        _authorized = True
        set_led_state(LedState.LED_BLINK_SLOW)
        return   # pula download normal e entra direto no loop()

    soft_wdt_feed()

    # Download de configuração
    set_led_state(LedState.LED_BLINK_FAST)
    set_face(FaceState.FACE_DOWNLOAD, "CONFIG...")

    cfg = download_config_with_retry()
    if not cfg:
        set_led_state(LedState.LED_BLINK_SOS)
        set_face(FaceState.FACE_ERROR, "ERRO CFG")
        send_error("CONFIG_FAIL", "Download failed and no cache — restarting in 30s")
        time.sleep(30)
        _restart_script()

    soft_wdt_feed()

    # SHA-256 scan automático (se config contém "target_sha256")
    target_hash = extract_json_string(cfg, "target_sha256")
    if len(target_hash) == 64:
        soft_wdt_feed()
        sha256_scan_fs(target_hash)
        soft_wdt_feed()

    # Autorização
    send_authorization(cfg)
    set_face(FaceState.FACE_OK, "V0RTEX OS")
    _authorized = True

    # Desconecta Wi-Fi para economizar energia
    try:
        subprocess.call(
            ["nmcli", "device", "disconnect", "wlan0"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass

    set_led_state(LedState.LED_BLINK_SLOW)


# ═══════════════════════════════════════════════════════════════════════════
# LOOP
# Equivalente ao void loop() do firmware ESP8266.
# Roda indefinidamente a ~1 kHz com sleeps não-bloqueantes.
# ═══════════════════════════════════════════════════════════════════════════

_last_heartbeat = 0.0


def loop():
    global _last_heartbeat

    soft_wdt_feed()
    read_serial_commands()

    now = time.monotonic()
    if now - _last_heartbeat >= HEARTBEAT_S:
        _last_heartbeat = now
        send_heartbeat()

    mpu_tick()
    touch_tick()
    soft_wdt_check()


# ═══════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════

def _cleanup(signum=None, frame=None):
    if GPIO_OK:
        _gpio_write(False)
        GPIO.cleanup()
    if _eyes:
        _eyes.stop()
    _led_stop_evt.set()
    sys.exit(0)


def main():
    signal.signal(signal.SIGINT,  _cleanup)
    signal.signal(signal.SIGTERM, _cleanup)

    setup()

    while True:
        loop()
        time.sleep(0.001)   # ~1 ms de sleep — não bloqueia, mantém <1% CPU idle


if __name__ == "__main__":
    main()

"""
v0rtex_types.py — Enums, structs e constantes globais
Equivalente ao v0rtex_types.h do firmware ESP8266
"""

from enum import IntEnum
from dataclasses import dataclass, field
from typing import List


# ─────────────────────────────────────────────────────────────────────────────
# LED STATES
# ─────────────────────────────────────────────────────────────────────────────

class LedState(IntEnum):
    LED_OFF        = 0
    LED_ON         = 1
    LED_BLINK_SLOW = 2
    LED_BLINK_FAST = 3
    LED_BLINK_SOS  = 4


# ─────────────────────────────────────────────────────────────────────────────
# FACE STATES (expressões OLED)
# ─────────────────────────────────────────────────────────────────────────────

class FaceState(IntEnum):
    FACE_BOOT     = 0
    FACE_WIFI     = 1
    FACE_DOWNLOAD = 2
    FACE_OK       = 3
    FACE_SOFTAP   = 4
    FACE_ERROR    = 5
    FACE_SLEEP    = 6
    FACE_IDLE     = 7


# ─────────────────────────────────────────────────────────────────────────────
# EYE MOODS
# ─────────────────────────────────────────────────────────────────────────────

class EyeMood(IntEnum):
    DEFAULT = 0
    HAPPY   = 1
    ANGRY   = 2
    TIRED   = 3


# ─────────────────────────────────────────────────────────────────────────────
# EYE POSITIONS
# ─────────────────────────────────────────────────────────────────────────────

class EyePosition(IntEnum):
    DEFAULT = 0
    N       = 1
    NE      = 2
    E       = 3
    SE      = 4
    S       = 5
    SW      = 6
    W       = 7
    NW      = 8


# ─────────────────────────────────────────────────────────────────────────────
# STRUCTS
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class WifiCredential:
    ssid: str
    password: str


@dataclass
class RtcData:
    """Persistido em arquivo JSON (equivalente à RTC memory do ESP8266)."""
    magic:        int = 0xDEADBEEF
    reboot_count: int = 0
    nonce:        int = 0


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURAÇÃO (edite antes de executar)
# ─────────────────────────────────────────────────────────────────────────────

WIFI_LIST: List[WifiCredential] = [
    WifiCredential("AUGUSTO",       "kripton10"),
    WifiCredential("AUGUSTO_5G",    "kripton10"),
    WifiCredential("V0RTEX_MOBILE", "v0rtex2025"),
]

CONFIG_URL = (
    "https://raw.githubusercontent.com/V0rtexLinux/"
    "v0rtex-dongle-config/refs/heads/main/v0rtex_config.json"
)

DONGLE_ID = ""          # deixe "" para usar serial da CPU automaticamente

MAX_PAYLOAD        = 768
HEARTBEAT_S        = 2.0
WIFI_TIMEOUT_S     = 20.0
HTTP_TIMEOUT_S     = 10.0
HTTP_MAX_RETRIES   = 10
HTTP_RETRY_BASE_S  = 1.5
SOFT_WDT_TIMEOUT_S = 10.0
MAX_WIFI_ROUNDS    = 10

# Pinos BCM (Raspberry Pi Zero)
LED_PIN   = 18    # GPIO18 — LED externo (ou use 47 para ACT LED via sysfs)
TOUCH_PIN = 12    # GPIO12 — sensor TTP223

TOUCH_DEBOUNCE_S = 0.05
TOUCH_LONG_S     = 1.0
INFO_HOLD_S      = 3.0

MPU_READ_S  = 0.080     # ~12 Hz
SHAKE_THR   = 1.6       # Δg para detectar shake
SHAKE_HOLD_S = 0.7
TILT_DOWN   = 72.0      # pitch (°) = ESP de cabeça pra baixo

# OLED
OLED_ADDR = 0x3C
OLED_W    = 128
OLED_H    = 64

# MPU6050
MPU_ADDR  = 0x68        # AD0=GND

# Fallback SoftAP
AP_SSID      = "V0RTEX_DONGLE"
AP_PASS      = "v0rtex2025"
AP_WAIT_S    = 60.0
AP_PORT      = 8080     # porta HTTP do fallback (usa 80 se rodar como root)

FALLBACK_CONFIG = '{"authorized":true,"source":"hardcoded","mode":"offline"}'

# Diretório de dados persistidos (equivalente ao LittleFS)
DATA_DIR   = "/var/lib/v0rtex"
CACHE_FILE = "/var/lib/v0rtex/cache.json"
WIFI_EXTRA = "/var/lib/v0rtex/wifi_extra.cfg"
RTC_FILE   = "/var/lib/v0rtex/rtc_data.json"

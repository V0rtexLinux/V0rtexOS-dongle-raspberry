# V0rtexOS Dongle — Raspberry Pi Zero Firmware

Conversão fiel do firmware ESP8266 (`v0rtex_dongle_esp8266_firmware.ino`) para
Python 3 compatível com Raspberry Pi Zero / Zero W / Zero 2W.

---

## Hardware

| Componente | Pino RPi (BCM) | Pino físico |
|---|---|---|
| LED externo (status) | GPIO18 | Pin 12 |
| OLED SSD1306 SDA | GPIO2 | Pin 3 (I2C1 SDA) |
| OLED SSD1306 SCL | GPIO3 | Pin 5 (I2C1 SCL) |
| MPU6050 SDA | GPIO2 | Pin 3 (compartilhado) |
| MPU6050 SCL | GPIO3 | Pin 5 (compartilhado) |
| Touch TTP223 | GPIO12 | Pin 32 |
| Alimentação (todos) | 3.3V | Pin 1 ou Pin 17 |
| GND (todos) | GND | Pin 6, 9, 14, 20, 25… |

> MPU6050: conectar AD0 ao GND → endereço I2C = 0x68

---

## Estrutura dos arquivos

```
dongle/
├── v0rtex_dongle.py   — firmware principal (equivale ao .ino)
├── v0rtex_types.py    — enums, structs e constantes (equivale ao v0rtex_types.h)
├── robo_eyes.py       — animação de olhos OLED (equivale à FluxGarage RoboEyes)
├── requirements.txt   — dependências Python
└── README.md
```

---

## Instalação

### 1 — Habilitar I2C no Raspberry Pi

```bash
sudo raspi-config
# Interface Options → I2C → Yes
sudo reboot
```

### 2 — Instalar dependências do sistema

```bash
sudo apt update
sudo apt install -y \
    python3-pip python3-dev \
    libjpeg-dev zlib1g-dev libfreetype6-dev \
    i2c-tools \
    hostapd dnsmasq \
    network-manager
```

### 3 — Instalar dependências Python

```bash
pip3 install -r requirements.txt
```

### 4 — Criar diretório de dados persistentes

```bash
sudo mkdir -p /var/lib/v0rtex
sudo chown $USER /var/lib/v0rtex
```

### 5 — Verificar I2C (opcional)

```bash
i2cdetect -y 1
# Deve aparecer 0x3C (OLED) e 0x68 (MPU6050)
```

---

## Execução

```bash
# Modo normal (requer root para GPIO e hostapd)
sudo python3 v0rtex_dongle.py

# Modo desenvolvimento em PC (sem hardware — GPIO e OLED são silenciados)
python3 v0rtex_dongle.py
```

---

## Protocolo Serial (entrada via stdin / UART)

Envie comandos terminados em `\n` pelo stdin ou por `/dev/ttyAMA0`:

| Comando | Resposta |
|---|---|
| `PING` | `{"status":"ACK","cmd":"PING","result":"PONG",...}` |
| `STATUS` | JSON com RAM, uptime, device_id, etc. |
| `RESET` | Reinicia o script Python |
| `REVOKE` | Apaga cache e reinicia |
| `BLINK:<n>` | Pisca LED n vezes (1–20) |
| `SCAN:<sha256>` | Varre DATA_DIR e compara SHA-256 de cada arquivo |
| `ADDWIFI:<ssid>\|<senha>` | Salva rede Wi-Fi com prioridade máxima |
| `DELWIFI` | Remove rede Wi-Fi salva |

---

## Mapeamento de funcionalidades ESP8266 → Python RPi

| ESP8266 | Python / RPi Zero |
|---|---|
| `LittleFS` | `/var/lib/v0rtex/` (filesystem normal) |
| `RTC memory` | `/var/lib/v0rtex/rtc_data.json` |
| `Ticker` ISR | `threading.Thread` com sleep loop |
| `millis()` | `time.monotonic() * 1000` |
| `ESP.restart()` | `os.execv(sys.executable, ...)` |
| `ESP.getFreeHeap()` | `/proc/meminfo` → MemAvailable |
| `ESP.getChipId()` | `/proc/cpuinfo` → Serial |
| `WiFi.macAddress()` | `/sys/class/net/wlan0/address` |
| `WiFi.begin()` | `nmcli device wifi connect` |
| `SoftAP + ESP8266WebServer` | `hostapd` + `http.server.HTTPServer` |
| `BearSSL SHA-256` | `hashlib.sha256()` |
| `Adafruit SSD1306` | `luma.oled` + `Pillow` |
| `FluxGarage RoboEyes` | `robo_eyes.py` (implementação própria) |
| `MPU6050_light` | `mpu6050-raspberrypi` |
| `Serial.println()` | `print()` → stdout |
| `LED_BUILTIN` (invertido) | GPIO18 (lógica direta) |

---

## Executar como serviço systemd

```ini
# /etc/systemd/system/v0rtex-dongle.service
[Unit]
Description=V0rtexOS Dongle
After=network.target

[Service]
ExecStart=/usr/bin/python3 /home/pi/v0rtexos-python/dongle/v0rtex_dongle.py
WorkingDirectory=/home/pi/v0rtexos-python/dongle
Restart=always
RestartSec=5
User=root

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable v0rtex-dongle
sudo systemctl start v0rtex-dongle
sudo journalctl -fu v0rtex-dongle
```

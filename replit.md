# V0rtexOS Dongle — Raspberry Pi Zero Firmware

Firmware Python para o dongle V0rtexOS rodando em Raspberry Pi Zero / Zero W / Zero 2W.
Conversão fiel do firmware ESP8266 Arduino original (`v0rtex_dongle_esp8266_firmware_1781035048859.ino`).

## Arquivos

```
v0rtex_dongle.py    — firmware principal (equivale ao .ino completo)
v0rtex_types.py     — enums, structs e constantes (equivale ao v0rtex_types.h)
robo_eyes.py        — animação de olhos OLED (equivale à FluxGarage RoboEyes)
requirements.txt    — dependências Python
README.md           — wiring, instalação e tabela de equivalências
v0rtex_dongle_esp8266_firmware_1781035048859.ino  — firmware Arduino original (referência)
```

## Executar

```bash
# Instalar dependências (uma vez)
pip install -r requirements.txt

# Executar (requer root para GPIO e hostapd)
sudo python3 v0rtex_dongle.py
```

## Stack

- Python 3.9+, Raspberry Pi Zero / Zero W / Zero 2W
- GPIO: `RPi.GPIO`
- OLED SSD1306: `luma.oled` + `Pillow`
- MPU6050: `mpu6050-raspberrypi`
- HTTP: `requests`
- WiFi: `nmcli` (NetworkManager) via subprocess
- SoftAP fallback: `hostapd` + `http.server`

## Pinos BCM

| Componente | GPIO BCM |
|---|---|
| LED status externo | GPIO18 |
| OLED + MPU6050 SDA | GPIO2 (I2C1) |
| OLED + MPU6050 SCL | GPIO3 (I2C1) |
| Touch TTP223 | GPIO12 |

## Protocolo serial (stdin / UART)

`PING` · `STATUS` · `RESET` · `REVOKE` · `BLINK:<n>` · `SCAN:<sha256>` · `ADDWIFI:<ssid>|<pass>` · `DELWIFI`

## User preferences

_Populate as you build._

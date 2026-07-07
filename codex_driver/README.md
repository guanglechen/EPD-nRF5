# Codex EPD-nRF5 Driver

Local BLE control helpers for the 4.2 inch EPD-nRF5 tag used from Codex.

Detected device:

- BLE name: `NRF_EPD_8265`
- MCU/firmware family: `EPD-nRF5`
- Screen: 4.2 inch black/white E-Ink
- Resolution: `400x300`
- Driver model: `4`, `SSD1619_420_BW`
- App version seen locally: `0x20`
- EPD BLE service: `62750001-d828-918d-fb46-b6c11c675aec`
- EPD write characteristic: `62750002-d828-918d-fb46-b6c11c675aec`

The tag is black/white only. Do not use the BWR model IDs for this specific device.

## Setup

```bash
cd /Users/chenguangyue/Documents/code/tool/EPD-nRF5
/opt/homebrew/bin/python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r codex_driver/requirements.txt
```

## Basic Commands

Scan for nearby tags:

```bash
python codex_driver/epd_nrf5_cli.py --timeout 20 scan
```

Read firmware version and current config:

```bash
python codex_driver/epd_nrf5_cli.py --timeout 20 info \
  --address 81E9F399-67AC-21A2-9DD6-3840868E217D \
  --model 4
```

Send a simple black/white status page:

```bash
python codex_driver/epd_nrf5_cli.py --timeout 20 send-status \
  --address 81E9F399-67AC-21A2-9DD6-3840868E217D \
  --model 4 \
  --title "Pi Agent" \
  --body "Idle"
```

Send the real Codex weekly quota page using local `codexU` data:

```bash
python codex_driver/epd_nrf5_cli.py --timeout 20 send-codex-quota \
  --address 81E9F399-67AC-21A2-9DD6-3840868E217D \
  --model 4
```

`send-codex-quota` reads:

- `codexU --dump-json`
- 7-day quota used and remaining percentage
- 7-day quota reset time
- 5-hour quota remaining percentage and reset time
- account token usage summary

The current Codex app-server API exposes rolling-window percentages and reset times. It does not expose an absolute weekly quota count.

## Write Flow

The helper follows the upstream Web Bluetooth protocol:

1. Connect to EPD service `62750001-d828-918d-fb46-b6c11c675aec`.
2. Enable notifications on characteristic `62750002-d828-918d-fb46-b6c11c675aec`.
3. Read firmware version from characteristic `62750003-d828-918d-fb46-b6c11c675aec`.
4. Send `INIT 0x01` with model `4`.
5. Render a `400x300` black/white image.
6. Pack pixels into `15000` bytes: `(400 / 8) * 300`.
7. Send chunks with `WRITE_IMG 0x30`.
8. Send `REFRESH 0x05`.
9. Confirm success only after the physical panel visibly refreshes.

## Model IDs

Relevant upstream model IDs:

- `1`: 4.2 inch black/white UC8176
- `4`: 4.2 inch black/white SSD1619

This local device has been verified as `model_id=4`, `SSD1619_420_BW`.

Other upstream model IDs exist for three-color panels, but they are not for this tag.

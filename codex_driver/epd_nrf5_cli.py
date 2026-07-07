#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from bleak import BleakClient, BleakScanner
from PIL import Image, ImageDraw, ImageFont, ImageOps


SERVICE_UUID = "62750001-d828-918d-fb46-b6c11c675aec"
CHAR_UUID = "62750002-d828-918d-fb46-b6c11c675aec"
VERSION_UUID = "62750003-d828-918d-fb46-b6c11c675aec"

CMD_INIT = 0x01
CMD_CLEAR = 0x02
CMD_REFRESH = 0x05
CMD_SET_TIME = 0x20
CMD_WRITE_IMG = 0x30

WIDTH_4IN2 = 400
HEIGHT_4IN2 = 300

MODEL_NAMES = {
    1: "UC8176_420_BW",
    2: "SSD1619_420_BWR",
    3: "UC8176_420_BWR",
    4: "SSD1619_420_BW",
    5: "JD79668_420_BWRY",
    6: "UC8179_750_BW",
    7: "UC8179_750_BWR",
    8: "UC8159_750_LOW_BW",
    9: "UC8159_750_LOW_BWR",
    10: "SSD1677_750_HD_BW",
    11: "SSD1677_750_HD_BWR",
    12: "JD79665_750_BWRY",
    13: "JD79665_583_BWRY",
}

CODEXU_PATHS = [
    "/Users/chenguangyue/Documents/code/github/codexU/build/codexU.app/Contents/MacOS/codexU",
    "/Applications/codexU.app/Contents/MacOS/codexU",
]


@dataclass
class EpdConfig:
    mosi_pin: int
    sclk_pin: int
    cs_pin: int
    dc_pin: int
    rst_pin: int
    busy_pin: int
    bs_pin: int
    model_id: int
    wakeup_pin: int
    led_pin: int
    en_pin: int
    display_mode: int
    week_start: int

    @property
    def model_name(self) -> str:
        return MODEL_NAMES.get(self.model_id, f"unknown_{self.model_id}")


def parse_config(data: bytes) -> Optional[EpdConfig]:
    if len(data) < 13:
        return None
    return EpdConfig(*data[:13])


def config_to_dict(config: EpdConfig) -> dict:
    payload = asdict(config)
    payload["model_name"] = config.model_name
    payload["pins_hex"] = bytes(
        [
            config.mosi_pin,
            config.sclk_pin,
            config.cs_pin,
            config.dc_pin,
            config.rst_pin,
            config.busy_pin,
            config.bs_pin,
            config.en_pin,
        ]
    ).hex()
    return payload


async def scan_devices(timeout: float) -> list[dict]:
    found = []
    devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
    for address, (device, adv) in devices.items():
        service_uuids = [uuid.lower() for uuid in (adv.service_uuids or [])]
        name = device.name or adv.local_name or ""
        is_epd = SERVICE_UUID in service_uuids or "epd" in name.lower() or "nrf" in name.lower()
        if not is_epd:
            continue
        found.append(
            {
                "name": name,
                "address": address,
                "rssi": adv.rssi,
                "service_uuids": service_uuids,
            }
        )
    return sorted(found, key=lambda item: item.get("rssi") or -999, reverse=True)


def matches_device(device, adv, name: Optional[str], address: Optional[str]) -> bool:
    if address and device.address.lower() == address.lower():
        return True
    candidate_name = device.name or adv.local_name or ""
    if name and name.lower() in candidate_name.lower():
        return True
    service_uuids = [uuid.lower() for uuid in (adv.service_uuids or [])]
    return not name and not address and SERVICE_UUID in service_uuids


async def find_device(timeout: float, name: Optional[str], address: Optional[str]):
    return await BleakScanner.find_device_by_filter(
        lambda device, adv: matches_device(device, adv, name, address),
        timeout=timeout,
    )


class EpdClient:
    def __init__(self, client: BleakClient, quiet: bool = False):
        self.client = client
        self.quiet = quiet
        self.config: Optional[EpdConfig] = None
        self.mtu_payload = 20
        self.messages: list[str] = []
        self._notify_index = 0

    def log(self, msg: str) -> None:
        if not self.quiet:
            print(msg, flush=True)

    async def start_notify(self) -> None:
        await self.client.start_notify(CHAR_UUID, self._on_notify)
        await asyncio.sleep(0.4)

    def _on_notify(self, _sender, data: bytearray) -> None:
        raw = bytes(data)
        if self._notify_index == 0 and len(raw) >= 13:
            config = parse_config(raw)
            if config:
                self.config = config
                self.log("config=" + json.dumps(config_to_dict(config), ensure_ascii=False))
        else:
            try:
                msg = raw.decode("utf-8", errors="replace")
            except UnicodeDecodeError:
                msg = raw.hex()
            self.messages.append(msg)
            self.log(f"notify={msg}")
            if msg.startswith("mtu="):
                try:
                    self.mtu_payload = max(20, min(244, int(msg[4:])))
                except ValueError:
                    pass
        self._notify_index += 1

    async def read_version(self) -> Optional[int]:
        try:
            data = await self.client.read_gatt_char(VERSION_UUID)
        except Exception as exc:
            self.log(f"version_read_error={exc}")
            return None
        return data[0] if data else None

    async def write(self, command: int, payload: bytes = b"", response: bool = True) -> None:
        await self.client.write_gatt_char(CHAR_UUID, bytes([command]) + payload, response=response)

    async def init(self, model: Optional[int] = None) -> None:
        payload = bytes([model]) if model is not None else b""
        await self.write(CMD_INIT, payload, response=True)
        await asyncio.sleep(0.25)

    async def sync_time(self, mode: int = 1) -> None:
        ts = int(time.time())
        offset_hours = -time.localtime().tm_gmtoff // -3600 if hasattr(time.localtime(), "tm_gmtoff") else 8
        payload = bytes(
            [
                (ts >> 24) & 0xFF,
                (ts >> 16) & 0xFF,
                (ts >> 8) & 0xFF,
                ts & 0xFF,
                offset_hours & 0xFF,
                mode & 0xFF,
            ]
        )
        await self.write(CMD_SET_TIME, payload, response=True)

    async def write_image(
        self,
        image_data: bytes,
        step: str = "bw",
        interleaved_response: int = 50,
        chunk_delay: float = 0.002,
    ) -> None:
        # Upstream Web UI uses MTU - 2 because payload is [CMD_WRITE_IMG, cfg, data...].
        chunk_size = max(18, self.mtu_payload - 2)
        no_reply_count = interleaved_response
        total = (len(image_data) + chunk_size - 1) // chunk_size
        plane = 0x0F if step == "bw" else 0x00
        for idx, start in enumerate(range(0, len(image_data), chunk_size), start=1):
            chunk = image_data[start : start + chunk_size]
            cfg = plane | (0x00 if start == 0 else 0xF0)
            response = no_reply_count <= 0
            await self.write(CMD_WRITE_IMG, bytes([cfg]) + chunk, response=response)
            if response:
                no_reply_count = interleaved_response
            else:
                no_reply_count -= 1
            if idx == 1 or idx == total or idx % 50 == 0:
                self.log(f"sent_{step}_chunks={idx}/{total}")
            if chunk_delay > 0:
                await asyncio.sleep(chunk_delay)

    async def refresh(self) -> None:
        await self.write(CMD_REFRESH, response=True)

    async def clear(self) -> None:
        await self.write(CMD_CLEAR, response=True)


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    for raw_line in text.splitlines() or [""]:
        words = raw_line.split(" ")
        line = ""
        for word in words:
            candidate = word if not line else f"{line} {word}"
            if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
                line = candidate
                continue
            if line:
                lines.append(line)
            if draw.textbbox((0, 0), word, font=font)[2] <= max_width:
                line = word
            else:
                part = ""
                for ch in word:
                    candidate_part = part + ch
                    if draw.textbbox((0, 0), candidate_part, font=font)[2] <= max_width:
                        part = candidate_part
                    else:
                        if part:
                            lines.append(part)
                        part = ch
                line = part
        lines.append(line)
    return lines


def render_status_image(title: str, body: str, footer: str, output: Optional[Path]) -> Image.Image:
    image = Image.new("L", (WIDTH_4IN2, HEIGHT_4IN2), 255)
    draw = ImageDraw.Draw(image)
    title_font = load_font(38)
    body_font = load_font(25)
    footer_font = load_font(15)

    draw.rectangle((0, 0, WIDTH_4IN2 - 1, HEIGHT_4IN2 - 1), outline=0, width=3)
    draw.rectangle((0, 0, WIDTH_4IN2, 64), fill=0)
    draw.text((18, 13), title[:40], fill=255, font=title_font)

    y = 88
    for line in wrap_text(draw, body, body_font, WIDTH_4IN2 - 36)[:6]:
        draw.text((18, y), line, fill=0, font=body_font)
        y += 34

    if footer:
        draw.line((18, 260, WIDTH_4IN2 - 18, 260), fill=0, width=1)
        draw.text((18, 269), footer[:80], fill=0, font=footer_font)

    image = ImageOps.autocontrast(image)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output)
    return image


def draw_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font,
    fill: int = 0,
    anchor: Optional[str] = None,
) -> None:
    draw.text(xy, text, fill=fill, font=font, anchor=anchor)


def fit_line(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
        return text
    ellipsis = "..."
    trimmed = text
    while trimmed and draw.textbbox((0, 0), trimmed + ellipsis, font=font)[2] > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + ellipsis) if trimmed else ellipsis


def render_dashboard_layers(
    title: str,
    subtitle: str,
    schedule: list[str],
    metrics: list[str],
    footer: str,
    output: Optional[Path],
) -> tuple[Image.Image, Image.Image]:
    black = Image.new("L", (WIDTH_4IN2, HEIGHT_4IN2), 255)
    red = Image.new("L", (WIDTH_4IN2, HEIGHT_4IN2), 255)
    b = ImageDraw.Draw(black)
    r = ImageDraw.Draw(red)

    title_font = load_font(34)
    subtitle_font = load_font(16)
    section_font = load_font(18)
    body_font = load_font(18)
    small_font = load_font(14)

    b.rectangle((0, 0, WIDTH_4IN2 - 1, HEIGHT_4IN2 - 1), outline=0, width=2)
    r.rectangle((0, 0, WIDTH_4IN2, 12), fill=0)
    r.rectangle((0, 58, WIDTH_4IN2, 62), fill=0)

    draw_text(b, (18, 18), title[:28], title_font)
    draw_text(r, (WIDTH_4IN2 - 18, 21), subtitle[:18], subtitle_font, anchor="ra")

    r.rounded_rectangle((300, 70, 374, 99), radius=3, outline=0, width=2)
    draw_text(r, (337, 76), "LIVE", section_font, anchor="ma")

    b.line((18, 110, 382, 110), fill=0, width=1)
    draw_text(r, (18, 78), "SCHEDULE", section_font)
    draw_text(b, (18, 126), "Next", section_font)

    y = 126
    for idx, item in enumerate(schedule[:4]):
        marker_y = y + 11
        if idx == 0:
            r.rectangle((19, marker_y - 7, 31, marker_y + 5), fill=0)
        else:
            b.rectangle((20, marker_y - 6, 30, marker_y + 4), outline=0, width=1)
        draw_text(b, (42, y), fit_line(b, item, body_font, 335), body_font)
        y += 27

    b.line((18, 240, 382, 240), fill=0, width=1)
    draw_text(r, (18, 252), "CODEX", section_font)

    metric_x = 96
    for metric in metrics[:3]:
        draw_text(b, (metric_x, 253), fit_line(b, metric, small_font, 78), small_font)
        metric_x += 96

    draw_text(b, (18, 280), fit_line(b, footer, small_font, 360), small_font)

    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        preview = Image.new("RGB", (WIDTH_4IN2, HEIGHT_4IN2), "white")
        preview_pixels = preview.load()
        black_pixels = black.load()
        red_pixels = red.load()
        for y_px in range(HEIGHT_4IN2):
            for x_px in range(WIDTH_4IN2):
                if red_pixels[x_px, y_px] < 128:
                    preview_pixels[x_px, y_px] = (210, 0, 0)
                elif black_pixels[x_px, y_px] < 128:
                    preview_pixels[x_px, y_px] = (0, 0, 0)
        preview.save(output)

    return black, red


def draw_progress_bar(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int, int, int],
    percent: int,
    fill: int = 0,
) -> None:
    x1, y1, x2, y2 = xy
    percent = max(0, min(100, percent))
    draw.rectangle(xy, outline=fill, width=2)
    inner_x1, inner_y1, inner_x2, inner_y2 = x1 + 4, y1 + 4, x2 - 4, y2 - 4
    width = inner_x2 - inner_x1
    filled_x2 = inner_x1 + int(width * percent / 100)
    if filled_x2 > inner_x1:
        draw.rectangle((inner_x1, inner_y1, filled_x2, inner_y2), fill=fill)
    for tick in range(25, 100, 25):
        tx = inner_x1 + int(width * tick / 100)
        draw.line((tx, y1 + 2, tx, y2 - 2), fill=fill, width=1)


def render_usage_image(
    used_percent: int,
    period: str,
    tokens: str,
    turns: str,
    jobs: str,
    status: str,
    note: str,
    output: Optional[Path],
) -> Image.Image:
    image = Image.new("L", (WIDTH_4IN2, HEIGHT_4IN2), 255)
    draw = ImageDraw.Draw(image)

    title_font = load_font(34)
    percent_font = load_font(58)
    label_font = load_font(17)
    body_font = load_font(17)
    small_font = load_font(12)

    now = time.strftime("%m-%d %H:%M")
    draw.rectangle((0, 0, WIDTH_4IN2 - 1, HEIGHT_4IN2 - 1), outline=0, width=2)
    draw.rectangle((0, 0, WIDTH_4IN2, 62), fill=0)
    draw_text(draw, (18, 14), "Codex 使用量", title_font, fill=255)
    draw_text(draw, (WIDTH_4IN2 - 18, 22), now, label_font, fill=255, anchor="ra")

    draw_text(draw, (22, 82), fit_line(draw, period, label_font, 150), label_font)
    draw_text(draw, (22, 101), f"{max(0, min(100, used_percent))}%", percent_font)
    draw_text(draw, (185, 105), "used", body_font)
    draw_progress_bar(draw, (184, 136, 373, 165), used_percent)
    draw_text(draw, (184, 171), "0    25    50    75    100", small_font)

    draw.line((20, 192, 380, 192), fill=0, width=1)

    rows = [
        ("7 DAYS", tokens),
        ("TODAY", turns),
        ("LEFT", jobs),
        ("RESET", status),
    ]
    col_x = [24, 214]
    y_positions = [203, 242]
    for idx, (label, value) in enumerate(rows):
        x = col_x[idx % 2]
        y = y_positions[idx // 2]
        draw_text(draw, (x, y), label, small_font)
        draw_text(draw, (x, y + 15), fit_line(draw, value, body_font, 160), body_font)

    draw.line((20, 279, 380, 279), fill=0, width=1)
    draw_text(draw, (22, 284), fit_line(draw, note, small_font, 350), small_font)

    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output)
    return image


def render_quota_image(
    weekly_used: int,
    weekly_remaining: int,
    weekly_reset: str,
    today_tokens: str,
    weekly_tokens: str,
    five_hour_remaining: int,
    five_hour_reset: str,
    plan: str,
    output: Optional[Path],
) -> Image.Image:
    image = Image.new("L", (WIDTH_4IN2, HEIGHT_4IN2), 255)
    draw = ImageDraw.Draw(image)

    title_font = load_font(34)
    big_font = load_font(58)
    remain_font = load_font(44)
    label_font = load_font(16)
    body_font = load_font(18)
    small_font = load_font(13)

    now = time.strftime("%m-%d %H:%M")
    weekly_used = max(0, min(100, weekly_used))
    weekly_remaining = max(0, min(100, weekly_remaining))

    draw.rectangle((0, 0, WIDTH_4IN2 - 1, HEIGHT_4IN2 - 1), outline=0, width=2)
    draw.rectangle((0, 0, WIDTH_4IN2, 58), fill=0)
    draw_text(draw, (18, 12), "Codex 周额度", title_font, fill=255)
    draw_text(draw, (WIDTH_4IN2 - 18, 18), now, label_font, fill=255, anchor="ra")

    draw_text(draw, (24, 76), "7天窗口已用", label_font)
    draw_text(draw, (24, 96), f"{weekly_used}%", big_font)

    draw_text(draw, (220, 78), "剩余额度", label_font)
    draw_text(draw, (220, 98), f"{weekly_remaining}%", remain_font)
    draw_text(draw, (220, 148), fit_line(draw, f"重置 {weekly_reset}", body_font, 158), body_font)

    draw_progress_bar(draw, (24, 176, 376, 206), weekly_used)
    draw_text(draw, (24, 212), "0%", small_font)
    draw_text(draw, (194, 212), "50%", small_font, anchor="ma")
    draw_text(draw, (376, 212), "100%", small_font, anchor="ra")

    draw.line((20, 232, 380, 232), fill=0, width=1)
    draw_text(draw, (24, 244), "今日", small_font)
    draw_text(draw, (72, 240), fit_line(draw, today_tokens, body_font, 118), body_font)
    draw_text(draw, (215, 244), "7天", small_font)
    draw_text(draw, (260, 240), fit_line(draw, weekly_tokens, body_font, 110), body_font)

    draw_text(draw, (24, 269), "5小时", small_font)
    draw_text(draw, (84, 265), fit_line(draw, f"剩余{five_hour_remaining}% / {five_hour_reset}", body_font, 190), body_font)
    draw_text(draw, (WIDTH_4IN2 - 24, 269), fit_line(draw, str(plan).upper(), small_font, 72), small_font, anchor="ra")

    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output)
    return image


def first_existing(paths: list[str]) -> Optional[str]:
    for path in paths:
        if Path(path).exists():
            return path
    return None


def format_tokens(value: Optional[int]) -> str:
    if value is None:
        return "n/a"
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:.2f}B"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if value >= 1_000:
        return f"{value / 1_000:.1f}K"
    return str(value)


def format_iso_local(value: Optional[str]) -> str:
    if not value:
        return "n/a"
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return value
    return dt.strftime("%m/%d %H:%M")


def load_codexu_snapshot(codexu_path: Optional[str]) -> dict:
    executable = codexu_path or first_existing(CODEXU_PATHS)
    if not executable:
        raise SystemExit("codexU executable not found. Build /Users/chenguangyue/Documents/code/github/codexU first.")
    result = subprocess.run(
        [executable, "--dump-json"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return json.loads(result.stdout)


def image_to_bw_bytes(image: Image.Image, threshold: int = 140) -> bytes:
    image = image.convert("L").resize((WIDTH_4IN2, HEIGHT_4IN2))
    byte_width = (WIDTH_4IN2 + 7) // 8
    payload = bytearray(byte_width * HEIGHT_4IN2)
    pixels = image.load()
    for y in range(HEIGHT_4IN2):
        for x in range(WIDTH_4IN2):
            bit = 1 if pixels[x, y] >= threshold else 0
            if bit:
                payload[y * byte_width + x // 8] |= 1 << (7 - (x % 8))
    return bytes(payload)


async def connect_epd(args) -> EpdClient:
    device = await find_device(args.timeout, args.name, args.address)
    if not device:
        raise SystemExit("No EPD-nRF5 device found. Wake the tag and make sure no browser/app is already connected.")
    print(f"connecting name={device.name!r} address={device.address}", flush=True)
    client = BleakClient(device)
    await client.connect()
    epd = EpdClient(client, quiet=getattr(args, "quiet", False))
    await epd.start_notify()
    return epd


async def cmd_scan(args) -> None:
    devices = await scan_devices(args.timeout)
    print(json.dumps(devices, ensure_ascii=False, indent=2))


async def cmd_info(args) -> None:
    epd = await connect_epd(args)
    try:
        version = await epd.read_version()
        if version is not None:
            print(f"app_version=0x{version:02x}")
        await epd.init(args.model)
        await asyncio.sleep(args.wait)
        if epd.config:
            print("current_config=" + json.dumps(config_to_dict(epd.config), ensure_ascii=False))
        else:
            print("current_config=null")
    finally:
        await epd.client.disconnect()


async def cmd_send_status(args) -> None:
    image = render_status_image(args.title, args.body, args.footer, args.preview)
    payload = image_to_bw_bytes(image, args.threshold)
    epd = await connect_epd(args)
    try:
        version = await epd.read_version()
        if version is not None:
            print(f"app_version=0x{version:02x}")
        await epd.init(args.model)
        await asyncio.sleep(0.3)
        print(f"image_bytes={len(payload)} mtu_payload={epd.mtu_payload}")
        await epd.write_image(payload, "bw", args.interleaved_response, args.chunk_delay)
        await epd.refresh()
        print("refresh_sent=true")
    finally:
        await epd.client.disconnect()


async def cmd_send_dashboard(args) -> None:
    black, red = render_dashboard_layers(args.title, args.subtitle, args.schedule, args.metric, args.footer, args.preview)
    black_payload = image_to_bw_bytes(black, args.threshold)
    red_payload = image_to_bw_bytes(red, args.threshold)
    epd = await connect_epd(args)
    try:
        version = await epd.read_version()
        if version is not None:
            print(f"app_version=0x{version:02x}")
        await epd.init(args.model)
        await asyncio.sleep(0.3)
        print(f"black_bytes={len(black_payload)} red_bytes={len(red_payload)} mtu_payload={epd.mtu_payload}")
        await epd.write_image(black_payload, "bw", args.interleaved_response, args.chunk_delay)
        await epd.write_image(red_payload, "red", args.interleaved_response, args.chunk_delay)
        await epd.refresh()
        print("refresh_sent=true")
    finally:
        await epd.client.disconnect()


async def cmd_send_usage(args) -> None:
    image = render_usage_image(
        args.used,
        args.period,
        args.tokens,
        args.turns,
        args.jobs,
        args.status,
        args.note,
        args.preview,
    )
    payload = image_to_bw_bytes(image, args.threshold)
    epd = await connect_epd(args)
    try:
        version = await epd.read_version()
        if version is not None:
            print(f"app_version=0x{version:02x}")
        await epd.init(args.model if args.model is not None else 4)
        await asyncio.sleep(0.3)
        print(f"image_bytes={len(payload)} mtu_payload={epd.mtu_payload}")
        await epd.write_image(payload, "bw", args.interleaved_response, args.chunk_delay)
        await epd.refresh()
        print("refresh_sent=true")
    finally:
        await epd.client.disconnect()


async def cmd_send_codex_quota(args) -> None:
    snapshot = load_codexu_snapshot(args.codexu)
    primary = snapshot.get("primary") or {}
    secondary = snapshot.get("secondary") or {}
    cloud = snapshot.get("cloud") or {}
    account = snapshot.get("account") or {}

    weekly_used = int(round(float(secondary.get("usedPercent", 0))))
    weekly_remaining = int(round(float(secondary.get("remainingPercent", max(0, 100 - weekly_used)))))
    five_hour_remaining = int(round(float(primary.get("remainingPercent", 0))))
    plan = account.get("planType") or account.get("type") or "account"

    image = render_quota_image(
        weekly_used,
        weekly_remaining,
        format_iso_local(secondary.get("resetsAt")),
        format_tokens(cloud.get("todayTokens")),
        format_tokens(cloud.get("sevenDayTokens")),
        five_hour_remaining,
        format_iso_local(primary.get("resetsAt")),
        plan,
        args.preview,
    )
    payload = image_to_bw_bytes(image, args.threshold)
    epd = await connect_epd(args)
    try:
        version = await epd.read_version()
        if version is not None:
            print(f"app_version=0x{version:02x}")
        await epd.init(args.model if args.model is not None else 4)
        await asyncio.sleep(0.3)
        print(
            "codex_quota="
            + json.dumps(
                {
                    "weeklyUsedPercent": weekly_used,
                    "weeklyRemainingPercent": weekly_remaining,
                    "weeklyResetsAtLocal": format_iso_local(secondary.get("resetsAt")),
                    "fiveHourRemainingPercent": five_hour_remaining,
                    "fiveHourResetsAtLocal": format_iso_local(primary.get("resetsAt")),
                    "todayTokens": cloud.get("todayTokens"),
                    "sevenDayTokens": cloud.get("sevenDayTokens"),
                    "plan": plan,
                },
                ensure_ascii=False,
            )
        )
        print(f"image_bytes={len(payload)} mtu_payload={epd.mtu_payload}")
        await epd.write_image(payload, "bw", args.interleaved_response, args.chunk_delay)
        await epd.refresh()
        print("refresh_sent=true")
    finally:
        await epd.client.disconnect()


async def cmd_clear(args) -> None:
    epd = await connect_epd(args)
    try:
        await epd.init(args.model)
        await epd.clear()
        print("clear_sent=true")
    finally:
        await epd.client.disconnect()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Control EPD-nRF5 e-paper tags over BLE.")
    parser.add_argument("--timeout", type=float, default=8.0, help="BLE scan timeout in seconds")

    subparsers = parser.add_subparsers(dest="command", required=True)

    scan = subparsers.add_parser("scan", help="Scan nearby EPD-like BLE devices")
    scan.set_defaults(func=cmd_scan)

    def add_connect_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--name", default="NRF_EPD", help="Substring of BLE device name")
        p.add_argument("--address", help="Exact BLE address/UUID from scan")
        p.add_argument("--model", type=lambda value: int(value, 0), help="Optional EPD model ID to pass to INIT")
        p.add_argument("--quiet", action="store_true", help="Suppress notification logs")

    info = subparsers.add_parser("info", help="Read app version and current tag config")
    add_connect_options(info)
    info.add_argument("--wait", type=float, default=1.5, help="Seconds to wait for notifications")
    info.set_defaults(func=cmd_info)

    send = subparsers.add_parser("send-status", help="Generate and send a 400x300 status screen")
    add_connect_options(send)
    send.add_argument("--title", default="Pi Agent")
    send.add_argument("--body", default="Idle")
    send.add_argument("--footer")
    send.add_argument("--threshold", type=int, default=140)
    send.add_argument("--interleaved-response", type=int, default=50)
    send.add_argument("--chunk-delay", type=float, default=0.002)
    send.add_argument("--preview", type=Path, default=Path("codex_driver/last_status.png"))
    send.set_defaults(func=cmd_send_status)

    dashboard = subparsers.add_parser("send-dashboard", help="Send a 400x300 black/red dashboard screen")
    add_connect_options(dashboard)
    dashboard.add_argument("--title", default="Codex")
    dashboard.add_argument("--subtitle", default=time.strftime("%m-%d %H:%M"))
    dashboard.add_argument("--schedule", action="append", default=[])
    dashboard.add_argument("--metric", action="append", default=[])
    dashboard.add_argument("--footer")
    dashboard.add_argument("--threshold", type=int, default=140)
    dashboard.add_argument("--interleaved-response", type=int, default=50)
    dashboard.add_argument("--chunk-delay", type=float, default=0.002)
    dashboard.add_argument("--preview", type=Path, default=Path("codex_driver/last_dashboard.png"))
    dashboard.set_defaults(func=cmd_send_dashboard)

    usage = subparsers.add_parser("send-usage", help="Send a black/white Codex usage screen")
    add_connect_options(usage)
    usage.add_argument("--used", type=int, default=68, help="Used percentage shown on the meter")
    usage.add_argument("--period", default="本次会话")
    usage.add_argument("--tokens", default="估算 12.8K")
    usage.add_argument("--turns", default="6 turns")
    usage.add_argument("--jobs", default="BLE + render")
    usage.add_argument("--status", default="EPD OK")
    usage.add_argument("--note", default="BW 400x300 / manual refresh")
    usage.add_argument("--threshold", type=int, default=140)
    usage.add_argument("--interleaved-response", type=int, default=50)
    usage.add_argument("--chunk-delay", type=float, default=0.002)
    usage.add_argument("--preview", type=Path, default=Path("codex_driver/last_usage.png"))
    usage.set_defaults(func=cmd_send_usage)

    quota = subparsers.add_parser("send-codex-quota", help="Read codexU and send the real Codex weekly quota screen")
    add_connect_options(quota)
    quota.add_argument("--codexu", help="Path to codexU executable")
    quota.add_argument("--threshold", type=int, default=140)
    quota.add_argument("--interleaved-response", type=int, default=50)
    quota.add_argument("--chunk-delay", type=float, default=0.002)
    quota.add_argument("--preview", type=Path, default=Path("codex_driver/last_codex_quota.png"))
    quota.set_defaults(func=cmd_send_codex_quota)

    clear = subparsers.add_parser("clear", help="Clear the panel")
    add_connect_options(clear)
    clear.set_defaults(func=cmd_clear)

    return parser


def normalize_args(args) -> None:
    if getattr(args, "footer", None) is None:
        args.footer = time.strftime("%Y-%m-%d %H:%M:%S")
    if getattr(args, "command", None) == "send-dashboard":
        if not args.schedule:
            args.schedule = ["Now  Codex active", "Next  Agent status refresh", "Later Daily report"]
        if not args.metric:
            args.metric = ["BLE OK", "MTU 244", "BWR"]


async def main_async() -> None:
    parser = build_parser()
    args = parser.parse_args()
    normalize_args(args)
    await args.func(args)


def main() -> None:
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        raise SystemExit(130)


if __name__ == "__main__":
    main()

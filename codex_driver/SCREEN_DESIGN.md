# 4.2 Inch Black/White E-Ink Design Notes

This tag is best treated as a slow-refresh status plate, not as a live dashboard.

## Fixed Parameters

- Canvas: `400x300` pixels.
- Color: black and white only.
- Payload size: `15000` bytes per full screen.
- Pixel packing: 8 horizontal pixels per byte.
- White bit: `1`.
- Black bit: `0`.
- Driver model: `SSD1619_420_BW`, model ID `4`.
- Transport: BLE, custom EPD service, chunked writes.

## Page Design Rules

Prioritize one primary number or status per screen.

Good layouts:

- Large title band at the top.
- One large metric: quota used, remaining quota, task state, or alert count.
- One horizontal progress bar.
- Two to four short supporting fields.
- One small footer with device/source/time.

Avoid:

- Dense tables.
- Long Chinese paragraphs.
- Small fonts below 12-13 px.
- Thin gray UI conventions. This screen has no gray, only black or white.
- Frequent minute-level refreshes. E-Ink full refresh is slow and uses more battery.

## Recommended Type Sizes

For `400x300`:

- Header title: 30-36 px.
- Primary number: 52-64 px.
- Secondary number: 38-46 px.
- Labels: 14-18 px.
- Footer: 12-13 px.

Keep at least 8 px vertical spacing between rows. A 300 px high screen gets crowded quickly.

## Useful Page Types

Codex quota page:

- Header: `Codex 周额度`.
- Primary: 7-day used percentage.
- Secondary: remaining percentage.
- Progress bar: used percentage.
- Summary: today tokens, 7-day tokens, 5-hour remaining, reset time.

Agent status page:

- Header: agent or project name.
- Primary: `Idle`, `Running`, `Blocked`, or `Done`.
- Summary: current tool, branch/repo, elapsed time, last update.

Notification page:

- Header: source system.
- Primary: severity or count.
- Summary: short message and timestamp.

## Refresh Strategy

Use event-driven refreshes:

- On task start.
- On task completion.
- On quota refresh.
- On alert.
- On manual command.

Avoid periodic refreshes unless the information genuinely changes. For quota display, 15-60 minute refresh intervals are usually enough.

## Physical Proof Rule

BLE command success only proves transport success. Treat a screen update as successful only when the physical panel visibly refreshes and shows the expected page.

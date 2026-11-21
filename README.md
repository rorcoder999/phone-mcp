# phone-mcp

Lets Claude see and control your Galaxy S24 FE over ADB. Registered in Claude Code as `phone` (user scope).

## Connect the phone
- **USB:** plug it in, unlock it, and accept "Allow USB debugging" (USB debugging is already on from the debloat work).
- **Wi-Fi (easiest):** run `uv run --script pair_qr.py`. A QR code opens on the PC. On the phone, go to Wireless debugging > Pair device with QR code and scan it. This only has to be done once. After that, the PC reconnects automatically whenever Wireless debugging is on and both are on the same Wi-Fi.
- **Wi-Fi (manual):** on the phone open Settings > Developer options > Wireless debugging. Then ask Claude to `connect_wifi` with the ip:port shown (the first time, also give it the pairing ip:port and code from "Pair device with pairing code").

## Tools
`screenshot`, `ui_elements` (text and tap coordinates for each on-screen element), `tap`, `tap_text`, `long_press`, `swipe`, `scroll`, `type_text`, `press_key`, `open_app`, `open_url`, `list_apps`, `current_app`, `device_info`, `shell`, `start_mirror` (opens a live scrcpy window on the PC), `devices`, `select_device`, `connect_wifi`.

Coordinates are in screenshot pixels (540 px wide). The server converts them to device pixels.

## Limits
- Banking apps, password fields, and other secure screens show up black in screenshots (Android's FLAG_SECURE).
- Claude can't unlock a PIN or pattern for you. Unlock the phone yourself.
- Settings: `PHONE_SHOT_WIDTH` (default 540), `ANDROID_SERIAL`, `ADB_PATH`.

## iPhone
From Windows, Claude can't control an iPhone. Apple's automation layer (WebDriverAgent) has to be built and signed with Xcode on a Mac, and iPhone Mirroring only runs on macOS.

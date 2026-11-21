# /// script
# requires-python = ">=3.11"
# dependencies = ["qrcode[pil]>=7"]
# ///
"""Pair this PC with an Android phone via Wireless debugging > Pair device with QR code.

Shows a QR code; the phone scans it, then this script finds the phone's pairing service
over mDNS, pairs, and connects. The pairing secret is random and generated here.
"""
import os, re, secrets, string, subprocess, sys, time
import qrcode

ADB = os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe")
out_png = sys.argv[1] if len(sys.argv) > 1 else "pair_qr.png"
name = "claude-" + secrets.token_hex(3)
pw = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
qrcode.make(f"WIFI:T:ADB;S:{name};P:{pw};;").save(out_png)
os.startfile(os.path.abspath(out_png))  # show it on the PC screen
print(f"QR ready: {out_png} (service {name}); waiting up to 180 s for the phone to scan", flush=True)


def adb(*a):
    return subprocess.run([ADB, *a], capture_output=True, text=True, timeout=30).stdout

deadline = time.time() + 180
while time.time() < deadline:
    m = re.search(rf"{name}\s+_adb-tls-pairing\._tcp\.?\s+(\S+:\d+)", adb("mdns", "services"))
    if m:
        print("pair:", adb("pair", m.group(1), pw).strip(), flush=True)
        time.sleep(2)
        c = re.search(r"_adb-tls-connect\._tcp\.?\s+(\S+:\d+)", adb("mdns", "services"))
        if c:
            print("connect:", adb("connect", c.group(1)).strip(), flush=True)
        print(adb("devices", "-l"), flush=True)
        sys.exit(0)
    time.sleep(1)
print("timed out: phone did not scan the QR code", flush=True)
sys.exit(1)

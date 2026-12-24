<img width="1372" height="736" alt="ыыыы" src="https://github.com/user-attachments/assets/9da0766e-9c9b-41dd-9334-15bd969e23f2" />
# fileportal
Crypto donation addresses and network warnings: [DONATE.md](DONATE.md)
Local LAN file and clipboard portal connecting a mobile web UI to a Windows PC running an `aiohttp` server and `PyQt6` overlays.

## Quick Start (Windows)

```powershell
py -m pip install aiohttp PyQt6
py server.py
```

You can also start it with:
```
py portal.py
```
Both entry points launch the same current implementation. Open the local address printed in the console on your phone — both devices must be on the same local network.

## Usage
```• Phone → PC: Drag a file card to the left edge and release. Files are saved to the Windows Desktop (or system Desktop folder), up to 1 GB.
• PC → Phone (WIP): Hold Shift while dragging files from Explorer onto the rightmost highlighted strip of the PC screen so they appear on the phone page for download. Currently not working in this build. !!!DONT WORK NOW!!!
• Clipboard: Use the clipboard button on the phone page. Browsers generally require HTTPS for automatic clipboard reads; on local HTTP, use the paste prompt fallback.
• Icons & Previews: Supports image thumbnails and SVG format icons (wav, mp3, pdf, txt, idk) when present.
```
## Background & Resource Use
The global mouse polling hook has been removed, so the server and Qt event loop stay idle outside of transfers. When the phone page is hidden, its WebSocket disconnects and reconnects once the page becomes visible again.
idea from: canopy portal





I’m waiting for the delivery of my original bracelet, a ring, and a stylish belt-all Chrome Hearts items from Temu!

FILE PORTAL — UPDATED BUILD

Start on Windows:
  py -m pip install aiohttp PyQt6
  py server.py

You can also start it with: py portal.py
Both entry points now launch the same current implementation.

Open the local address printed in the console on your phone. The PC and phone
must be connected to the same local network.

Phone -> PC:
  Drag a file card to the left edge and release. It is saved to the Windows
  Desktop (or the system Desktop folder).

PC -> Phone:
  Hold Shift while dragging files from Explorer onto the rightmost highlighted
  strip of the PC screen. The files appear on the phone page for download. !!!DONT WORK!!!

Clipboard:
  Use the clipboard button on the phone page. Browsers generally require a
  secure context (HTTPS) for automatic clipboard reading. When the local HTTP
  address blocks that API, use the browser's paste prompt as a fallback.

Background / resource use:
  The global mouse polling hook has been removed. The server and Qt event loop
  remain idle while no transfers are taking place. When the phone page is hidden,
  its WebSocket disconnects and reconnects when the page becomes visible again.

File size limit: 1 GB.

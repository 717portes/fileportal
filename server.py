import asyncio
import base64
import ctypes
import json
import mimetypes
import socket
import sys
import threading
import uuid
from pathlib import Path

from aiohttp import web
from PyQt6.QtCore import Qt, QPropertyAnimation, QEasingCurve, QPoint, QRectF, pyqtSignal, pyqtSlot, QObject
from PyQt6.QtGui import (
    QPixmap,
    QPainter,
    QPainterPath,
    QColor,
    QPen,
    QRadialGradient,
    QLinearGradient,
    QGuiApplication,
)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QApplication, QWidget, QLabel, QVBoxLayout

PORT = 8080
MAX_FILE_BYTES = 1024 * 1024 * 1024  # 1 GB

PC_CARD_WIDTH = 190          # Card width when receiving from phone (px)
PC_CARD_HEIGHT = 190         # Card height (px)
PC_CARD_RADIUS = 24          # Card corner radius on PC (px)
PC_GLOW_PAD = 36             # Padding around card for soft glow (px)
PC_SHIFT_ZONE_WIDTH = 420    # Right screen zone width (px) for Shift + drag to web

ICONS_DIR = Path(__file__).with_name("icons")
SUPPORTED_ICONS = {"wav", "mp3", "pdf", "txt", "idk"}
VISUAL_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".mp4", ".mov", ".webm", ".mkv"}

connected_websockets: set[web.WebSocketResponse] = set()
main_event_loop: asyncio.AbstractEventLoop | None = None


def is_shift_pressed() -> bool:
    if sys.platform == "win32":
        try:
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x10) & 0x8000)
        except Exception:
            pass
    mods = QGuiApplication.keyboardModifiers()
    return bool(mods & Qt.KeyboardModifier.ShiftModifier)


class ClipboardReceiver(QObject):
    """Apply clipboard updates on the Qt GUI thread."""

    @pyqtSlot(str)
    def set_text(self, text: str):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)


def get_desktop_dir() -> Path:
    if sys.platform == "win32":
        try:
            class GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", ctypes.c_uint32),
                    ("Data2", ctypes.c_uint16),
                    ("Data3", ctypes.c_uint16),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            raw = uuid.UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641").bytes_le
            desktop_guid = GUID.from_buffer_copy(raw)
            path_ptr = ctypes.c_wchar_p()
            shell32 = ctypes.windll.shell32
            shell32.SHGetKnownFolderPath.argtypes = [
                ctypes.POINTER(GUID),
                ctypes.c_uint,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_wchar_p),
            ]
            shell32.SHGetKnownFolderPath.restype = ctypes.c_long
            result = shell32.SHGetKnownFolderPath(
                ctypes.byref(desktop_guid), 0, None, ctypes.byref(path_ptr)
            )
            if result == 0 and path_ptr.value:
                path = Path(path_ptr.value)
                ctypes.windll.ole32.CoTaskMemFree(path_ptr)
                path.mkdir(parents=True, exist_ok=True)
                return path
        except Exception:
            pass
    home = Path.home()
    for candidate in [
        home / "Desktop",
        home / "Рабочий стол",
        home / "OneDrive" / "Desktop",
        home / "OneDrive" / "Рабочий стол",
    ]:
        if candidate.exists() and candidate.is_dir():
            return candidate
    fallback = home / "Desktop"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def safe_filename(name: str) -> str:
    name = Path(name.replace("\\", "/")).name.strip()
    name = "".join(c for c in name if c not in '<>:"/\\|?*' and ord(c) >= 32)
    return name or "transferred_file"


def unique_path(folder: Path, filename: str) -> Path:
    filename = safe_filename(filename)
    target = folder / filename
    if not target.exists():
        return target
    stem, suffix = Path(filename).stem, Path(filename).suffix
    n = 1
    while (folder / f"{stem}_{n}{suffix}").exists():
        n += 1
    return folder / f"{stem}_{n}{suffix}"


def get_icon_path(filename: str) -> Path | None:
    if not ICONS_DIR.exists() or not ICONS_DIR.is_dir():
        return None
    ext = Path(filename).suffix.lower().lstrip(".")
    icon_name = ext if ext in SUPPORTED_ICONS else "idk"
    icon_file = ICONS_DIR / f"{icon_name}.svg"
    if icon_file.exists() and icon_file.is_file():
        return icon_file
    return None


def render_svg_tinted(svg_path: Path, size: int, color: QColor) -> QPixmap:
    renderer = QSvgRenderer(str(svg_path))
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    if not renderer.isValid():
        return pm
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pm.rect(), color)
    painter.end()
    return pm


def build_card_pixmap(img_bytes: bytes, filename: str, progress: float = 1.0) -> QPixmap:
    total_w = PC_CARD_WIDTH + PC_GLOW_PAD * 2
    total_h = PC_CARD_HEIGHT + PC_GLOW_PAD * 2
    canvas = QPixmap(total_w, total_h)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    cx, cy = total_w / 2.0, total_h / 2.0
    glow_alpha = max(0.0, min(1.0, progress))

    glow_radius = max(PC_CARD_WIDTH, PC_CARD_HEIGHT) * 0.68 + PC_GLOW_PAD * 0.6
    radial = QRadialGradient(cx, cy, glow_radius)
    radial.setColorAt(0.0, QColor(255, 255, 255, int(75 * glow_alpha)))
    radial.setColorAt(0.55, QColor(165, 220, 255, int(36 * glow_alpha)))
    radial.setColorAt(1.0, QColor(165, 220, 255, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(radial)
    painter.drawEllipse(QRectF(cx - glow_radius, cy - glow_radius, glow_radius * 2, glow_radius * 2))

    card_rect = QRectF(PC_GLOW_PAD, PC_GLOW_PAD, PC_CARD_WIDTH, PC_CARD_HEIGHT)
    clip_path = QPainterPath()
    clip_path.addRoundedRect(card_rect, PC_CARD_RADIUS, PC_CARD_RADIUS)

    ext = Path(filename).suffix.lower()
    pixmap = QPixmap()
    if ext in VISUAL_EXTS and img_bytes:
        pixmap.loadFromData(img_bytes)

    painter.save()
    painter.setClipPath(clip_path)

    if ext in VISUAL_EXTS and not pixmap.isNull():
        scaled = pixmap.scaled(
            PC_CARD_WIDTH,
            PC_CARD_HEIGHT,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        dx = PC_GLOW_PAD + (PC_CARD_WIDTH - scaled.width()) // 2
        dy = PC_GLOW_PAD + (PC_CARD_HEIGHT - scaled.height()) // 2
        painter.drawPixmap(dx, dy, scaled)
    else:
        painter.fillRect(card_rect, QColor("#000000"))
        icon_file = get_icon_path(filename)
        if icon_file is not None:
            icon_size = int(min(PC_CARD_WIDTH, PC_CARD_HEIGHT) * 0.44)
            tinted = render_svg_tinted(icon_file, icon_size, QColor("#9ca3af"))
            ix = int(PC_GLOW_PAD + (PC_CARD_WIDTH - icon_size) / 2)
            iy = int(PC_GLOW_PAD + (PC_CARD_HEIGHT - icon_size) / 2)
            painter.drawPixmap(ix, iy, tinted)

    painter.restore()

    border_pen = QPen(QColor(255, 255, 255, int(120 * max(0.35, glow_alpha))), 1.2)
    painter.setPen(border_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(card_rect, PC_CARD_RADIUS, PC_CARD_RADIUS)

    painter.end()
    return canvas


class PortalSignals(QObject):
    drag_update = pyqtSignal(float, float, float, bytes, str)
    file_saved = pyqtSignal(str)
    drag_cancelled = pyqtSignal()
    pc_file_dropped = pyqtSignal(str)
    clipboard_received = pyqtSignal(str)


signals = PortalSignals()


class RightEdgeGlow(QWidget):
    """Blurred right-edge glow on PC tracking vertical card position."""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        screen = QApplication.primaryScreen().geometry()
        self.screen_w = screen.width()
        self.screen_h = screen.height()
        self.glow_w = 130
        self.setGeometry(self.screen_w - self.glow_w, 0, self.glow_w, self.screen_h)

        self.intensity = 0.0
        self.center_y = self.screen_h / 2.0

    def update_glow(self, intensity: float, y_ratio: float):
        self.intensity = max(0.0, min(1.0, intensity))
        self.center_y = max(0.0, min(1.0, y_ratio)) * self.screen_h
        if self.intensity > 0.01:
            if not self.isVisible():
                self.show()
            self.update()
        else:
            if self.isVisible():
                self.hide()

    def paintEvent(self, event):
        if self.intensity <= 0.01:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        radius_x = float(self.glow_w)
        radius_y = 210.0
        painter.save()
        painter.translate(self.glow_w, self.center_y)
        painter.scale(1.0, radius_y / radius_x)

        bloom = QRadialGradient(0.0, 0.0, radius_x)
        bloom.setColorAt(0.0, QColor(255, 255, 255, int(190 * self.intensity)))
        bloom.setColorAt(0.30, QColor(165, 220, 255, int(115 * self.intensity)))
        bloom.setColorAt(0.65, QColor(120, 195, 255, int(35 * self.intensity)))
        bloom.setColorAt(1.0, QColor(120, 195, 255, 0))
        painter.setBrush(bloom)
        painter.drawEllipse(QRectF(-radius_x, -radius_x, radius_x * 2, radius_x * 2))
        painter.restore()

        core_h = 180.0
        core_grad = QLinearGradient(0, self.center_y - core_h / 2, 0, self.center_y + core_h / 2)
        core_grad.setColorAt(0.0, QColor(255, 255, 255, 0))
        core_grad.setColorAt(0.5, QColor(255, 255, 255, int(245 * self.intensity)))
        core_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(core_grad)
        painter.drawRoundedRect(QRectF(self.glow_w - 5, self.center_y - core_h / 2, 7, core_h), 3, 3)


class DesktopPortalOverlay(QWidget):

    def __init__(self, edge_glow: RightEdgeGlow):
        super().__init__()
        self.edge_glow = edge_glow
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self.total_w = PC_CARD_WIDTH + PC_GLOW_PAD * 2
        self.total_h = PC_CARD_HEIGHT + PC_GLOW_PAD * 2
        self.resize(self.total_w, self.total_h)

        screen = QApplication.primaryScreen().geometry()
        self.screen_w = screen.width()
        self.screen_h = screen.height()
        self.current_y = (self.screen_h - self.total_h) // 2
        self.move(self.screen_w, self.current_y)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(self)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.label)

        self.anim = QPropertyAnimation(self, b"pos")
        signals.drag_update.connect(self.on_drag_update)
        signals.file_saved.connect(self.on_file_saved)
        signals.drag_cancelled.connect(self.on_drag_cancelled)

    def on_drag_update(self, progress: float, glow: float, y_ratio: float, img_bytes: bytes, filename: str):
        self.anim.stop()
        self.edge_glow.update_glow(glow, y_ratio)

        raw_y = int(self.screen_h * max(0.0, min(1.0, y_ratio)) - self.total_h / 2)
        min_y = -PC_GLOW_PAD
        max_y = self.screen_h - PC_CARD_HEIGHT - PC_GLOW_PAD
        self.current_y = max(min_y, min(max_y, raw_y))

        if progress <= 0.001:
            if self.isVisible():
                self.hide()
            return

        if not self.isVisible():
            self.show()

        self.label.setPixmap(build_card_pixmap(img_bytes, filename, progress))
        target_x = self.screen_w - PC_GLOW_PAD - int(PC_CARD_WIDTH * min(1.0, progress))
        self.move(target_x, self.current_y)

    def on_file_saved(self, filename: str):
        self.edge_glow.update_glow(0.0, 0.5)
        self.anim.stop()
        self.anim.setDuration(300)
        self.anim.setStartValue(self.pos())
        self.anim.setEndValue(QPoint(self.screen_w - self.total_w - 60, self.current_y))
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        try:
            self.anim.finished.disconnect(self.hide_overlay)
        except TypeError:
            pass
        self.anim.finished.connect(self.hide_overlay)
        self.anim.start()
        print(f"[+] Saved to Desktop: {filename}")

    def hide_overlay(self):
        try:
            self.anim.finished.disconnect(self.hide_overlay)
        except TypeError:
            pass
        self.hide()
        self.edge_glow.update_glow(0.0, 0.5)
        self.move(self.screen_w, self.current_y)

    def on_drag_cancelled(self):
        self.edge_glow.update_glow(0.0, 0.5)
        if not self.isVisible():
            return
        self.anim.stop()
        self.anim.setDuration(200)
        self.anim.setStartValue(self.pos())
        self.anim.setEndValue(QPoint(self.screen_w, self.current_y))
        self.anim.setEasingCurve(QEasingCurve.Type.OutQuad)
        try:
            self.anim.finished.disconnect(self.hide_overlay)
        except TypeError:
            pass
        self.anim.finished.connect(self.hide_overlay)
        self.anim.start()


class RightShiftDropZone(QWidget):

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        screen = QApplication.primaryScreen().geometry()
        self.setGeometry(
            screen.width() - PC_SHIFT_ZONE_WIDTH,
            0,
            PC_SHIFT_ZONE_WIDTH,
            screen.height(),
        )
        self.hovering_shift = False
        self.show()

    def paintEvent(self, event):
        if not self.hovering_shift:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        grad = QLinearGradient(self.width(), 0, 0, 0)
        grad.setColorAt(0.0, QColor(255, 255, 255, 45))
        grad.setColorAt(0.55, QColor(165, 220, 255, 18))
        grad.setColorAt(1.0, QColor(165, 220, 255, 0))
        painter.fillRect(self.rect(), grad)

    def _has_valid_shift_drop(self, event) -> bool:
        return is_shift_pressed() and event.mimeData().hasUrls()

    def dragEnterEvent(self, event):
        if self._has_valid_shift_drop(event):
            self.hovering_shift = True
            self.update()
            event.acceptProposedAction()
        else:
            self.hovering_shift = False
            self.update()
            event.ignore()

    def dragMoveEvent(self, event):
        if self._has_valid_shift_drop(event):
            if not self.hovering_shift:
                self.hovering_shift = True
                self.update()
            event.acceptProposedAction()
        else:
            self.hovering_shift = False
            self.update()
            event.ignore()

    def dragLeaveEvent(self, event):
        self.hovering_shift = False
        self.update()

    def dropEvent(self, event):
        was_shift = is_shift_pressed()
        self.hovering_shift = False
        self.update()
        if not was_shift or not event.mimeData().hasUrls():
            event.ignore()
            return
        event.acceptProposedAction()
        for url in event.mimeData().urls():
            if url.isLocalFile():
                local_path = Path(url.toLocalFile())
                if local_path.is_file():
                    signals.pc_file_dropped.emit(str(local_path))


def send_file_to_web_clients(file_path: Path):
    if main_event_loop is None or not connected_websockets:
        print("[!] No connected phone to receive file from PC")
        return
    try:
        raw_bytes = file_path.read_bytes()
        if len(raw_bytes) > MAX_FILE_BYTES:
            print(f"[!] File {file_path.name} exceeds 1 GB limit")
            return
        mime, _ = mimetypes.guess_type(file_path.name)
        mime = mime or "application/octet-stream"
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        data_url = f"data:{mime};base64,{b64}"

        thumb_url = ""
        if file_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}:
            thumb_url = data_url

        payload = {
            "action": "from_pc",
            "filename": file_path.name,
            "file_data": data_url,
            "thumb": thumb_url,
        }

        async def _broadcast():
            dead = []
            for ws in list(connected_websockets):
                try:
                    await ws.send_json(payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                connected_websockets.discard(ws)

        asyncio.run_coroutine_threadsafe(_broadcast(), main_event_loop)
        print(f"[->] Sent to web portal: {file_path.name}")
    except Exception as exc:
        print(f"[!] Failed to read PC file: {exc}")


async def index_handler(request):
    return web.FileResponse(Path(__file__).with_name("index.html"))


async def icon_handler(request):
    name = safe_filename(request.match_info.get("name", ""))
    icon_file = ICONS_DIR / name
    if ICONS_DIR.exists() and icon_file.is_file() and icon_file.parent.resolve() == ICONS_DIR.resolve():
        return web.FileResponse(icon_file, headers={"Content-Type": "image/svg+xml"})
    raise web.HTTPNotFound()


async def websocket_handler(request):
    ws = web.WebSocketResponse(max_msg_size=((MAX_FILE_BYTES * 4) // 3) + 10 * 1024 * 1024)
    await ws.prepare(request)
    connected_websockets.add(ws)
    print("[*] Phone connected")
    try:
        async for msg in ws:
            if msg.type != web.WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
                action = data.get("action")
                if action == "drag":
                    thumb = data.get("thumb", "")
                    img_bytes = base64.b64decode(thumb.split(",", 1)[-1]) if thumb else b""
                    signals.drag_update.emit(
                        float(data.get("progress", 0.0)),
                        float(data.get("glow", 0.0)),
                        float(data.get("y", 0.5)),
                        img_bytes,
                        data.get("filename", "file"),
                    )
                elif action == "cancel":
                    signals.drag_cancelled.emit()
                elif action == "clipboard":
                    text = str(data.get("text", ""))
                    if len(text) > 2_000_000:
                        await ws.send_json({"status": "error", "message": "Clipboard text is too large"})
                        continue
                    signals.clipboard_received.emit(text)
                    await ws.send_json({"status": "clipboard_copied"})
                elif action == "drop":
                    filename = safe_filename(data.get("filename", "transferred_file"))
                    encoded = data.get("file_data", "")
                    file_bytes = base64.b64decode(encoded.split(",", 1)[-1], validate=True)
                    if len(file_bytes) > MAX_FILE_BYTES:
                        await ws.send_json({"status": "error", "message": "File larger than 1 GB"})
                        continue
                    desktop = get_desktop_dir()
                    save_path = unique_path(desktop, filename)
                    save_path.write_bytes(file_bytes)
                    signals.file_saved.emit(save_path.name)
                    await ws.send_json(
                        {"status": "saved", "filename": save_path.name, "path": str(save_path)}
                    )
            except Exception as exc:
                print(f"[!] Transfer error: {exc}")
                try:
                    await ws.send_json({"status": "error", "message": str(exc)})
                except Exception:
                    pass
    finally:
        connected_websockets.discard(ws)
        print("[-] Phone disconnected")
    return ws


def get_local_ip():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        sock.close()


def run_server():
    global main_event_loop
    loop = asyncio.new_event_loop()
    main_event_loop = loop
    asyncio.set_event_loop(loop)

    app = web.Application()
    app.router.add_get("/", index_handler)
    app.router.add_get("/icons/{name}", icon_handler)
    app.router.add_get("/ws", websocket_handler)

    runner = web.AppRunner(app)
    loop.run_until_complete(runner.setup())
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    loop.run_until_complete(site.start())

    ip = get_local_ip()
    print(f"\nFile Portal running. Open on phone: http://{ip}:{PORT}")
    print(f"Desktop folder: {get_desktop_dir()}")
    print(f"Icons folder: {ICONS_DIR}\n")
    loop.run_forever()


if __name__ == "__main__":
    server_thread = threading.Thread(target=run_server, daemon=True)
    server_thread.start()

    qt_app = QApplication(sys.argv)
    screen_geom = QApplication.primaryScreen().geometry()

    edge_glow = RightEdgeGlow()
    overlay = DesktopPortalOverlay(edge_glow)
    drop_zone = RightShiftDropZone()

    # The Qt drop target handles Explorer drags directly; no global mouse polling/hook.
    signals.pc_file_dropped.connect(
        lambda p: threading.Thread(
            target=send_file_to_web_clients, args=(Path(p),), daemon=True
        ).start()
    )
    clipboard_receiver = ClipboardReceiver()
    signals.clipboard_received.connect(clipboard_receiver.set_text)

    exit_code = qt_app.exec()
    sys.exit(exit_code)
"""Testes sem hardware: ydotoold e Hyprland sao simulados por sockets.

Rodar: python3 -m unittest discover tests   (a parte da UI precisa de DISPLAY)
"""

import json
import os
import queue
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import engine  # noqa: E402
from engine import ClickError, ClickJob, Clicker, Mouse, Pointer  # noqa: E402
from hyprland import Hyprland  # noqa: E402


class FakeHyprland:
    """Aceita so a sintaxe Lua ou so a antiga, como o Hyprland de verdade."""

    def __init__(self, runtime, lua):
        self.lua, self.accepted = lua, []
        self.client = {
            "address": "0xabc", "class": "Autoclicker", "floating": False, "pinned": False,
            "fullscreen": 0, "at": [100, 100], "size": [400, 300],
        }
        path = Path(runtime, "hypr", "sig")
        path.mkdir(parents=True)
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path / ".socket.sock"))
        self.server.listen()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            with connection:
                connection.sendall(self._reply(connection.recv(4096).decode()).encode())

    def _reply(self, command):
        if command == "cursorpos":
            return "640, 360"
        if command == "j/clients":
            return json.dumps([{"class": "foot"}, self.client])
        if command == "j/activeworkspace":
            return '{"id": 3, "name": "3"}'
        action = command.removeprefix("dispatch ")
        if action.startswith("hl.dsp.") != self.lua:
            return "Invalid dispatcher"
        self.accepted.append(action)
        if "float" in action:
            self.client["floating"] = True
        if "pin" in action:
            self.client["pinned"] = not self.client["pinned"]
        if "fullscreen" in action:
            self.client["fullscreen"] ^= 1
        return "ok"


class Base(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runtime = temporary.name
        environment = mock.patch.dict(os.environ, {
            "XDG_RUNTIME_DIR": self.runtime, "XDG_CONFIG_HOME": f"{self.runtime}/config",
        })
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("HYPRLAND_INSTANCE_SIGNATURE", "YDOTOOL_SOCKET", "WAYLAND_DISPLAY"):
            os.environ.pop(name, None)
        self.daemon = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.daemon.bind(f"{self.runtime}/.ydotool_socket")
        self.addCleanup(self.daemon.close)
        self.received = []
        threading.Thread(target=self._receive, daemon=True).start()

    def _receive(self):
        while True:
            try:
                data = self.daemon.recv(64)
            except OSError:
                return
            _, _, kind, code, value = struct.unpack("llHHi", data)
            if kind == engine.EV_KEY:
                self.received.append((code, value, time.monotonic()))

    def buttons(self):
        time.sleep(0.05)
        return [(code, value) for code, value, _ in self.received]

    def use_hyprland(self, lua=True):
        os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "sig"
        fake = FakeHyprland(self.runtime, lua)
        self.addCleanup(fake.server.close)
        return fake


class ClickerTest(Base):
    def run_job(self, job, seconds=None):
        events = queue.Queue()
        clicker = Clicker(Mouse(), Pointer(Hyprland()), events)
        clicker.start(job)
        if seconds is None:
            self.assertEqual(events.get(timeout=5), ("finished", None))
        else:
            time.sleep(seconds)
            clicker.stop()
        return clicker

    def test_repeat_and_button(self):
        self.run_job(ClickJob(0.01, button="right", count=2, repeat=3))
        self.assertEqual(self.buttons(), [(0x111, 1), (0x111, 0)] * 6)

    def test_rate_matches_interval(self):
        clicker = self.run_job(ClickJob(0.1), seconds=1.05)
        self.assertIn(clicker.clicks, (10, 11))

    def test_stop_is_quick_and_releases_button(self):
        clicker = self.run_job(ClickJob(3600), seconds=0.01)
        self.assertFalse(clicker._thread.is_alive())
        self.assertEqual(self.buttons()[-1][1], 0)

    def test_sequence_moves_before_each_click(self):
        fake = self.use_hyprland()
        steps = [{"x": 1, "y": 2, "button": "left", "delay": 0},
                 {"x": -3, "y": 4, "button": "middle", "delay": 50}]
        self.run_job(ClickJob(0.01, repeat=2, steps=steps))
        self.assertEqual(fake.accepted, [
            "hl.dsp.cursor.move({ x = 1, y = 2 })", "hl.dsp.cursor.move({ x = -3, y = 4 })",
        ] * 2)
        self.assertEqual(self.buttons(), [(0x110, 1), (0x110, 0), (0x112, 1), (0x112, 0)] * 2)

    def test_daemon_missing_is_reported(self):
        os.environ["YDOTOOL_SOCKET"] = f"{self.runtime}/nada"
        with mock.patch.object(engine.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaises(ClickError):
                Mouse().click("left")


class HyprlandTest(Base):
    def test_both_syntaxes(self):
        for lua in (True, False):
            with self.subTest(lua=lua), tempfile.TemporaryDirectory() as runtime:
                os.environ.update(XDG_RUNTIME_DIR=runtime, HYPRLAND_INSTANCE_SIGNATURE="sig")
                fake = FakeHyprland(runtime, lua)
                hyprland = Hyprland()
                self.assertEqual(hyprland.cursor_pos(), (640, 360))
                self.assertTrue(hyprland.move_cursor(5, 6))
                self.assertTrue(hyprland.minimize("0xabc"))
                hyprland.restore("0xabc")
                self.assertIn("special:minimized", fake.accepted[1])
                self.assertIn("3", fake.accepted[2])
                fake.server.close()


class FakeDevice:
    """Dispositivo evdev de mentira: um pipe acorda o seletor."""

    def __init__(self, path, name, keys):
        self.path, self.name, self.keys = path, name, keys
        self.pending = []
        self.gone = self.closed = False
        self.reader, self.writer = os.pipe()

    def fileno(self):
        return self.reader

    def capabilities(self):
        return {engine.EV_KEY: self.keys}

    def press(self, code):
        self.pending += [mock.Mock(type=1, code=code, value=v) for v in (1, 2, 0)]
        os.write(self.writer, b"x")

    def unplug(self):
        self.gone = True
        os.write(self.writer, b"x")

    def read(self):
        os.read(self.reader, 1)
        if self.gone:
            raise OSError("sem dispositivo")
        events, self.pending = self.pending, []
        return events

    def close(self):
        self.closed = True


@unittest.skipIf(engine.ecodes is None, "precisa do python-evdev")
class ListenerTest(Base):
    def test_keyboard_mouse_and_hotplug(self):
        codes = engine.ecodes
        letters = [codes.KEY_A, codes.KEY_Z]
        devices = {d.path: d for d in (
            FakeDevice("k1", "Teclado", letters), FakeDevice("m1", "Mouse", [0x110]),
            FakeDevice("y1", "ydotoold virtual device", letters + [0x110]),
        )}
        events = queue.Queue()
        pointer = mock.Mock()
        pointer.position.return_value = (7, 8)
        with mock.patch.object(engine, "list_devices", lambda: list(devices)), \
                mock.patch.object(engine, "InputDevice", devices.get), \
                mock.patch.object(engine, "RESCAN_SECONDS", 0.1):
            listener = engine.InputListener(pointer, events)
            listener.start()
            devices["k1"].press(codes.KEY_F6)
            self.assertEqual(events.get(timeout=2), ("key", ["F6"]))
            self.assertTrue(devices["y1"].closed)

            listener.set_watch_mouse(True)
            time.sleep(0.5)
            devices["m1"].press(0x110)
            self.assertEqual(events.get(timeout=2)[:3], ("mouse", "left", (7, 8)))

            devices["k1"].unplug()
            del devices["k1"]
            self.assertEqual(events.get(timeout=2), ("no_keyboard",))
            devices["k2"] = FakeDevice("k2", "Outro teclado", letters)
            time.sleep(0.5)
            devices["k2"].press(codes.KEY_F8)
            self.assertEqual(events.get(timeout=2), ("key", ["F8"]))
            self.assertTrue(events.empty())
            listener.stop()
            time.sleep(0.4)


@unittest.skipUnless(os.environ.get("DISPLAY"), "precisa de um servidor X")
class WindowTest(Base):
    def open(self):
        import tkinter as tk

        import autoclicker
        autoclicker.CONFIG_PATH = Path(self.runtime, "config", "config.json")
        self.root = tk.Tk(className="autoclicker")
        app = autoclicker.AutoClickerApp(self.root)
        app.listener.stop()
        app.listener.start = lambda: None
        self.pump(0.5)
        return app

    def pump(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.005)

    def test_window_buttons_on_hyprland(self):
        fake = self.use_hyprland()
        app = self.open()
        self.assertTrue(fake.client["floating"])
        app.max_btn.event_generate("<ButtonRelease-1>", x=5, y=5)
        self.assertTrue(app.maximized)
        app.max_btn.event_generate("<ButtonRelease-1>", x=5, y=5)
        self.assertFalse(app.maximized)
        with mock.patch("autoclicker.subprocess.Popen") as notify:
            app.min_btn.event_generate("<ButtonRelease-1>", x=5, y=5)
        notify.assert_called_once()
        self.assertIn("special:minimized", fake.accepted[-1])
        app.events.put(("show",))
        self.pump(0.1)
        self.assertIn('workspace = "3"', fake.accepted[-2])
        app.vars["topmost"].set(True)
        self.assertTrue(fake.client["pinned"])
        app.close_btn.event_generate("<ButtonRelease-1>", x=5, y=5)

    def test_hotkey_pick_record_and_saved_config(self):
        self.use_hyprland()
        app = self.open()
        app.listener.set_watch_mouse = lambda enabled: None
        app._toggle_hotkey_capture()
        app._on_key(["F8"])
        self.assertEqual(app.vars["hotkey"].get(), "F8")

        app._toggle_pick()
        app._on_mouse("left", (150, 150), 0)  # dentro da nossa janela: ignora
        self.assertEqual(app.capture, "pick")
        app._on_mouse("left", (900, 50), 0)
        self.assertEqual(app._build_job().position, (900, 50))

        app._toggle_record()
        app._on_mouse("left", (700, 10), 10.0)
        app._on_mouse("right", (800, 20), 10.5)
        app._on_key(["F8"])
        self.assertEqual([step["delay"] for step in app._build_job().steps], [0, 500])

        app.vars["repeat_mode"].set("count")
        app.vars["repeat_count"].set("1")
        app._on_key(["F8"])
        self.assertTrue(app.clicker.running)
        self.pump(1)
        self.assertFalse(app.clicker.running)
        self.assertEqual(app.clicker.clicks, 2)
        app.on_close()

        app = self.open()
        self.assertEqual(app.vars["hotkey"].get(), "F8")
        self.assertEqual(len(app.steps), 2)
        app.on_close()

    def test_invalid_input_does_not_start(self):
        app = self.open()
        app.vars["milliseconds"].set("abc")
        app.start_clicking()
        self.assertFalse(app.clicker.running)
        self.assertIn("inválido", app.status_label.cget("text"))
        app.on_close()

    def test_x11_pointer(self):
        app = self.open()
        app.pointer.move(33, 44)
        self.assertEqual(app.pointer.position(), (33, 44))
        app.on_close()


if __name__ == "__main__":
    unittest.main()

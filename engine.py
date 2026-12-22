"""Entrada e saida do AutoClicker: clicar, mover o cursor e escutar teclas.

Nada aqui toca no Tkinter; os eventos chegam na UI por uma fila.
"""

import ctypes
import os
import random
import selectors
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field

try:
    from evdev import InputDevice, ecodes, list_devices
except ImportError:
    InputDevice = ecodes = list_devices = None

# Codigos do kernel (linux/input-event-codes.h)
EV_SYN, EV_KEY = 0, 1
BUTTON_CODES = {"left": 0x110, "right": 0x111, "middle": 0x112}
CODE_BUTTONS = {code: name for name, code in BUTTON_CODES.items()}

# Tempo com o botao pressionado. Um clique instantaneo pode passar
# despercebido em jogos, que so leem o mouse uma vez por quadro.
MAX_HOLD = 0.025
RESCAN_SECONDS = 3


class ClickError(Exception):
    """Nao foi possivel clicar; a mensagem e' mostrada ao usuario."""


class Mouse:
    """Clica pelo ydotoold, mandando os eventos direto para o socket dele.

    Abrir um processo `ydotool` por clique limitava a velocidade e somava
    ~50 ms a cada intervalo. O comando continua como plano B.
    """

    def __init__(self):
        self._sock = None

    def _socket_path(self):
        if path := os.environ.get("YDOTOOL_SOCKET"):
            return path
        if runtime := os.environ.get("XDG_RUNTIME_DIR"):
            path = f"{runtime}/.ydotool_socket"
            if os.path.exists(path):
                return path
        return "/tmp/.ydotool_socket"

    def _connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.settimeout(1)
        try:
            sock.connect(self._socket_path())
        except OSError:
            sock.close()
            return False
        self._sock = sock
        return True

    def _emit(self, code, value):
        # struct input_event: timeval (2 longs), type, code, value
        self._sock.send(struct.pack("llHHi", 0, 0, EV_KEY, code, value))
        self._sock.send(struct.pack("llHHi", 0, 0, EV_SYN, 0, 0))

    def click(self, button, count=1, hold=MAX_HOLD):
        for index in range(count):
            if index:
                time.sleep(hold)
            self._click_once(button, hold)

    def _click_once(self, button, hold):
        code = BUTTON_CODES[button]
        if self._sock or self._connect():
            try:
                self._emit(code, 1)
                time.sleep(hold)
                self._emit(code, 0)
                return
            except OSError:  # ydotoold reiniciou: tenta reconectar uma vez
                self.close()
                if self._connect():
                    try:
                        self._emit(code, 1)
                        time.sleep(hold)
                        self._emit(code, 0)
                        return
                    except OSError:
                        self.close()
        try:
            result = subprocess.run(
                ["ydotool", "click", hex(0xC0 | (code & 0xF))], capture_output=True
            )
        except FileNotFoundError:
            raise ClickError("Erro: ydotool não encontrado (rode ./install.sh)") from None
        if result.returncode != 0:
            raise ClickError("Erro: o serviço ydotoold não está rodando")

    def close(self):
        if self._sock:
            self._sock.close()
            self._sock = None


class Pointer:
    """Le e muda a posicao do cursor (Hyprland ou X11 nativo).

    Em outros compositores Wayland nao existe um jeito confiavel de fazer
    isso, entao `available` fica False e a UI desativa as opcoes.
    """

    def __init__(self, hyprland):
        self.hyprland = hyprland
        self._x11 = self._display = self._root = None
        self._lock = threading.Lock()
        if (
            not hyprland.available
            and os.environ.get("DISPLAY")
            and not os.environ.get("WAYLAND_DISPLAY")
        ):
            self._open_x11()

    def _open_x11(self):
        try:
            x11 = ctypes.CDLL("libX11.so.6")
        except OSError:
            return
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XWarpPointer.argtypes = (
            [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
            + [ctypes.c_int] * 2 + [ctypes.c_uint] * 2 + [ctypes.c_int] * 2
        )
        x11.XQueryPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + [ctypes.c_void_p] * 7
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        display = x11.XOpenDisplay(None)
        if display:
            self._x11, self._display = x11, display
            self._root = x11.XDefaultRootWindow(display)

    @property
    def available(self):
        return self.hyprland.available or self._display is not None

    def position(self):
        if self.hyprland.available:
            return self.hyprland.cursor_pos()
        if self._display is None:
            return None
        window = ctypes.c_ulong()
        x, y, ignored = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        ref = ctypes.byref
        with self._lock:
            self._x11.XQueryPointer(
                self._display, self._root, ref(window), ref(window),
                ref(x), ref(y), ref(ignored), ref(ignored), ref(ignored),
            )
        return x.value, y.value

    def move(self, x, y):
        if self.hyprland.available:
            if not self.hyprland.move_cursor(x, y):
                raise ClickError("Erro: o Hyprland recusou mover o cursor")
        elif self._display is not None:
            with self._lock:
                self._x11.XWarpPointer(self._display, 0, self._root, 0, 0, 0, 0, x, y)
                self._x11.XSync(self._display, 0)
        else:
            raise ClickError("Erro: mover o cursor não é suportado neste ambiente")


@dataclass
class ClickJob:
    interval: float  # segundos
    jitter: float = 0.0  # segundos, para mais ou para menos
    button: str = "left"
    count: int = 1  # 1 = simples, 2 = duplo, 3 = triplo
    repeat: int = 0  # 0 = ate parar
    position: tuple = None  # (x, y) ou None = local atual
    # Sequencia gravada: [{"x", "y", "button", "delay" em ms}, ...]
    steps: list = field(default_factory=list)


class Clicker:
    """Roda um ClickJob numa thread. Cada execucao tem seu proprio evento
    de parada, entao parar e iniciar rapido nao deixa duas ativas."""

    def __init__(self, mouse, pointer, events):
        self.mouse, self.pointer, self.events = mouse, pointer, events
        self.clicks = 0
        self._stop = None
        self._thread = None

    @property
    def running(self):
        return self._stop is not None and not self._stop.is_set()

    def start(self, job):
        self.stop()
        self.clicks = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(job, self._stop), daemon=True)
        self._thread.start()

    def stop(self):
        """Para e espera o botao do mouse ser solto."""
        if self._stop:
            self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    def _run(self, job, stop):
        error = None
        try:
            self._loop(job, stop)
        except ClickError as exc:
            error = str(exc)
        if not stop.is_set():  # terminou sozinho (repeticoes ou erro)
            stop.set()
            self.events.put(("finished", error))

    def _loop(self, job, stop):
        hold = min(MAX_HOLD, job.interval / (2 * job.count))
        done = 0
        due = time.monotonic()
        while not stop.is_set():
            if job.steps:
                if not self._play(job.steps, stop):
                    return
                due = time.monotonic()  # a pausa conta do fim da sequencia
            else:
                if job.position:
                    self.pointer.move(*job.position)
                self.mouse.click(job.button, job.count, hold)
                self.clicks += 1
            done += 1
            if job.repeat and done >= job.repeat:
                return
            wait = job.interval + random.uniform(-job.jitter, job.jitter)
            # Agenda pelo relogio, e nao "clicar e dormir", para o tempo do
            # clique nao se somar ao intervalo. Se atrasou, nao acumula.
            due = max(due + max(0.001, wait), time.monotonic())
            stop.wait(due - time.monotonic())

    def _play(self, steps, stop):
        for step in steps:
            if stop.wait(step["delay"] / 1000):
                return False
            self.pointer.move(step["x"], step["y"])
            time.sleep(0.01)  # deixa a janela alvo perceber o movimento
            self.mouse.click(step["button"])
            self.clicks += 1
        return True


class InputListener:
    """Le teclado (sempre) e mouse (so quando `watch_mouse`) via evdev.

    Publica na fila: ("key", [nomes]), ("mouse", botao, posicao, instante)
    e ("no_keyboard",).
    """

    def __init__(self, pointer, events):
        self.pointer, self.events = pointer, events
        self.watch_mouse = False
        self._stop = threading.Event()
        self._devices = {}  # caminho -> InputDevice
        self._ignored = set()

    @property
    def available(self):
        return InputDevice is not None

    def start(self):
        if self.available:
            threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self._stop.set()

    def set_watch_mouse(self, enabled):
        self.watch_mouse = enabled

    @staticmethod
    def _kind(device):
        # O ydotoold cria um dispositivo virtual: escuta-lo faria o
        # programa reagir aos cliques que ele mesmo gera.
        if "ydotool" in device.name.lower():
            return None
        keys = device.capabilities().get(EV_KEY, [])
        if ecodes.KEY_A in keys and ecodes.KEY_Z in keys:
            return "keyboard"
        return "mouse" if BUTTON_CODES["left"] in keys else None

    def _scan(self, selector):
        """Abre dispositivos novos (teclado pode ser plugado depois)."""
        paths = set(list_devices())
        self._ignored &= paths
        for path in paths - self._ignored - set(self._devices):
            try:
                device = InputDevice(path)
                kind = self._kind(device)
            except OSError:
                continue  # sem permissao ainda; tenta na proxima varredura
            if kind is None or (kind == "mouse" and not self.watch_mouse):
                device.close()
                if kind is None:
                    self._ignored.add(path)
                continue
            self._devices[path] = device
            selector.register(device, selectors.EVENT_READ, kind)

    def _drop(self, selector, device):
        selector.unregister(device)
        self._devices.pop(device.path, None)
        device.close()

    def _loop(self):
        selector = selectors.DefaultSelector()
        warned = False
        watching = False
        next_scan = 0
        while not self._stop.is_set():
            if self.watch_mouse != watching or time.monotonic() >= next_scan:
                watching = self.watch_mouse
                next_scan = time.monotonic() + RESCAN_SECONDS
                if not watching:
                    for key in list(selector.get_map().values()):
                        if key.data == "mouse":
                            self._drop(selector, key.fileobj)
                self._scan(selector)
                has_keyboard = any(k.data == "keyboard" for k in selector.get_map().values())
                if not has_keyboard and not warned:
                    self.events.put(("no_keyboard",))
                warned = not has_keyboard
            for key, _ in selector.select(timeout=0.2):
                try:
                    for event in key.fileobj.read():
                        if event.type == EV_KEY and event.value == 1:
                            self._publish(event.code)
                except BlockingIOError:
                    continue
                except OSError:  # desconectado
                    self._drop(selector, key.fileobj)
        for device in list(self._devices.values()):
            self._drop(selector, device)

    def _publish(self, code):
        if code in CODE_BUTTONS:
            if self.watch_mouse:
                position = self.pointer.position()
                self.events.put(("mouse", CODE_BUTTONS[code], position, time.monotonic()))
            return
        names = ecodes.KEY.get(code)
        if names:
            names = [names] if isinstance(names, str) else list(names)
            self.events.put(("key", [name.removeprefix("KEY_") for name in names]))

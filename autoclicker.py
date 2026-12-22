#!/usr/bin/env python3
"""
AutoClicker - clone do GS Auto Clicker para Linux (Wayland/X11).

Este arquivo e' a interface (Tkinter). Os cliques e a leitura de teclado
ficam em engine.py e a integracao com o Hyprland em hyprland.py.

Requisitos de sistema (uma vez so): rode ./install.sh (ver README.md).
"""

import json
import os
import queue
import socket
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from engine import ClickJob, Clicker, InputListener, Mouse, Pointer
from hyprland import Hyprland

DRAG_POLL_MS = 10
EVENT_POLL_MS = 15
STATUS_POLL_MS = 100

TITLEBAR_BG = "#2b2b2b"
TITLEBAR_FG = "#ffffff"
RED, GREEN, ORANGE = "#c62828", "#2e7d32", "#b45f06"

BUTTONS = {"Esquerdo": "left", "Direito": "right", "Meio": "middle"}
CLICK_TYPES = {"Simples": 1, "Duplo": 2, "Triplo": 3}

CONFIG_PATH = (
    Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    / "autoclicker" / "config.json"
)
DEFAULTS = {
    "hours": "0", "minutes": "0", "seconds": "0", "milliseconds": "100",
    "jitter_on": False, "jitter": "10",
    "button": "Esquerdo", "click_type": "Simples",
    "repeat_mode": "forever", "repeat_count": "10",
    "position_mode": "current", "x": "0", "y": "0",
    "hotkey": "F6", "topmost": False,
}
CHOICES = {
    "button": BUTTONS, "click_type": CLICK_TYPES,
    "repeat_mode": ("forever", "count"),
    "position_mode": ("current", "fixed", "sequence"),
}


def load_config():
    """Devolve (configuracoes, sequencia), ignorando valores invalidos."""
    try:
        saved = json.loads(CONFIG_PATH.read_text())
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    config = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        value = saved.get(key)
        if type(value) is type(default) and value in CHOICES.get(key, (value,)):
            config[key] = value
    steps = []
    try:
        for step in saved.get("steps", []):
            if step["button"] in BUTTONS.values():
                steps.append({
                    "x": int(step["x"]), "y": int(step["y"]),
                    "button": step["button"], "delay": max(0, int(step["delay"])),
                })
    except (TypeError, KeyError, ValueError):
        steps = []
    return config, steps


class AutoClickerApp:
    def __init__(self, root, instance_socket=None):
        self.root = root
        self.hyprland = Hyprland()
        self.pointer = Pointer(self.hyprland)
        # Tudo que vem de outras threads chega por esta fila: o Tkinter so
        # pode ser usado com seguranca na thread principal.
        self.events = queue.Queue()
        self.clicker = Clicker(Mouse(), self.pointer, self.events)
        self.listener = InputListener(self.pointer, self.events)

        config, self.steps = load_config()
        self.vars = {
            key: (tk.BooleanVar if isinstance(value, bool) else tk.StringVar)(value=value)
            for key, value in config.items()
        }
        # O que o proximo evento de teclado/mouse significa:
        # None, "hotkey", "pick" ou "record".
        self.capture = None
        self.last_record_time = None
        self.maximized = False
        self.minimize_notified = False
        self.drag = None

        root.title("AutoClicker")
        root.configure(bg=TITLEBAR_BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        # Em compositores de tiles, o tipo "dialog" faz a janela abrir
        # flutuando, no tamanho certo, sem precisar de regra na config.
        if any(os.environ.get(v) for v in ("HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK", "I3SOCK")):
            root.attributes("-type", "dialog")

        self._build_ui()
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())

        self.vars["topmost"].trace_add("write", lambda *_: self._apply_topmost())
        root.after(250, self._after_map)
        root.after(EVENT_POLL_MS, self._poll_events)
        root.after(STATUS_POLL_MS, self._poll_status)
        if instance_socket:
            threading.Thread(
                target=self._serve_instance, args=(instance_socket,), daemon=True
            ).start()
        self.listener.start()
        if not self.listener.available:
            self._set_status("Sem python-evdev: tecla de atalho desativada", ORANGE)

    # ---------------- UI ----------------

    def _build_ui(self):
        ttk.Style().theme_use("clam")
        self._build_title_bar()
        body = ttk.Frame(self.root, padding=10)
        body.pack(side="top", fill="both", expand=True)
        body.columnconfigure((0, 1), weight=1, uniform="col")

        def section(title, row, column=0, span=2):
            frame = ttk.LabelFrame(body, text=title, padding=(10, 6))
            frame.grid(row=row, column=column, columnspan=span, sticky="nsew", padx=3, pady=4)
            body.rowconfigure(row, weight=1)
            return frame

        self._build_interval(section("Intervalo entre cliques", 0))
        self._build_click_options(section("Opções de clique", 1, 0, 1))
        self._build_repeat(section("Repetição", 1, 1, 1))
        self._build_position(section("Posição do cursor", 2))

        self.start_btn = ttk.Button(body, command=self.start_clicking)
        self.start_btn.grid(row=3, column=0, sticky="nsew", padx=3, pady=4, ipady=6)
        self.stop_btn = ttk.Button(body, command=self.stop_clicking)
        self.stop_btn.grid(row=3, column=1, sticky="nsew", padx=3, pady=4, ipady=6)
        self.hotkey_btn = ttk.Button(body, command=self._toggle_hotkey_capture)
        self.hotkey_btn.grid(row=4, column=0, sticky="nsew", padx=3, pady=4)
        if not self.listener.available:
            self.hotkey_btn.state(["disabled"])
        ttk.Checkbutton(body, text="Sempre no topo", variable=self.vars["topmost"]).grid(
            row=4, column=1, sticky="w", padx=10
        )

        footer = ttk.Frame(body)
        footer.grid(row=5, column=0, columnspan=2, sticky="we", padx=3, pady=(4, 0))
        self.status_label = ttk.Label(footer, text="Parado", foreground=RED)
        self.status_label.pack(side="left")
        self.count_label = ttk.Label(footer, text="Cliques: 0")
        self.count_label.pack(side="right")
        self._refresh()

    def _number(self, parent, key, width=6, minimum=0, maximum=99999):
        return ttk.Spinbox(
            parent, textvariable=self.vars[key], width=width, from_=minimum, to=maximum
        )

    def _build_interval(self, frame):
        fields = (("hours", "horas"), ("minutes", "min"),
                  ("seconds", "seg"), ("milliseconds", "ms"))
        for index, (key, label) in enumerate(fields):
            self._number(frame, key).grid(row=0, column=index * 2, pady=2)
            ttk.Label(frame, text=label).grid(row=0, column=index * 2 + 1, padx=(4, 12))
        ttk.Checkbutton(
            frame, text="Variação aleatória de ±", variable=self.vars["jitter_on"]
        ).grid(row=1, column=0, columnspan=6, sticky="e", pady=(4, 2), padx=(0, 8))
        self._number(frame, "jitter").grid(row=1, column=6, pady=(4, 2))
        ttk.Label(frame, text="ms").grid(row=1, column=7, padx=(4, 12), pady=(4, 2))

    def _build_click_options(self, frame):
        for row, (label, key, values) in enumerate((
            ("Botão do mouse:", "button", BUTTONS),
            ("Tipo de clique:", "click_type", CLICK_TYPES),
        )):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Combobox(
                frame, textvariable=self.vars[key], values=list(values),
                state="readonly", width=10,
            ).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=3)

    def _build_repeat(self, frame):
        mode = self.vars["repeat_mode"]
        ttk.Radiobutton(frame, text="Repetir", variable=mode, value="count").grid(
            row=0, column=0, sticky="w", pady=3
        )
        self._number(frame, "repeat_count", minimum=1).grid(row=0, column=1, padx=6)
        ttk.Label(frame, text="vezes").grid(row=0, column=2)
        ttk.Radiobutton(frame, text="Repetir até parar", variable=mode, value="forever").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=3
        )

    def _build_position(self, frame):
        mode = self.vars["position_mode"]
        ttk.Radiobutton(frame, text="Local atual", variable=mode, value="current").grid(
            row=0, column=0, sticky="w", pady=3
        )
        fixed = ttk.Radiobutton(frame, text="Ponto fixo", variable=mode, value="fixed")
        fixed.grid(row=1, column=0, sticky="w", pady=3)
        self.pick_btn = ttk.Button(frame, command=self._toggle_pick)
        self.pick_btn.grid(row=1, column=1, padx=8, sticky="we")
        point = ttk.Frame(frame)
        point.grid(row=1, column=2, sticky="w")
        entries = []
        for key in ("x", "y"):
            ttk.Label(point, text=key.upper()).pack(side="left", padx=(6, 3))
            entry = self._number(point, key, minimum=-99999)
            entry.pack(side="left")
            entries.append(entry)

        self.sequence_radio = ttk.Radiobutton(frame, variable=mode, value="sequence")
        self.sequence_radio.grid(row=2, column=0, sticky="w", pady=3)
        self.record_btn = ttk.Button(frame, command=self._toggle_record)
        self.record_btn.grid(row=2, column=1, padx=8, sticky="we")
        self.clear_btn = ttk.Button(frame, text="Limpar", command=self._clear_steps)
        self.clear_btn.grid(row=2, column=2, sticky="w", padx=(6, 0))

        if not self.pointer.available:
            # Fora do Hyprland/X11 nao da para saber nem mudar a posicao.
            mode.set("current")
            for widget in (fixed, self.sequence_radio, *entries):
                widget.state(["disabled"])

    def _build_title_bar(self):
        bar = tk.Frame(self.root, bg=TITLEBAR_BG, height=30)
        bar.pack(side="top", fill="x")
        bar.pack_propagate(False)
        title = tk.Label(bar, text="AutoClicker", bg=TITLEBAR_BG, fg=TITLEBAR_FG,
                         font=("Segoe UI", 10))
        title.pack(side="left", padx=10)

        def button(command, hover, symbol):
            """Botao desenhado (nao depende de a fonte ter o simbolo)."""
            canvas = tk.Canvas(bar, width=40, height=30, bg=TITLEBAR_BG, highlightthickness=0)
            canvas.pack(side="right")
            self._draw_symbol(canvas, symbol)
            canvas.bind("<Enter>", lambda e: canvas.config(bg=hover))
            canvas.bind("<Leave>", lambda e: canvas.config(bg=TITLEBAR_BG))
            # Age ao soltar, e so se ainda estiver em cima, como no Windows.
            canvas.bind(
                "<ButtonRelease-1>",
                lambda e: command() if 0 <= e.x < 40 and 0 <= e.y < 30 else None,
            )
            return canvas

        self.close_btn = button(self.on_close, "#e81123", "close")
        self.max_btn = button(self.toggle_maximize, "#3f3f3f", "maximize")
        self.min_btn = button(self.minimize, "#3f3f3f", "minimize")

        for widget in (bar, title):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<ButtonRelease-1>", self._stop_drag)
            widget.bind("<Double-Button-1>", lambda e: self.toggle_maximize())

    @staticmethod
    def _draw_symbol(canvas, symbol):
        canvas.delete("all")
        if symbol == "minimize":
            canvas.create_line(15, 15, 26, 15, fill=TITLEBAR_FG)
        elif symbol == "maximize":
            canvas.create_rectangle(15, 10, 25, 20, outline=TITLEBAR_FG)
        elif symbol == "restore":
            canvas.create_line(17, 12, 17, 9, 27, 9, 27, 19, 24, 19, fill=TITLEBAR_FG)
            canvas.create_rectangle(14, 12, 24, 22, outline=TITLEBAR_FG)
        else:
            canvas.create_line(15, 10, 26, 21, fill=TITLEBAR_FG)
            canvas.create_line(25, 10, 14, 21, fill=TITLEBAR_FG)

    def _set_status(self, text, color):
        self.status_label.config(text=text, foreground=color)

    def _refresh(self):
        """Atualiza textos e botoes conforme o estado atual."""
        hotkey = self.vars["hotkey"].get()
        running, capture = self.clicker.running, self.capture
        self.start_btn.config(text=f"Iniciar ({hotkey})")
        self.stop_btn.config(text=f"Parar ({hotkey})")
        self.hotkey_btn.config(
            text="Aperte uma tecla..." if capture == "hotkey" else f"Tecla de atalho: {hotkey}"
        )
        self.pick_btn.config(text="Cancelar" if capture == "pick" else "Escolher")
        self.record_btn.config(text="Terminar" if capture == "record" else "Gravar")
        self.sequence_radio.config(text=f"Sequência gravada ({len(self.steps)})")

        def enable(button, condition):
            button.state(["!disabled" if condition else "disabled"])

        can_capture = self.pointer.available and self.listener.available and not running
        enable(self.start_btn, not running and not capture)
        enable(self.stop_btn, running)
        enable(self.pick_btn, can_capture and capture in (None, "pick"))
        enable(self.record_btn, can_capture and capture in (None, "record"))
        enable(self.clear_btn, self.steps and not running and not capture)

    # ---------------- Janela: arrastar, maximizar, minimizar ----------------

    def _after_map(self):
        client = self.hyprland.window() if self.hyprland.available else None
        if client and not client.get("floating"):
            self.hyprland.set_floating(client["address"])
            self.root.geometry(f"{self.root.winfo_reqwidth()}x{self.root.winfo_reqheight()}")
        self._apply_topmost()

    def _apply_topmost(self):
        wanted = self.vars["topmost"].get()
        if self.hyprland.available:
            self.hyprland.set_pinned(wanted)
        else:
            self.root.attributes("-topmost", wanted)

    def toggle_maximize(self):
        self.drag = None
        if self.hyprland.available:
            client = self.hyprland.window()
            if not client:
                return
            self.hyprland.set_pinned(False)
            self.hyprland.toggle_maximize(client["address"])
            client = self.hyprland.window() or client
            self.maximized = bool(client.get("fullscreen"))
            if not self.maximized:
                self._apply_topmost()
        else:
            self.maximized = not self.root.attributes("-zoomed")
            self.root.attributes("-zoomed", self.maximized)
        self._draw_symbol(self.max_btn, "restore" if self.maximized else "maximize")

    def minimize(self):
        client = self.hyprland.window() if self.hyprland.available else None
        if not client:
            self.root.iconify()
            return
        self.hyprland.minimize(client["address"])
        if not self.minimize_notified:
            self.minimize_notified = True
            try:
                subprocess.Popen([
                    "notify-send", "-a", "AutoClicker", "AutoClicker minimizado",
                    "Para trazer de volta, abra o AutoClicker de novo pelo menu.",
                ])
            except OSError:
                pass

    def show(self):
        """Traz a janela de volta (chamado quando o app e' aberto de novo)."""
        client = self.hyprland.window() if self.hyprland.available else None
        if client:
            self.hyprland.restore(client["address"])
            self._apply_topmost()
        else:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()

    def _serve_instance(self, server):
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            connection.close()
            self.events.put(("show",))

    def _cursor(self):
        # No Hyprland a posicao vem do compositor: consultar via X11
        # enquanto a propria janela se move da coordenadas erradas
        # (a janela "teleporta").
        position = self.hyprland.cursor_pos() if self.hyprland.available else None
        return position or self.root.winfo_pointerxy()

    def _start_drag(self, _event):
        scale = 1.0
        client = self.hyprland.window() if self.hyprland.available else None
        # Pergunta o estado real: um atalho do compositor pode ter
        # maximizado ou restaurado a janela sem passar pelo nosso botao.
        if client["fullscreen"] if client else self.root.attributes("-zoomed"):
            return
        if client:
            if not client.get("floating"):
                self.hyprland.set_floating(client["address"])
            # Com escala no monitor, um pixel do Hyprland pode nao ser um
            # pixel do X11; converte para a janela acompanhar o mouse.
            elif client["size"][0]:
                scale = self.root.winfo_width() / client["size"][0]
        self.drag = (*self._cursor(), self.root.winfo_x(), self.root.winfo_y(), scale)
        self._drag_poll()

    def _stop_drag(self, _event):
        self.drag = None

    def _drag_poll(self):
        if not self.drag:
            return
        start_x, start_y, window_x, window_y, scale = self.drag
        x, y = self._cursor()
        if (x, y) != (start_x, start_y):
            self.root.geometry(
                f"+{window_x + round((x - start_x) * scale)}"
                f"+{window_y + round((y - start_y) * scale)}"
            )
        self.root.after(DRAG_POLL_MS, self._drag_poll)

    # ---------------- Eventos de teclado e mouse ----------------

    def _poll_events(self):
        try:
            while True:
                kind, *data = self.events.get_nowait()
                getattr(self, f"_on_{kind}")(*data)
        except queue.Empty:
            pass
        self.root.after(EVENT_POLL_MS, self._poll_events)

    def _poll_status(self):
        self.count_label.config(text=f"Cliques: {self.clicker.clicks}")
        self.root.after(STATUS_POLL_MS, self._poll_status)

    def _on_show(self):
        self.show()

    def _on_no_keyboard(self):
        self._set_status("Sem acesso ao teclado (grupo 'input'?)", ORANGE)

    def _on_finished(self, error):
        # Um "fim" antigo pode chegar depois de um novo inicio.
        if not self.clicker.running:
            self._set_status(error or "Concluído", RED if error else GREEN)
            self._refresh()

    def _on_key(self, names):
        is_hotkey = self.vars["hotkey"].get() in names
        if self.capture == "hotkey":
            if "ESC" not in names:
                self.vars["hotkey"].set(names[0])
            self._end_capture("Parado")
        elif self.capture == "pick":
            if "ESC" in names:
                self._end_capture("Parado")
            elif is_hotkey:
                self._pick(self.pointer.position())
        elif self.capture == "record":
            if is_hotkey:
                self._toggle_record()
        elif is_hotkey:
            self.toggle_clicking()

    def _on_mouse(self, button, position, when):
        if position is None or self._inside_window(*position):
            return
        if self.capture == "pick" and button == "left":
            self._pick(position)
        elif self.capture == "record":
            previous = self.last_record_time
            self.last_record_time = when
            self.steps.append({
                "x": position[0], "y": position[1], "button": button,
                "delay": 0 if previous is None else round((when - previous) * 1000),
            })
            self._set_record_status()
            self._refresh()

    def _inside_window(self, x, y):
        client = self.hyprland.window() if self.hyprland.available else None
        if client:
            (left, top), (width, height) = client["at"], client["size"]
        else:
            left, top = self.root.winfo_rootx(), self.root.winfo_rooty()
            width, height = self.root.winfo_width(), self.root.winfo_height()
        return left <= x < left + width and top <= y < top + height

    # ---------------- Capturas: atalho, ponto fixo, sequencia ----------------

    def _begin_capture(self, kind):
        self.capture = kind
        self.listener.set_watch_mouse(kind != "hotkey")
        self._refresh()

    def _end_capture(self, status):
        self.capture = None
        self.listener.set_watch_mouse(False)
        self._set_status(status, RED if status == "Parado" else GREEN)
        self._refresh()

    def _toggle_hotkey_capture(self):
        if self.capture == "hotkey":
            self._end_capture("Parado")
        elif not self.capture:
            self.stop_clicking()
            self._begin_capture("hotkey")
            self._set_status("Aperte a nova tecla de atalho (Esc cancela)", ORANGE)

    def _toggle_pick(self):
        if self.capture == "pick":
            self._end_capture("Parado")
            return
        self._begin_capture("pick")
        self._set_status(
            f"Clique no ponto, ou aponte e aperte {self.vars['hotkey'].get()}", ORANGE
        )

    def _pick(self, position):
        if position is None:
            return
        self.vars["x"].set(str(position[0]))
        self.vars["y"].set(str(position[1]))
        self.vars["position_mode"].set("fixed")
        self._end_capture(f"Ponto escolhido: {position[0]}, {position[1]}")

    def _toggle_record(self):
        if self.capture == "record":
            if self.steps:
                self.vars["position_mode"].set("sequence")
            self._end_capture(f"Sequência gravada: {len(self.steps)} clique(s)")
            return
        self.steps = []
        self.last_record_time = None
        self._begin_capture("record")
        self._set_record_status()

    def _set_record_status(self):
        self._set_status(
            f"Gravando: {len(self.steps)} clique(s). {self.vars['hotkey'].get()} termina", ORANGE
        )

    def _clear_steps(self):
        self.steps = []
        if self.vars["position_mode"].get() == "sequence":
            self.vars["position_mode"].set("current")
        self._refresh()

    # ---------------- Clicar ----------------

    def toggle_clicking(self):
        if self.clicker.running:
            self.stop_clicking()
        else:
            self.start_clicking()

    def _int(self, key, label, minimum=0):
        try:
            value = int(self.vars[key].get().strip() or 0)
        except ValueError:
            raise ValueError(f"Valor inválido em \"{label}\"") from None
        if value < minimum:
            raise ValueError(f"\"{label}\" precisa ser no mínimo {minimum}")
        return value

    def _build_job(self):
        """Monta o ClickJob a partir da tela; ValueError se algo for invalido."""
        total_ms = (
            self._int("hours", "horas") * 3_600_000
            + self._int("minutes", "min") * 60_000
            + self._int("seconds", "seg") * 1000
            + self._int("milliseconds", "ms")
        )
        job = ClickJob(
            interval=max(1, total_ms) / 1000,
            button=BUTTONS[self.vars["button"].get()],
            count=CLICK_TYPES[self.vars["click_type"].get()],
        )
        if self.vars["jitter_on"].get():
            job.jitter = self._int("jitter", "variação") / 1000
        if self.vars["repeat_mode"].get() == "count":
            job.repeat = self._int("repeat_count", "vezes", minimum=1)
        mode = self.vars["position_mode"].get()
        if mode == "fixed":
            job.position = (self._int("x", "X", -99999), self._int("y", "Y", -99999))
        elif mode == "sequence":
            if not self.steps:
                raise ValueError("Grave uma sequência antes de iniciar")
            job.steps = list(self.steps)
        return job

    def start_clicking(self):
        if self.clicker.running or self.capture:
            return
        try:
            job = self._build_job()
        except ValueError as error:
            self._set_status(str(error), RED)
            return
        self._save_config()
        self.clicker.start(job)
        self._set_status("Clicando...", GREEN)
        self._refresh()

    def stop_clicking(self):
        if self.clicker.running:
            self.clicker.stop()
            self._set_status("Parado", RED)
            self._refresh()

    # ---------------- Encerrar ----------------

    def _save_config(self):
        data = {key: var.get() for key, var in self.vars.items()}
        data["steps"] = self.steps
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            temporary = CONFIG_PATH.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False))
            temporary.replace(CONFIG_PATH)
        except OSError:
            pass  # sem salvar as preferencias, mas o programa segue

    def on_close(self):
        self.drag = None
        self.listener.stop()
        self.clicker.stop()
        self._save_config()
        self.root.destroy()


def claim_instance():
    """Garante uma unica janela. Devolve None se ja houver outra aberta,
    depois de pedir para ela aparecer."""
    # Socket abstrato: some sozinho quando o processo termina.
    address = f"\0autoclicker-{os.getuid()}"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(address)
        server.listen()
        return server
    except OSError:
        server.close()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(address)
    return None


def main():
    instance_socket = claim_instance()
    if instance_socket is None:
        return
    root = tk.Tk(className="autoclicker")
    AutoClickerApp(root, instance_socket)
    root.mainloop()


if __name__ == "__main__":
    main()

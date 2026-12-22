"""Integracao com o Hyprland pelo socket de controle (o mesmo do hyprctl).

Fala direto com o socket em vez de abrir um processo `hyprctl` por
consulta, o que deixa o arraste da janela e a leitura do cursor rapidos.

O Hyprland novo (configuracao em Lua) mudou a sintaxe dos dispatchers;
cada acao aqui tem a forma nova e a antiga, e a que funcionar e' lembrada.
"""

import json
import os
import socket

MINIMIZED_WORKSPACE = "special:minimized"
WINDOW_CLASS = "autoclicker"


class Hyprland:
    def __init__(self):
        self._lua = None  # None = ainda nao sabemos qual sintaxe vale
        self.path = None
        signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
        if signature:
            runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
            for base in (f"{runtime}/hypr", "/tmp/hypr"):
                path = f"{base}/{signature}/.socket.sock"
                if os.path.exists(path):
                    self.path = path
                    break

    @property
    def available(self):
        return self.path is not None

    def request(self, command):
        """Envia um comando e devolve a resposta ("" se falhar)."""
        if not self.path:
            return ""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.5)
                sock.connect(self.path)
                sock.sendall(command.encode())
                chunks = []
                while chunk := sock.recv(8192):
                    chunks.append(chunk)
            return b"".join(chunks).decode(errors="replace")
        except OSError:
            return ""

    def _json(self, command):
        try:
            return json.loads(self.request(f"j/{command}"))
        except ValueError:
            return None

    def _dispatch(self, lua, legacy):
        """Executa um dispatcher; devolve True se o Hyprland aceitou."""
        if self._lua is not False:
            if self.request(f"dispatch hl.dsp.{lua}").strip() == "ok":
                self._lua = True
                return True
        if self._lua is not True:
            if self.request(f"dispatch {legacy}").strip() == "ok":
                self._lua = False
                return True
        return False

    # ---------------- Cursor ----------------

    def cursor_pos(self):
        try:
            x, y = self.request("cursorpos").split(",")
            return int(x), int(y)
        except ValueError:
            return None

    def move_cursor(self, x, y):
        return self._dispatch(
            f"cursor.move({{ x = {x}, y = {y} }})", f"movecursor {x} {y}"
        )

    # ---------------- Janela do AutoClicker ----------------

    def window(self):
        """Dados da nossa janela (at, size, floating, ...) ou None."""
        for client in self._json("clients") or []:
            if client.get("class", "").lower() == WINDOW_CLASS:
                return client
        return None

    def set_floating(self, address):
        return self._dispatch(
            f'window.float({{ action = "set", window = "address:{address}" }})',
            f"setfloating address:{address}",
        )

    def toggle_maximize(self, address):
        # A forma antiga so age na janela em foco, por isso o foco antes.
        self.focus(address)
        return self._dispatch(
            f'window.fullscreen({{ mode = "maximized", action = "toggle", '
            f'window = "address:{address}" }})',
            "fullscreen 1",
        )

    def focus(self, address):
        return self._dispatch(
            f'focus({{ window = "address:{address}" }})',
            f"focuswindow address:{address}",
        )

    def set_pinned(self, wanted):
        """Fixa (ou solta) a janela por cima em todas as areas de trabalho."""
        client = self.window()
        if not client or bool(client.get("pinned")) == wanted:
            return
        address = client["address"]
        action = "set" if wanted else "unset"
        self._dispatch(
            f'window.pin({{ action = "{action}", window = "address:{address}" }})',
            f"pin address:{address}",
        )

    def minimize(self, address):
        # Hyprland nao tem "minimizar": o equivalente e' guardar a janela
        # numa area de trabalho especial. Janela fixada nao pode ser movida.
        self.set_pinned(False)
        return self._dispatch(
            f'window.move({{ workspace = "{MINIMIZED_WORKSPACE}", follow = false, '
            f'window = "address:{address}" }})',
            f"movetoworkspacesilent {MINIMIZED_WORKSPACE},address:{address}",
        )

    def restore(self, address):
        workspace = self._json("activeworkspace") or {}
        number = workspace.get("id", 1)
        target = str(number) if number > 0 else f"name:{workspace.get('name')}"
        self._dispatch(
            f'window.move({{ workspace = {json.dumps(target)}, '
            f'window = "address:{address}" }})',
            f"movetoworkspace {target},address:{address}",
        )
        self.focus(address)

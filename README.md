# AutoClicker

**[English](#english) | [Português](#português)**

![AutoClicker](docs/screenshot.png)

---

## English

A Linux autoclicker with a graphical interface, inspired by GS Auto Clicker
(Windows): set the interval between clicks in milliseconds and a hotkey to
toggle it on/off, and it works even while another window (or game) has
focus.

### Features

- **Interval** in hours, minutes, seconds and milliseconds, with an optional
  random variation (± ms).
- **Left, right or middle button**; single, double or triple click.
- **Repeat** a set number of times or until stopped.
- **Cursor position**: current location, a fixed point (picked on screen) or
  a **recorded sequence** of clicks, replayed with the original timing.
- **Global hotkey**, always on top, click counter, and settings remembered
  between runs.
- **Minimize, maximize and close buttons that work on tiling compositors**
  (made for Hyprland, e.g. the Caelestia shell).

### How it works

- **UI**: Tkinter, with its own title bar, since tiling compositors don't
  draw one. On Hyprland, sway and i3 the window asks to open floating.
- **Simulated clicks**: events are sent straight to the `ydotoold` socket
  ([`ydotool`](https://github.com/ReimuNotMoe/ydotool)), on X11 and Wayland.
- **Global hotkey and recording**: read from the input devices via
  [`python-evdev`](https://github.com/gvalkov/python-evdev), so they work
  without focus on the AutoClicker window.
- **Hyprland**: dragging, maximizing, minimizing and cursor position go
  through its control socket (both the Lua and the older syntax). Hyprland
  has no "minimize", so the window is moved to the special workspace
  `special:minimized`; **open AutoClicker again from the menu to bring it
  back**.

### Installation

```bash
git clone https://github.com/Felipe-Luvizotto/autoclicker.git
cd autoclicker
./install.sh
```

The `install.sh` script:

1. Installs system dependencies (`tk`, `python-evdev`, `ydotool`) —
   auto-detects Arch (`pacman`), Debian/Ubuntu (`apt`), Fedora (`dnf`) and
   openSUSE (`zypper`).
2. Adds your user to the `input` group (needed to read the keyboard and
   simulate clicks without running as root).
3. Enables the `ydotoold` service (`systemctl --user enable --now ydotool`).
4. Creates an "AutoClicker" shortcut in your application menu.

**After installing, log out and back in (or reboot)** — the `input`
group change only takes effect on new sessions.

#### Other distros / unsupported package managers

Install manually: `tk` (Python's Tcl/Tk bindings), `python-evdev` (or
`pip install --user evdev`), and `ydotool`. Then run steps 2-4 from
`install.sh` by hand (see the script).

### Updating

Run `git pull` in the folder you cloned and reopen AutoClicker.

### Usage

Open it from the application menu ("AutoClicker") or run `./run.sh`.

- **Hotkey**: click the button and press the key you want (default: `F6`;
  `Esc` cancels). It starts and stops from any window.
- **Fixed point**: click "Escolher", then click the target, or point at it
  and press the hotkey (which doesn't click anything).
- **Sequence**: click "Gravar", click wherever you want, and press the hotkey
  to finish. The interval becomes the pause between repetitions. Touchpad
  taps aren't recorded, only physical button presses.

Fixed point and sequence need Hyprland or native X11: other Wayland
compositors don't let programs read or set the cursor position.

### Requirements

- Linux (X11 or Wayland)
- Python 3
- `ydotool` + `ydotoold` running
- User in the `input` group

### License

MIT

---

## Português

Um autoclicker para Linux com interface grafica, inspirado no GS Auto Clicker
(Windows): defina o intervalo entre cliques em milissegundos e uma tecla de
atalho para ligar/desligar, e ela funciona mesmo com outra janela (ou jogo)
em foco.

### Funções

- **Intervalo** em horas, minutos, segundos e milissegundos, com variação
  aleatória opcional (± ms).
- **Botão esquerdo, direito ou do meio**; clique simples, duplo ou triplo.
- **Repetir** um número de vezes ou até parar.
- **Posição do cursor**: local atual, ponto fixo (escolhido na tela) ou uma
  **sequência gravada** de cliques, repetida com os tempos originais.
- **Tecla de atalho global**, sempre no topo, contador de cliques e
  configurações salvas entre uma abertura e outra.
- **Botões de minimizar, maximizar e fechar que funcionam em compositores de
  tiles** (feito para o Hyprland, por exemplo com o Caelestia Shell).

### Como funciona

- **Interface**: Tkinter, com barra de título própria, já que compositores de
  tiles não desenham uma. No Hyprland, sway e i3 a janela pede para abrir
  flutuando.
- **Clique simulado**: os eventos vão direto para o socket do `ydotoold`
  ([`ydotool`](https://github.com/ReimuNotMoe/ydotool)), em X11 e Wayland.
- **Tecla de atalho e gravação**: lidas dos dispositivos de entrada via
  [`python-evdev`](https://github.com/gvalkov/python-evdev), então funcionam
  sem foco na janela do AutoClicker.
- **Hyprland**: arrastar, maximizar, minimizar e a posição do cursor passam
  pelo socket de controle dele (sintaxe Lua e a antiga). O Hyprland não tem
  "minimizar", então a janela vai para a área especial `special:minimized`;
  **abra o AutoClicker de novo pelo menu para trazê-la de volta**.

### Instalacao

```bash
git clone https://github.com/Felipe-Luvizotto/autoclicker.git
cd autoclicker
./install.sh
```

O script `install.sh`:

1. Instala as dependencias de sistema (`tk`, `python-evdev`, `ydotool`) —
   detecta automaticamente Arch (`pacman`), Debian/Ubuntu (`apt`), Fedora
   (`dnf`) e openSUSE (`zypper`).
2. Adiciona seu usuario ao grupo `input` (necessario para ler o teclado e
   simular cliques sem precisar rodar como root).
3. Habilita o servico `ydotoold` (`systemctl --user enable --now ydotool`).
4. Cria um atalho "AutoClicker" no menu de aplicativos.

**Depois de instalar, faca logout/login (ou reinicie)** — a mudanca de
grupo (`input`) so vale para sessoes novas.

#### Outras distros / gerenciadores de pacote nao suportados

Instale manualmente: `tk` (bindings Tcl/Tk para Python), `python-evdev` (ou
`pip install --user evdev`), e `ydotool`. Depois rode os passos 2-4 do
`install.sh` manualmente (veja o script).

### Atualizar

Rode `git pull` na pasta que você clonou e abra o AutoClicker de novo.

### Uso

Abra pelo menu de aplicativos ("AutoClicker") ou rode `./run.sh`.

- **Tecla de atalho**: clique no botão e aperte a tecla desejada (padrão:
  `F6`; `Esc` cancela). Inicia e para a partir de qualquer janela.
- **Ponto fixo**: clique em "Escolher" e depois no alvo, ou aponte para ele e
  aperte a tecla de atalho (que não clica em nada).
- **Sequência**: clique em "Gravar", clique onde quiser e aperte a tecla de
  atalho para terminar. O intervalo vira a pausa entre as repetições. Toques
  no touchpad não são gravados, só cliques de botão físico.

Ponto fixo e sequência precisam do Hyprland ou de X11 nativo: outros
compositores Wayland não deixam programas ler nem mudar a posição do cursor.

### Requisitos

- Linux (X11 ou Wayland)
- Python 3
- `ydotool` + `ydotoold` rodando
- Usuario no grupo `input`

### Licenca

MIT

#!/usr/bin/env bash
# Runs inside a desktops/ container: start a real desktop session with another panel on
# the top edge, run the bar in it and photograph the result.
#   session.sh DESKTOP    kde sway labwc hyprland xfce xfce-dual mate gnome wine
# The repository is mounted at /src; images and logs go to /out.
set -u
desktop=$1
export HOME=/tmp/home XDG_RUNTIME_DIR=/tmp/run LIBGL_ALWAYS_SOFTWARE=1 LANG=C.UTF-8 PYTHONPATH=/src/src
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$HOME/.config/talos-bar/glue" /out
mkdir -m 700 -p "$XDG_RUNTIME_DIR"
mkdir -m 1777 -p /tmp/.X11-unix
cp /src/desktops/demo_glue.py "$HOME/.config/talos-bar/glue/demo.py"
python=python3
[ -x /venv/bin/python ] && python=/venv/bin/python

bar() {
  "$python" -m talos_bar >"/out/$desktop-bar.log" 2>&1 &
  BAR=$!
}
alive() {
  if kill -0 "$BAR" 2>/dev/null; then echo "bar: running"; else
    echo "bar: DIED"
    tail -20 "/out/$desktop-bar.log"
  fi
}
await() { timeout 60 bash -c "until $1; do sleep 0.5; done" || echo "timed out: $1"; }

wlroots() { # COMPOSITOR...: waybar on the top edge, then the bar
  export WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDERER=pixman WLR_HEADLESS_OUTPUTS=1
  "$@" >"/out/$desktop-wm.log" 2>&1 &
  await 'ls $XDG_RUNTIME_DIR/wayland-? >/dev/null 2>&1'
  WAYLAND_DISPLAY=$(basename "$(ls -d "$XDG_RUNTIME_DIR"/wayland-? | head -1)")
  export WAYLAND_DISPLAY
  waybar -c /src/desktops/waybar.json >"/out/$desktop-waybar.log" 2>&1 &
  sleep 5
  bar
  sleep 15
  grim "/out/$desktop.png"
  alive
  # The other way round: the bar is there first.
  pkill waybar
  sleep 2
  waybar -c /src/desktops/waybar.json >/dev/null 2>&1 &
  sleep 5
  grim "/out/$desktop-late-panel.png"
  alive
  if [ "$desktop" = sway ]; then
    # The monitor the bar is on goes away, and comes back.
    SWAYSOCK=$(ls "$XDG_RUNTIME_DIR"/sway-ipc.*.sock)
    export SWAYSOCK
    swaymsg create_output >/dev/null
    sleep 2
    swaymsg output HEADLESS-1 unplug
    sleep 4
    grim "/out/$desktop-unplugged.png"
    alive
  fi
}

x11() { # SIZE
  Xvfb :7 -screen 0 "$1x24" >/dev/null 2>&1 &
  export DISPLAY=:7 XDG_SESSION_TYPE=x11
  await 'xdpyinfo >/dev/null 2>&1'
}
x11_session() { # the bar beside a panel, and where every window on the top edge is
  bar
  sleep 15
  import -window root "/out/$desktop.png"
  alive
  xwininfo -root -tree | grep -E '[0-9]{2,}x[0-9]{2,}\+' | head -14
  xprop -root _NET_WORKAREA
}

case $desktop in
  kde)
    export XDG_CURRENT_DESKTOP=KDE TALOS_BAR_ALIGN=center
    Xvfb :7 -screen 0 1920x1080x24 >/dev/null 2>&1 & # KWin in a window on it, to photograph
    await 'test -S /tmp/.X11-unix/X7'
    kwin_wayland --x11-display :7 --width 1920 --height 1080 --no-lockscreen >/out/kde-wm.log 2>&1 &
    await 'ls $XDG_RUNTIME_DIR/wayland-0 >/dev/null 2>&1'
    export WAYLAND_DISPLAY=wayland-0 QT_QPA_PLATFORM=wayland
    dbus-update-activation-environment --all # Plasma needs its activity service, started by D-Bus
    plasmashell >/out/kde-shell.log 2>&1 &
    await 'qdbus-qt6 org.kde.plasmashell /PlasmaShell >/dev/null 2>&1'
    sleep 8
    bash /src/desktops/kde_cases.sh
    ;;
  sway)
    export XDG_CURRENT_DESKTOP=sway
    echo 'output HEADLESS-1 resolution 1920x1080' >/tmp/sway.conf
    wlroots sway --unsupported-gpu -c /tmp/sway.conf
    ;;
  labwc)
    export XDG_CURRENT_DESKTOP=labwc
    wlroots labwc
    ;;
  hyprland)
    export XDG_CURRENT_DESKTOP=Hyprland
    wlroots Hyprland --i-am-really-stupid
    ;;
  xfce | xfce-dual)
    export XDG_CURRENT_DESKTOP=XFCE
    x11 1920x1080
    if [ "$desktop" = xfce-dual ]; then
      xrandr --setmonitor L 960/200x1080/200+0+0 screen
      xrandr --setmonitor R 960/200x1080/200+960+0 none
      xrandr --listmonitors
    fi
    xfwm4 --compositor=off >/dev/null 2>&1 &
    sleep 2
    xfce4-panel --disable-wm-check >"/out/$desktop-wm.log" 2>&1 &
    sleep 8
    x11_session
    ;;
  mate)
    export XDG_CURRENT_DESKTOP=MATE
    x11 1920x1080
    xfwm4 --compositor=off >/dev/null 2>&1 & # marco needs a full MATE session
    sleep 2
    mate-panel >/out/mate-wm.log 2>&1 &
    sleep 8
    x11_session
    ;;
  gnome)
    export XDG_CURRENT_DESKTOP=ubuntu:GNOME
    mkdir -p /run/dbus
    dbus-daemon --system --fork
    python3 -m dbusmock --system --template logind >/dev/null 2>&1 &
    sleep 2
    gnome-shell --headless --unsafe-mode --virtual-monitor 1920x1080 --wayland-display wayland-0 >/out/gnome-wm.log 2>&1 &
    await 'ls $XDG_RUNTIME_DIR/wayland-0 >/dev/null 2>&1'
    export WAYLAND_DISPLAY=wayland-0 DISPLAY=:0
    sleep 10
    # As a GNOME session exports it: XWayland refuses clients without this.
    XAUTHORITY=$(ls "$XDG_RUNTIME_DIR"/.mutter-Xwaylandauth.*)
    export XAUTHORITY
    bar
    sleep 12
    gdbus call --session -d org.gnome.Shell -o /org/gnome/Shell -m org.gnome.Shell.Eval 'Main.overview.hide()'
    sleep 3
    gdbus call --session -d org.gnome.Shell.Screenshot -o /org/gnome/Shell/Screenshot \
      -m org.gnome.Shell.Screenshot.Screenshot false false /out/gnome.png
    alive
    ;;
  wine)
    x11 1600x900
    echo 'Z:\src\src' >>/py/python312._pth # the embeddable Python ignores PYTHONPATH
    wineboot -i >/dev/null 2>&1
    bash /src/desktops/wine_cases.sh
    ;;
esac

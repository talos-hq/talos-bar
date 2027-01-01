# GNOME Shell: no layer-shell, and the shell's own bar owns the top edge.
FROM ubuntu:24.04
LABEL org.opencontainers.image.title="talos-bar-desktop-ubuntu-gnome"
RUN apt-get update && apt-get install -y --no-install-recommends \
        gnome-shell gnome-session-bin mutter xwayland dbus-x11 dbus-daemon python3-dbusmock python3-venv \
        imagemagick x11-utils procps git fonts-dejavu-core adwaita-icon-theme libglib2.0-bin gir1.2-gtk-4.0 \
        libegl1 libgl1 libgl1-mesa-dri libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
        libxcb-shape0 libxcb-xinerama0 libxcb-image0 libxcb-render-util0 libfontconfig1 \
    && python3 -m venv /venv \
    && /venv/bin/pip install --no-cache-dir "pyside6-essentials>=6.8" icalendar markdown-it-py tzlocal \
    && rm -rf /var/lib/apt/lists/*

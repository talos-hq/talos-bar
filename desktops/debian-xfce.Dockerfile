# X11 with a top panel, and PySide6 from PyPI as most distros would run it.
FROM debian:trixie
LABEL org.opencontainers.image.title="talos-bar-desktop-debian-xfce"
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb xfce4-panel xfwm4 xfce4-settings xfconf mate-panel marco x11-utils x11-xserver-utils xdotool \
        dbus-x11 imagemagick x11-apps python3-venv procps git fonts-dejavu-core adwaita-icon-theme \
        libegl1 libgl1 libgl1-mesa-dri libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
        libxcb-shape0 libxcb-xinerama0 libxcb-image0 libxcb-render-util0 libglib2.0-0t64 libfontconfig1 libdbus-1-3 \
    && python3 -m venv /venv \
    && /venv/bin/pip install --no-cache-dir "pyside6-essentials>=6.8" icalendar markdown-it-py tzlocal \
    && rm -rf /var/lib/apt/lists/*

# Plasma on KWin/Wayland: the one desktop whose panels do not push the bar aside.
FROM fedora:43
LABEL org.opencontainers.image.title="talos-bar-desktop-fedora-kde"
RUN dnf install -y --setopt=install_weak_deps=False \
        kwin plasma-workspace plasma-desktop layer-shell-qt xorg-x11-server-Xvfb qt6-qttools \
        python3-pyside6 python3-icalendar python3-markdown-it-py python3-tzlocal \
        dbus-daemon mesa-dri-drivers mesa-libEGL dejavu-sans-fonts breeze-icon-theme \
        ImageMagick procps-ng git-core \
    && dnf clean all

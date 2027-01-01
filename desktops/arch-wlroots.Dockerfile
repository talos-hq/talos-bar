# Compositors that stack the exclusive surfaces of an edge: Sway, labwc, Hyprland.
FROM archlinux:latest
LABEL org.opencontainers.image.title="talos-bar-desktop-arch-wlroots"
RUN pacman -Syu --noconfirm --needed \
        sway labwc hyprland waybar grim foot layer-shell-qt qt6-wayland \
        pyside6 python-icalendar python-markdown-it-py python-tzlocal \
        mesa vulkan-swrast ttf-dejavu otf-font-awesome imagemagick procps-ng git \
    && pacman -Scc --noconfirm

# The Windows build of Python and Qt under Wine: Win32 windows and work areas, not real Windows.
FROM debian:trixie
LABEL org.opencontainers.image.title="talos-bar-desktop-wine-windows"
ENV WINEARCH=win64 WINEPREFIX=/wine WINEDEBUG=-all
RUN apt-get update && apt-get install -y --no-install-recommends \
        wine wine64 xvfb xauth dbus-daemon x11-utils x11-apps imagemagick procps python3 python3-pip \
        curl ca-certificates unzip libgl1 libgl1-mesa-dri libegl1 fonts-dejavu-core \
    && apt-get clean
RUN mkdir -p /py/Lib/site-packages \
    && curl -fsSL https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip -o /opt/py.zip \
    && unzip -q /opt/py.zip -d /py \
    && printf 'python312.zip\n.\nLib\\site-packages\nimport site\n' > /py/python312._pth \
    && pip3 download --no-cache-dir --only-binary=:all: --platform win_amd64 --python-version 3.12 -d /opt/wheels \
        "pyside6-essentials>=6.8,<6.9" icalendar markdown-it-py tzlocal tzdata pytest colorama \
    && for w in /opt/wheels/*.whl; do unzip -qo "$w" -d /py/Lib/site-packages; done

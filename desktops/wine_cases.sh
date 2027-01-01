#!/usr/bin/env bash
# The Windows build under Wine (run by session.sh wine): the placement tests, then the bar.
wine /py/python.exe -c 'import sys, PySide6; print(sys.platform, sys.getwindowsversion()[:3], "PySide6", PySide6.__version__)'
(cd /src && QT_QPA_PLATFORM=offscreen wine /py/python.exe -m pytest -q -p no:cacheprovider \
  tests/test_placement.py tests/test_bar_layout.py tests/test_hover.py 2>&1 | tail -15)
# The native "windows" platform plugin, with its own idea of the work area.
wine /py/python.exe 'Z:\src\desktops\windows_probe.py' 2>&1 | tail -30

#!/usr/bin/env bash
# Real Plasma panels beside the bar, one case after another (run by session.sh kde).
# "Windows go below" panels reserve no space, so only the bar can keep clear of them.
js() { qdbus-qt6 org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript "$1"; }
panel() { # LOCATION OFFSET LENGTH [HIDING]
  js "var p = new Panel; p.location = '$1'; p.height = 36; p.lengthMode = 'custom'; p.alignment = 'left';
      p.offset = $2; p.minimumLength = $3; p.maximumLength = $3; p.hiding = '${4:-windowsgobelow}';
      p.addWidget('org.kde.plasma.pager'); p.addWidget('org.kde.plasma.digitalclock');"
}
top() { # CHANGES to the top panel
  js "panels().forEach(p => { if (p.location == 'top') { $1 } })"
}
only_bottom() { js 'panels().forEach(p => { if (p.location != "bottom") p.remove(); })'; }
start() {
  python3 -m talos_bar >>/out/kde-bar.log 2>&1 &
  BAR=$!
}
look() { # NAME: let it settle, photograph it, check the bar is up
  sleep 4
  DISPLAY=:7 import -window root "/out/kde-$1.png"
  if kill -0 "$BAR" 2>/dev/null; then echo "$1: running"; else
    echo "$1: DIED"
    tail -20 /out/kde-bar.log
  fi
}

start
sleep 12
look 1-clear
panel top 200 600
look 2-panel-appears
top 'p.maximumLength = 900; p.minimumLength = 900;'
look 3-panel-grows
top 'p.offset = 700; p.minimumLength = 500; p.maximumLength = 500;'
look 4-panel-in-the-middle
top 'p.offset = 0; p.maximumLength = 1920; p.minimumLength = 1920;'
look 5-no-room
only_bottom
look 6-panel-gone
panel left 0 1000
look 7-left-edge
only_bottom
panel top 200 600
sleep 3
kill -9 "$BAR"
sleep 1
start
sleep 10
look 8-after-kill
pkill plasmashell
sleep 2
plasmashell >/dev/null 2>&1 &
sleep 10
look 9-plasma-restarted
only_bottom
panel top 200 600 none # reserves its space: KWin stacks the two
look A-reserving-panel

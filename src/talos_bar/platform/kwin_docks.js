// Runs inside KWin: tells the bar which panels are docked on every screen.
// Loaded by kwin_docks.py, which owns the com.taloshq.TalosBar D-Bus name.
// Wayland clients cannot see each other's surfaces; KWin can.
const watched = [];

function send() {
    const docks = [];
    for (const w of workspace.windowList()) {
        if (!w.dock || w.deleted) continue;
        const g = w.frameGeometry;
        docks.push({
            x: g.x, y: g.y, width: g.width, height: g.height,
            name: String(w.caption || w.resourceClass || "")
        });
    }
    callDBus("com.taloshq.TalosBar", "/Docks", "com.taloshq.TalosBar.Docks", "update", JSON.stringify(docks));
}

function watch(w) {
    if (!w.dock || watched.indexOf(w) >= 0) return;
    watched.push(w);
    w.frameGeometryChanged.connect(send);
}

workspace.windowAdded.connect(w => {
    watch(w);
    if (w.dock) send();
});
workspace.windowRemoved.connect(w => {
    const at = watched.indexOf(w);
    if (at < 0) return;
    watched.splice(at, 1);
    send();
});
workspace.screensChanged.connect(send);
workspace.windowList().forEach(watch);
send();

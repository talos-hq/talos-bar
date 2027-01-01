import QtQuick
import org.kde.layershell as LayerShell

// Bar docked to the top edge through wlr-layer-shell: the compositor keeps
// it above windows and reserves its height so maximized windows sit below.
Bar {
    LayerShell.Window.scope: "talos-bar"
    LayerShell.Window.wantsToBeOnActiveScreen: false
    LayerShell.Window.layer: LayerShell.Window.LayerTop
    // The surface spans the screen and the strip is drawn anywhere on it, so it
    // can dodge other panels (talos-bar#93). Anchoring to a corner with a margin
    // would be simpler, but the protocol treats a corner's exclusive zone as zero.
    LayerShell.Window.anchors: LayerShell.Window.AnchorTop
        | LayerShell.Window.AnchorLeft | LayerShell.Window.AnchorRight
    LayerShell.Window.exclusionZone: Theme.barHeight
    LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityNone
}

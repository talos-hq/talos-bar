import QtQuick
import QtQuick.Controls
import QtQuick.Effects

Window {
    id: root
    // macOS hides tool windows while another app is in front, which would be nearly always.
    property bool _q_macAlwaysShowToolWindow: true
    visible: false
    color: "transparent"
    // The window is larger than the strip by the shadow's reach; the
    // compositor still reserves only barHeight (see WaylandBar.qml).
    width: layerShell ? screen.width : strip.width + Theme.shadowPad * 2
    height: Theme.barHeight + Theme.shadowPad

    // The strip's left edge relative to its screen. A layer surface spans the
    // screen and the strip moves inside it; elsewhere the window itself moves.
    readonly property real stripX: layerShell ? strip.x : x - screen.virtualX + strip.x
    function tabCentre(tab) { return stripX + row.x + tab.x + tab.width / 2; }

    Item {
        id: strip
        z: 1  // over the panel behind it
        x: layerShell ? barLayout.x : Theme.shadowPad
        width: row.implicitWidth + row.x * 2
        height: Theme.barHeight
        onXChanged: root.updateMask()
        onWidthChanged: root.updateMask()
        Component.onCompleted: root.updateMask()
    }
    // Clicks beside the strip belong to whatever is there (Plasma's pager).
    function updateMask() {
        if (layerShell) bar.setInputRects(root, [Qt.rect(strip.x, 0, strip.width, strip.height)]);
    }

    // Tell the layout how wide every chip could be; it answers with a level for
    // each and the strip's x. Batched, as one refresh changes several widths.
    function measure() {
        const chips = [];
        for (let i = 0; i < tabs.count; i++) {
            const tab = tabs.itemAt(i);
            if (tab && !tab.model.hidden)
                chips.push({ id: tab.model.id, widths: tab.widths, pinned: tab.pinned });
        }
        barLayout.measure(JSON.stringify({
            chips: chips, more: moreTab.widths[0], warning: warning.implicitWidth,
            spacing: row.spacing, padding: row.x * 2
        }));
    }
    // Chips that did not fit, for the "more" menu.
    readonly property var collapsed: {
        const levels = barLayout.levels, out = [];
        for (let i = 0; i < tabs.count; i++) {
            const tab = tabs.itemAt(i);
            if (tab && !tab.model.hidden && levels[tab.model.id] === 3)
                out.push({ id: tab.model.id, text: tab.fullText, icon: tab.model.icon,
                           dot: tab.model.dot, badge: tab.model.badge });
        }
        return out;
    }
    onCollapsedChanged: if (collapsed.length === 0) moreShown = false

    Rectangle {
        id: panel
        objectName: "panel"
        anchors.fill: strip
        radius: Theme.radius
        color: Qt.alpha(Theme.window, Theme.panelOpacity)
        layer.enabled: true
        layer.effect: MultiEffect {
            shadowEnabled: true
            shadowColor: "#000000"
            shadowOpacity: 0.45
            shadowBlur: 0.6
            shadowVerticalOffset: 2
        }
    }

    // Right-click anywhere on the bar: choose the screen it lives on.
    TapHandler {
        acceptedButtons: Qt.RightButton
        onTapped: { bar.close(); root.tipTab = null; root.screenMenuShown = true; }
    }
    property bool screenMenuShown: false
    Loader {
        id: screenLoader
        source: layerShell ? "WaylandPopup.qml" : "Popup.qml"
        onLoaded: {
            item.objectName = "screenMenu";
            item.screen = Qt.binding(() => root.screen);
            item.shown = Qt.binding(() => root.screenMenuShown);
            item.focusable = true;
            item.content = { component: Qt.resolvedUrl("ScreenMenu.qml") };
            item.anchorX = Qt.binding(() => root.stripX + strip.width / 2);
            item.dismissed.connect(() => root.screenMenuShown = false);
        }
    }

    property Item openTab: null
    // The tab under the pointer. One shared flag would be cleared by the
    // tab being left after the next one reported it was entered.
    property Item hoveredTab: null
    readonly property bool tabsHovered: hoveredTab !== null

    Row {
        id: row
        parent: strip
        x: 8
        height: Theme.barHeight
        spacing: 2

        Repeater {
            id: tabs
            model: bar.items
            onCountChanged: Qt.callLater(root.measure)
            delegate: Tab {
                id: tab
                required property var modelData
                model: modelData.content
                level: barLayout.levels[model.id] || 0
                onWidthsChanged: Qt.callLater(root.measure)
                onPinnedChanged: Qt.callLater(root.measure)
                readonly property bool shownAtAll: !model.hidden
                onShownAtAllChanged: Qt.callLater(root.measure)
                readonly property string fullText: [model.text, model.subtext].filter(t => t).join("  ·  ")
                // A collapsed chip explains itself on hover.
                readonly property string tooltipText: model.tooltip || (level > 0 ? fullText : "")
                onTooltipTextChanged: if (hovered) root.tipCheck()
                expanded: bar.openId === tab.model.id
                onExpandedChanged: if (expanded) root.openTab = tab
                onActivated: bar.click(tab.model.id)
                onHoveredChanged: {
                    if (hovered) root.hoveredTab = tab;
                    else if (root.hoveredTab === tab) root.hoveredTab = null;
                    root.tipCheck();
                    // Hover popups open on entry; with any popup open, moving
                    // across tabs switches to the hovered one, menubar-style.
                    if (hovered && tab.model.expandable && (tab.model.hover || bar.openId !== ""))
                        bar.hoverOpen(tab.model.id);
                    root.hoverCheck();
                }
            }
        }
        Tab {
            id: moreTab
            visible: root.collapsed.length > 0
            expanded: root.moreShown
            model: ({ id: "more", text: "\u22ef " + Math.max(1, root.collapsed.length), subtext: "", icon: "", dot: "",
                      badge: "", alert: "", plain: false, hidden: false, error: false, expandable: true })
            onWidthsChanged: Qt.callLater(root.measure)
            onActivated: { bar.close(); root.tipTab = null; root.moreShown = !root.moreShown; }
        }
        // Nothing fits even fully collapsed: say so instead of hiding something silently.
        Label {
            id: warning
            objectName: "overlapWarning"
            visible: barLayout.warning !== ""
            height: Theme.barHeight
            leftPadding: 6
            rightPadding: 6
            verticalAlignment: Text.AlignVCenter
            text: "! overlap issues"
            color: Theme.warning
            font.pixelSize: 12
            font.bold: true
            onImplicitWidthChanged: Qt.callLater(root.measure)
            // Shaped like a tab, so the shared tooltip below can show it.
            readonly property var model: ({ id: "", expandable: false })
            readonly property string tooltipText: barLayout.warning
            HoverHandler {
                onHoveredChanged: {
                    if (hovered) root.hoveredTab = warning;
                    else if (root.hoveredTab === warning) root.hoveredTab = null;
                    root.tipCheck();
                }
            }
        }
    }
    property bool moreShown: false
    Loader {
        id: moreLoader
        source: layerShell ? "WaylandPopup.qml" : "Popup.qml"
        onLoaded: {
            item.objectName = "moreMenu";
            item.screen = Qt.binding(() => root.screen);
            item.shown = Qt.binding(() => root.moreShown);
            item.focusable = true;
            item.content = Qt.binding(() => ({ component: Qt.resolvedUrl("MoreMenu.qml"), entries: root.collapsed }));
            item.anchorX = Qt.binding(() => root.tabCentre(moreTab));
            item.dismissed.connect(() => root.moreShown = false);
        }
    }

    // A popup the user did not click open (hover-opened, or switched to by
    // moving across tabs) closes once the pointer has left both tab and
    // popup; the delay lets it cross the gap between the two surfaces.
    function hoverCheck() {
        if (root.tabsHovered || popupLoader.item && popupLoader.item.hovered) closeTimer.stop();
        else closeTimer.restart();
    }
    Timer {
        id: closeTimer
        interval: 150
        onTriggered: {
            if (bar.openId !== "" && !bar.popupFocus && !root.tabsHovered
                && !(popupLoader.item && popupLoader.item.hovered)) bar.close();
        }
    }

    Loader {
        id: popupLoader
        source: layerShell ? "WaylandPopup.qml" : "Popup.qml"
        onLoaded: {
            item.objectName = "itemPopup";
            item.screen = Qt.binding(() => root.screen);
            item.shown = Qt.binding(() => bar.openId !== "");
            item.itemId = Qt.binding(() => bar.openId);
            item.content = Qt.binding(() => bar.popup);
            item.focusable = Qt.binding(() => bar.popupFocus);
            // A popup of a chip that has no room hangs from the "more" chip.
            item.anchorX = Qt.binding(() => root.openTab ? root.tabCentre(root.openTab.visible ? root.openTab : moreTab) : 0);
            item.dismissed.connect(() => bar.close());
            item.hoveredChanged.connect(root.hoverCheck);
        }
    }

    // ── Tooltips ──
    // Drawn in their own overlay surface: the bar's surface is only as tall
    // as the bar, and Controls' in-window ToolTip neither fits it nor goes
    // away reliably when the pointer leaves for another output or window.
    property Item tipTab: null
    readonly property bool tipShown: tipTab !== null && tipTab.tooltipText !== "" && bar.openId === ""
    function tipCheck() {
        const tab = root.hoveredTab;
        if (tab && tab.tooltipText !== "" && bar.openId === "") {
            tipHideTimer.stop();
            if (tab !== root.tipTab) { root.tipTab = null; tipTimer.restart(); }
        } else if (root.tipTab && tipLoader.item && tipLoader.item.hovered) {
            tipHideTimer.stop();  // the pointer moved into the pop-in
        } else {
            tipTimer.stop();
            tipHideTimer.restart();
        }
    }
    function showTip(itemId) {
        for (let i = 0; i < row.children.length; i++) {
            const tab = row.children[i];
            if (tab.model && tab.model.id === itemId) root.tipTab = tab;
        }
    }
    Timer {
        id: tipTimer
        interval: 500
        onTriggered: root.tipTab = root.hoveredTab
    }
    // Same 150 ms handoff as popups, so the pointer can reach the pop-in.
    Timer {
        id: tipHideTimer
        interval: 150
        onTriggered: if ((!root.hoveredTab || root.hoveredTab.tooltipText === "") && !(tipLoader.item && tipLoader.item.hovered)) root.tipTab = null
    }
    Loader {
        id: tipLoader
        source: layerShell ? "WaylandPopup.qml" : "Popup.qml"
        onLoaded: {
            item.objectName = "tooltipPopup";
            item.screen = Qt.binding(() => root.screen);
            item.shown = Qt.binding(() => root.tipShown);
            item.itemId = Qt.binding(() => root.tipTab ? root.tipTab.model.id : "");
            item.content = Qt.binding(() => ({
                component: Qt.resolvedUrl("TipBody.qml"),
                text: root.tipTab ? root.tipTab.tooltipText : "",
                clickable: !!(root.tipTab && root.tipTab.model.expandable)
            }));
            item.hoveredChanged.connect(root.tipCheck);
            item.anchorX = Qt.binding(() => root.tipTab ? root.tabCentre(root.tipTab) : 0);
        }
    }
}

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

// One widget on the bar. Highlighted pill (like the agenda and tasks
// plasmoids) unless `plain`, which is bare text like the digital clock.
Item {
    id: tab
    required property var model
    property bool expanded: false
    readonly property bool hovered: hover.hovered
    signal activated()
    // glue.Rich.alert: "", "soon", "urgent", "due" or "overdue".
    readonly property string alert: model.alert || ""
    readonly property color alertColor: alert === "due" || alert === "overdue" ? Theme.negative : Theme.neutral

    // How far the chip is collapsed to fit the bar's room (placement.Level):
    // 0 full, 1 text cut short, 2 icon only, 3 listed in the "more" chip.
    property int level: 0
    // Alerts must stay readable, and plain text (the clock) has nothing to cut.
    readonly property bool pinned: alert !== "" || !!model.plain

    // An item with nothing to show takes no room, instead of an empty pill.
    visible: !model.hidden && level < 3

    // The chip's width at each level, whichever one it is at now.
    readonly property bool hasGlyph: !!model.icon || !!model.dot
    readonly property real glyphWidth: (model.icon ? 16 + content.spacing : 0) + (model.dot ? 7 + content.spacing : 0)
    readonly property real textWidth: Math.max(mainLabel.implicitWidth, model.subtext ? subLabel.implicitWidth : 0)
    readonly property real badgeWidth: model.badge ? badgeLabel.implicitWidth + 10 + content.spacing : 0
    readonly property real compactText: 84
    readonly property real iconText: 28
    readonly property var widths: [
        model.plain ? textWidth + glyphWidth + badgeWidth + 12 : Math.max(64, glyphWidth + textWidth + badgeWidth + 22),
        Math.max(64, glyphWidth + Math.min(textWidth, compactText) + badgeWidth + 22),
        Math.max(36, (hasGlyph ? glyphWidth - content.spacing : Math.min(textWidth, iconText)) + 22)
    ]
    readonly property real textLimit: level === 0 ? Infinity : level === 1 ? compactText : iconText

    implicitWidth: widths[Math.min(level, 2)]
    implicitHeight: Theme.barHeight

    Rectangle {
        visible: !tab.model.plain
        anchors.fill: parent
        anchors.margins: 4
        radius: 7
        color: Qt.alpha(Theme.highlight, tab.hovered || tab.expanded ? 0.23 : 0.10)
        border.width: 1
        border.color: Qt.alpha(Theme.highlight, 0.35)
        Behavior on color { ColorAnimation { duration: 120 } }
    }
    // An item asking for attention: amber when soon, pulsing when it is close
    // or due now, solid red once it is late (talos-bar#65).
    Rectangle {
        visible: tab.alert !== ""
        anchors.fill: parent
        anchors.margins: 4
        radius: 7
        color: Qt.alpha(tab.alertColor, tab.alert === "overdue" ? 0.9 : 0.35)
        border.width: 1
        border.color: tab.alertColor
        SequentialAnimation on opacity {
            running: tab.alert === "urgent" || tab.alert === "due"
            loops: Animation.Infinite
            alwaysRunToEnd: true
            NumberAnimation { to: 0.35; duration: 700; easing.type: Easing.InOutSine }
            NumberAnimation { to: 1.0; duration: 700; easing.type: Easing.InOutSine }
        }
    }
    Rectangle {
        // The plain style still answers the pointer, as Plasma's clock does.
        visible: tab.model.plain && (tab.hovered || tab.expanded)
        anchors.fill: parent
        anchors.margins: 3
        radius: 6
        color: Qt.alpha(Theme.text, 0.08)
    }

    // Plasma's expanded-applet marker: a highlight bar along the tab's foot.
    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        height: 3
        radius: 1.5
        width: tab.expanded ? parent.width - 8 : 0
        color: Theme.highlight
        Behavior on width { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
    }

    RowLayout {
        id: content
        anchors.centerIn: parent
        spacing: 5
        Image {
            visible: tab.model.icon !== ""
            source: tab.model.icon !== "" ? "image://icon/" + tab.model.icon : ""
            sourceSize: Qt.size(16, 16)
            Layout.preferredWidth: 16
            Layout.preferredHeight: 16
        }
        Rectangle {
            visible: !!tab.model.dot
            Layout.preferredWidth: 7
            Layout.preferredHeight: 7
            radius: 3.5
            color: tab.model.dot || "transparent"
        }
        ColumnLayout {
            visible: tab.level < 2 || !tab.hasGlyph
            spacing: -2
            Label {
                id: mainLabel
                Layout.maximumWidth: tab.textLimit
                elide: tab.level > 0 ? Text.ElideRight : Text.ElideNone
                Layout.alignment: Qt.AlignHCenter
                text: tab.model.text
                color: tab.model.error && tab.alert !== "overdue" ? Theme.negative : Theme.text
                font.pixelSize: tab.model.subtext !== "" ? 15 : 12
                font.bold: !tab.model.plain
            }
            Label {
                id: subLabel
                Layout.maximumWidth: tab.textLimit
                elide: tab.level > 0 ? Text.ElideRight : Text.ElideNone
                visible: tab.model.subtext !== ""
                Layout.alignment: Qt.AlignHCenter
                text: tab.model.subtext
                color: Theme.text
                font.pixelSize: 11
            }
        }
        // A short status pill after the text (the next booking's "$Paid" / "unpaid").
        Rectangle {
            visible: !!tab.model.badge && tab.level < 2
            Layout.preferredWidth: badgeLabel.implicitWidth + 10
            Layout.preferredHeight: badgeLabel.implicitHeight + 2
            radius: height / 2
            color: tab.model.badgeColor || Theme.highlight
            Label {
                id: badgeLabel
                anchors.centerIn: parent
                text: tab.model.badge || ""
                color: "#111111"
                font.pixelSize: 10
                font.bold: true
            }
        }
    }

    HoverHandler { id: hover; cursorShape: tab.model.expandable ? Qt.PointingHandCursor : Qt.ArrowCursor }
    TapHandler { onTapped: tab.activated() }
}

import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

// The chips that did not fit on the bar, listed by the "more" chip. A click
// does what clicking the chip would.
Column {
    id: menu
    spacing: 1
    readonly property var entries: (parent && parent.content && parent.content.entries) || []
    width: 280

    Repeater {
        model: menu.entries
        delegate: Rectangle {
            id: entry
            required property var modelData
            width: menu.width
            height: line.implicitHeight + 10
            radius: 5
            color: hover.hovered ? Qt.alpha(Theme.highlight, 0.18) : "transparent"
            RowLayout {
                id: line
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 8
                spacing: 8
                Image {
                    visible: !!entry.modelData.icon
                    source: entry.modelData.icon ? "image://icon/" + entry.modelData.icon : ""
                    sourceSize: Qt.size(16, 16)
                }
                Rectangle {
                    visible: !!entry.modelData.dot
                    Layout.preferredWidth: 7
                    Layout.preferredHeight: 7
                    radius: 3.5
                    color: entry.modelData.dot || "transparent"
                }
                Label {
                    Layout.fillWidth: true
                    text: entry.modelData.text
                    textFormat: Text.PlainText
                    color: Theme.text
                    elide: Text.ElideRight
                }
                Label {
                    visible: !!entry.modelData.badge
                    text: entry.modelData.badge || ""
                    color: Theme.text
                    opacity: 0.75
                    font.bold: true
                }
            }
            HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
            TapHandler {
                onTapped: {
                    const id = entry.modelData.id;
                    menu.Window.window.dismissed();
                    bar.click(id);
                }
            }
        }
    }
}

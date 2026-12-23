import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../qml"

ColumnLayout {
    id: root
    readonly property var content: parent ? parent.content : ({})
    spacing: 8
    Layout.preferredWidth: 380

    Label {
        text: "Talos Bar Remote Settings"
        textFormat: Text.PlainText
        color: Theme.text
        font.bold: true
    }

    ColumnLayout {
        visible: Boolean(root.content.update_warning)
        Layout.fillWidth: true
        spacing: 4
        Label {
            text: root.content.update_reason || "Server schema updated — newer Talos Bar binary required."
            textFormat: Text.PlainText
            color: "#f59e0b"
            font.bold: true
            wrapMode: Text.Wrap
            Layout.fillWidth: true
        }
        Label {
            text: root.content.update_hint || "Your settings and API key will be preserved."
            textFormat: Text.PlainText
            color: Theme.muted
            wrapMode: Text.Wrap
            Layout.fillWidth: true
        }
        Button {
            text: root.content.update_label || "Update Talos Bar"
            onClicked: bar.action("settings", "open_update", "")
        }
    }

    Label {
        text: root.content.status_text || ""
        textFormat: Text.PlainText
        color: root.content.error ? "#f59e0b" : Theme.muted
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }

    Label {
        visible: Boolean(root.content.masked_url)
        text: root.content.masked_url || ""
        textFormat: Text.PlainText
        color: Theme.text
        font.family: "monospace"
        elide: Text.ElideMiddle
        Layout.fillWidth: true
    }

    Label {
        visible: Boolean(root.content.error)
        text: root.content.error || ""
        textFormat: Text.PlainText
        color: "#e74c3c"
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }

    Label {
        text: "Import Connection URL (https://...#<API_KEY>)"
        textFormat: Text.PlainText
        color: Theme.muted
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        TextField {
            id: urlInput
            Layout.fillWidth: true
            echoMode: TextInput.Password
            placeholderText: "https://www.zachvorhies.com/api/bar/v1#<API_KEY>"
            onAccepted: connectBtn.clicked()
        }
        Button {
            id: connectBtn
            text: "Connect"
            enabled: urlInput.text.trim().length > 0
            onClicked: {
                bar.action("settings", "import_url", JSON.stringify({ url: urlInput.text.trim() }))
                urlInput.text = ""
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        Button {
            text: "Export Connection URL (Copy)"
            enabled: Boolean(root.content.configured)
            onClicked: bar.action("settings", "export_url", "")
        }
    }

    Label {
        visible: Boolean(root.content.notice)
        text: root.content.notice || ""
        textFormat: Text.PlainText
        color: "#2ecc71"
        wrapMode: Text.Wrap
        Layout.fillWidth: true
    }
}

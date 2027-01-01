import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../qml"

// Due: sticky obligations (talos-bar#64). Overdue first, then the rest by start.
// Each row can only be finished, snoozed (capped), moved with a reason, or
// cancelled with a reason: there is no dismiss. Data comes from deadlines.py.
Item {
    id: root
    implicitWidth: 560
    implicitHeight: Math.min(640, layout.implicitHeight + 24)
    readonly property var content: parent ? parent.content : ({})
    readonly property var items: content.items || []
    readonly property var counts: content.counts || ({})
    readonly property var stats: content.stats || ({streak: 0, score: 0, week_on_time: 0, week_late: 0})
    property string errorText: ""
    property string celebrate: ""
    // uid -> "done" | "reschedule" | "cancel": the row whose form is open.
    property var mode: ({})

    function stageColor(stage) {
        if (stage === "overdue" || stage === "due") return Theme.negative;
        if (stage === "urgent" || stage === "soon") return Theme.neutral;
        if (stage === "week") return "#f6c400";
        return Qt.alpha(Theme.text, 0.35);
    }
    function setMode(uid, m) {
        const next = Object.assign({}, mode);
        if (next[uid] === m) delete next[uid]; else next[uid] = m;
        mode = next;
        errorText = "";
    }
    function send(name, payload) {
        errorText = "";
        bar.action("deadlines", name, JSON.stringify(payload));
    }
    // An auto-opened popup does not hold the keyboard until asked.
    function typeInto(field) {
        bar.focusPopup();
        Qt.callLater(function() { field.forceActiveFocus(); });
    }
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    function defaultMove(startEpoch) {
        const now = new Date();
        const d = new Date(Math.max(startEpoch * 1000, now.getTime()) + 86400000);
        return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate())
            + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
    }

    Connections {
        target: bar
        function onActionFinished(itemId, name, payload, ok, message) {
            if (itemId !== "deadlines") return;
            if (!ok) { root.errorText = message; return; }
            const uid = JSON.parse(payload).uid;
            const next = Object.assign({}, root.mode);
            delete next[uid];
            root.mode = next;
            if (name === "done" || name === "agent") {
                root.celebrate = name === "done" ? "✓ Done" : "▶ Started";
                cheer.restart();
            }
        }
    }

    ColumnLayout {
        id: layout
        anchors.fill: parent
        anchors.margins: 12
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            Label { text: "Due"; color: Theme.text; font.bold: true; font.pixelSize: 17 }
            Item { Layout.fillWidth: true }
            Label {
                text: "🔥 " + (root.stats.streak || 0) + " on time · week "
                    + (root.stats.week_on_time || 0) + "✓ " + (root.stats.week_late || 0) + " late · "
                    + (root.stats.score || 0) + " pts"
                color: Theme.text
                opacity: 0.85
            }
        }

        Rectangle {
            visible: (root.counts.overdue || 0) > 0
            Layout.fillWidth: true
            implicitHeight: overdueLabel.implicitHeight + 12
            radius: 6
            color: Qt.alpha(Theme.negative, 0.85)
            Label {
                id: overdueLabel
                anchors.centerIn: parent
                width: parent.width - 16
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
                text: (root.counts.overdue || 0) + " overdue. This comes back every 30 minutes until each one is done, moved or cancelled."
                color: "white"
                font.bold: true
            }
        }

        Repeater {
            model: root.content.warnings || []
            delegate: Label {
                required property var modelData
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: "⚠ " + modelData
                color: Theme.neutral
            }
        }

        Label {
            visible: root.errorText !== ""
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: root.errorText
            color: Theme.negative
            font.bold: true
        }

        Label {
            visible: root.items.length === 0
            text: "Nothing owed. 🎉"
            color: Theme.text
            opacity: 0.7
        }

        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredHeight: Math.min(520, rows.implicitHeight)
            clip: true
            ColumnLayout {
                id: rows
                width: parent ? parent.width : 0
                spacing: 6
                Repeater {
                    model: root.items
                    delegate: Rectangle {
                        id: row
                        required property var modelData
                        readonly property string rowMode: root.mode[modelData.uid] || ""
                        readonly property bool late: modelData.stage === "overdue"
                        Layout.fillWidth: true
                        implicitHeight: body.implicitHeight + 14
                        radius: 7
                        color: Qt.alpha(root.stageColor(modelData.stage), late ? 0.22 : 0.10)
                        border.width: 1
                        border.color: Qt.alpha(root.stageColor(modelData.stage), 0.6)

                        Rectangle {
                            width: 4
                            anchors.left: parent.left
                            anchors.top: parent.top
                            anchors.bottom: parent.bottom
                            radius: 2
                            color: root.stageColor(row.modelData.stage)
                        }

                        ColumnLayout {
                            id: body
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 7
                            anchors.leftMargin: 12
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                Label {
                                    Layout.fillWidth: true
                                    text: row.modelData.title
                                    color: Theme.text
                                    font.bold: true
                                    wrapMode: Text.Wrap
                                }
                                Rectangle {
                                    visible: row.modelData.reschedules > 0
                                    implicitWidth: moved.implicitWidth + 10
                                    implicitHeight: moved.implicitHeight + 2
                                    radius: height / 2
                                    color: row.modelData.reschedules >= 3 ? Theme.negative
                                        : row.modelData.reschedules >= 2 ? Theme.neutral : Qt.alpha(Theme.text, 0.3)
                                    Label {
                                        id: moved
                                        anchors.centerIn: parent
                                        text: "moved ×" + row.modelData.reschedules
                                        color: "#111111"
                                        font.pixelSize: 10
                                        font.bold: true
                                    }
                                }
                                Label {
                                    text: row.modelData.countdown
                                    color: row.late ? Theme.negative : Theme.text
                                    font.bold: true
                                }
                            }
                            Label {
                                text: row.modelData.due_label
                                    + (row.modelData.snoozed_until > 0 ? "  · snoozed (" + row.modelData.snoozes + "/" + row.modelData.snooze_cap + ")" : "")
                                color: Theme.text
                                opacity: 0.7
                                font.pixelSize: 11
                            }
                            Label {
                                id: criteria
                                property bool open: false
                                visible: row.modelData.criteria !== ""
                                Layout.fillWidth: true
                                text: row.modelData.criteria
                                wrapMode: Text.Wrap
                                maximumLineCount: open ? 40 : 2
                                elide: Text.ElideRight
                                color: Theme.text
                                opacity: 0.8
                                font.pixelSize: 11
                                TapHandler { onTapped: criteria.open = !criteria.open }
                            }

                            Button {
                                visible: row.modelData.agent === true
                                Layout.fillWidth: true
                                text: "▶ Start with AI"
                                highlighted: true
                                onClicked: root.send("agent", {uid: row.modelData.uid})
                            }

                            RowLayout {
                                spacing: 6
                                Button { text: "✓ Done"; highlighted: true; onClicked: root.setMode(row.modelData.uid, "done") }
                                Button {
                                    text: "Snooze 1h"
                                    enabled: row.modelData.snoozes < row.modelData.snooze_cap
                                    onClicked: root.send("snooze", {uid: row.modelData.uid, choice: "1h"})
                                }
                                Button {
                                    text: "Tonight"
                                    enabled: row.modelData.snoozes < row.modelData.snooze_cap
                                    onClicked: root.send("snooze", {uid: row.modelData.uid, choice: "tonight"})
                                }
                                Button {
                                    text: "Tomorrow"
                                    enabled: row.modelData.snoozes < row.modelData.snooze_cap
                                    onClicked: root.send("snooze", {uid: row.modelData.uid, choice: "tomorrow"})
                                }
                                Button { text: "Move…"; onClicked: root.setMode(row.modelData.uid, "reschedule") }
                                Button { text: "Cancel…"; flat: true; onClicked: root.setMode(row.modelData.uid, "cancel") }
                            }

                            // The form for the chosen action. Move and Cancel need a reason.
                            ColumnLayout {
                                visible: row.rowMode !== ""
                                Layout.fillWidth: true
                                spacing: 4
                                TextField {
                                    id: when
                                    visible: row.rowMode === "reschedule"
                                    Layout.fillWidth: true
                                    placeholderText: "New date: YYYY-MM-DD HH:MM"
                                    text: root.defaultMove(row.modelData.start)
                                    TapHandler { onTapped: root.typeInto(when) }
                                }
                                Label {
                                    // The next milestone's 2-day buffer (talos-bar#64 cascade warning).
                                    readonly property real picked: Date.parse(when.text.replace(" ", "T")) / 1000
                                    visible: row.rowMode === "reschedule" && row.modelData.successor_start > 0
                                        && !isNaN(picked) && picked + 2 * 86400 > row.modelData.successor_start
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                    text: "⚠ This eats into the 2-day buffer before \"" + row.modelData.successor + "\"."
                                    color: Theme.neutral
                                }
                                TextField {
                                    id: reason
                                    Layout.fillWidth: true
                                    placeholderText: row.rowMode === "done" ? "Note or proof link (optional)" : "Reason (required)"
                                    TapHandler { onTapped: root.typeInto(reason) }
                                }
                                Button {
                                    text: row.rowMode === "done" ? "Mark done" : row.rowMode === "reschedule" ? "Move it" : "Cancel it"
                                    enabled: row.rowMode === "done" || reason.text.trim() !== ""
                                    onClicked: {
                                        const uid = row.modelData.uid;
                                        if (row.rowMode === "done") root.send("done", {uid: uid, note: reason.text});
                                        else if (row.rowMode === "reschedule") root.send("reschedule", {uid: uid, to: when.text, reason: reason.text});
                                        else root.send("cancel", {uid: uid, reason: reason.text});
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // The reward for finishing one: a short, unmissable check.
    Label {
        id: cheerLabel
        anchors.centerIn: parent
        text: root.celebrate
        color: "#3daee9"
        font.pixelSize: 44
        font.bold: true
        opacity: 0
        scale: 0.6
    }
    ParallelAnimation {
        id: cheer
        SequentialAnimation {
            NumberAnimation { target: cheerLabel; property: "opacity"; to: 1; duration: 150 }
            PauseAnimation { duration: 700 }
            NumberAnimation { target: cheerLabel; property: "opacity"; to: 0; duration: 400 }
        }
        NumberAnimation { target: cheerLabel; property: "scale"; from: 0.6; to: 1.2; duration: 600; easing.type: Easing.OutBack }
    }
}

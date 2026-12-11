import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../qml"

// TASKS.md interactive board + raw Markdown editor.
// Pure Markdown stays the single source of truth on disk; edits go through the
// merge-safe save pipeline (local git commit, periodic sync by timer).
Item {
    id: root
    implicitWidth: 640
    implicitHeight: 680
    readonly property var content: parent ? parent.content : ({})
    readonly property bool hasBoard: !!(content && content.board && content.board.stats)

    // View mode: "tasks" (interactive Markdown board) or "markdown" (raw editor).
    // Minimal test fixtures without `board` fall back to raw markdown automatically.
    property string viewMode: "tasks"
    readonly property string effectiveMode: hasBoard ? viewMode : "markdown"

    // Shared editor/draft state (kept compatible with Bar's draft & save lifecycle).
    property bool dirty: false
    property bool loaded: false
    property bool applyingContent: false
    property bool saving: false
    property int submittedRevision: -1
    property string baseText: ""
    property bool saveError: false
    property string saveErrorMessage: ""
    property int revision: 0

    // Interactive board state.
    property var boardSections: []
    property var sectionOptions: []
    property var gameStats: ({
        level: 1,
        rank: "Spark",
        totalXp: 0,
        levelXp: 0,
        nextLevelXp: 100,
        levelProgress: 0,
        doneToday: 0,
        dailyGoal: 5,
        streakDays: 0,
        streakActiveToday: false,
        openCount: 0,
        doneCount: 0,
        totalTasks: 0,
        noteCount: 0,
        claimedCount: 0
    })
    property string filterMode: "all"     // "all" | "open" | "done" | "notes" | "claimed"
    property string searchQuery: ""
    property string quickKind: "task"     // "task" | "note"
    property int targetSectionLine: -1
    property string targetSectionLabel: ""
    property var collapsedSections: ({})
    property var optimisticDone: ({})     // line -> bool while action is in flight
    property int editingLine: -1
    property string editingText: ""
    property bool addingSection: false
    property int lastKnownLevel: 0

    // Celebration overlay state.
    property string toastText: ""
    property color toastColor: "#2ecc71"
    property real toastOriginX: width / 2
    property real toastOriginY: 160
    property real burstProgress: 1.0

    readonly property color accentCyan: Theme.highlight
    readonly property color accentGreen: "#2ecc71"
    readonly property color accentAmber: "#f6b93b"
    readonly property color accentPurple: "#8e6cef"
    readonly property color cardBg: Qt.rgba(1, 1, 1, 0.038)
    readonly property color cardBorder: Qt.alpha(Theme.text, 0.09)

    function pinFocus() {
        if (bar.openId === "tasks" && !bar.popupFocus) bar.click("tasks");
    }

    function editorFlick() {
        return editorScroll.contentItem;
    }

    function restoreEditorScroll(targetY) {
        const f = editorFlick();
        if (!f) return;
        Qt.callLater(function() {
            const maxY = Math.max(0, f.contentHeight - f.height);
            f.contentY = Math.max(0, Math.min(targetY, maxY));
        });
    }

    function restoreBoardScroll(targetY) {
        Qt.callLater(function() {
            const maxY = Math.max(0, boardFlick.contentHeight - boardFlick.height);
            boardFlick.contentY = Math.max(0, Math.min(targetY, maxY));
        });
    }

    function triggerCelebration(label, color, sceneX, sceneY, burst) {
        toastText = label;
        toastColor = color;
        toastOriginX = Math.max(70, Math.min(root.width - 70, sceneX));
        toastOriginY = Math.max(70, Math.min(root.height - 70, sceneY));
        toastAnim.restart();
        if (burst) burstAnim.restart();
    }

    function save() {
        if (!dirty || (saving && submittedRevision === revision)) return;
        saving = true;
        submittedRevision = revision;
        bar.action("tasks", "save", JSON.stringify({text: editor.text, base: baseText, revision: root.revision}));
    }

    function runBoardOp(payloadObj) {
        pinFocus();
        if (dirty) save();
        payloadObj.text = editor.text;
        payloadObj.base = baseText;
        saving = true;
        bar.action("tasks", "board_op", JSON.stringify(payloadObj));
    }

    function switchMode(nextMode) {
        if (viewMode === nextMode) return;
        if (viewMode === "markdown" && dirty) save();
        viewMode = nextMode;
        if (nextMode === "markdown") {
            const f = editorFlick();
            const y = f ? f.contentY : 0;
            if (focusable) editor.forceActiveFocus();
            restoreEditorScroll(y);
        }
    }

    function isSectionCollapsed(secId) {
        return !!collapsedSections[secId];
    }

    function toggleSectionCollapse(secId) {
        const next = Object.assign({}, collapsedSections);
        next[secId] = !next[secId];
        collapsedSections = next;
    }

    function itemMatchesFilter(it) {
        const doneVal = optimisticDone.hasOwnProperty(it.line) ? optimisticDone[it.line] : it.done;
        if (filterMode === "open" && (it.kind !== "checkbox" || doneVal === true)) return false;
        if (filterMode === "done" && (it.kind !== "checkbox" || doneVal !== true)) return false;
        if (filterMode === "notes" && it.kind !== "bullet") return false;
        if (filterMode === "claimed" && (!it.claimedBy || it.claimedBy.length === 0)) return false;
        const q = searchQuery.trim().toLowerCase();
        if (q !== "") {
            const inText = (it.text || "").toLowerCase().indexOf(q) !== -1;
            const inNotes = (it.notes || []).some(n => (n.text || "").toLowerCase().indexOf(q) !== -1);
            if (!inText && !inNotes) return false;
        }
        return true;
    }

    function filteredItems(section) {
        const items = section.items || [];
        return items.filter(it => itemMatchesFilter(it));
    }

    function sectionVisible(section) {
        const q = searchQuery.trim().toLowerCase();
        if (q !== "" && (section.title || "").toLowerCase().indexOf(q) !== -1) return true;
        const matched = filteredItems(section);
        if (matched.length > 0) return true;
        return filterMode === "all" && q === "" && (section.items || []).length === 0;
    }

    function submitQuickAdd(forceKind) {
        const body = quickAddInput.text.trim();
        if (!body) return;
        const kind = forceKind || quickKind;
        const pt = quickAddInput.mapToItem(root, quickAddInput.width * 0.5, 0);
        quickAddInput.text = "";
        triggerCelebration(kind === "task" ? "+2 XP · Task added" : "+2 XP · Note captured", accentCyan, pt.x, pt.y + 12, false);
        runBoardOp({op: "add", body: body, kind: kind, sectionLine: targetSectionLine});
    }

    function submitNewSection() {
        const title = newSectionInput.text.trim();
        if (!title) return;
        newSectionInput.text = "";
        addingSection = false;
        runBoardOp({op: "add_section", title: title});
    }

    function syncTargetSection(options) {
        if (!options || options.length === 0) {
            targetSectionLine = -1;
            targetSectionLabel = "Inbox";
            return;
        }
        const match = options.find(o => o.line === targetSectionLine);
        if (match) {
            targetSectionLabel = match.label;
        } else {
            targetSectionLine = options[0].line;
            targetSectionLabel = options[0].label;
        }
    }

    function toggleMarkdownLineCheckbox() {
        const text = editor.text;
        const pos = editor.cursorPosition;
        const lineStart = text.lastIndexOf("\n", Math.max(0, pos - 1)) + 1;
        let lineEnd = text.indexOf("\n", pos);
        if (lineEnd === -1) lineEnd = text.length;
        const line = text.slice(lineStart, lineEnd);
        let updated = line;
        if (/^(\s*(?:[-*+] )?)\[ \] /.test(line)) {
            updated = line.replace(/^(\s*(?:[-*+] )?)\[ \] /, "$1[x] ");
        } else if (/^(\s*(?:[-*+] )?)\[[xX]\] /.test(line)) {
            updated = line.replace(/^(\s*(?:[-*+] )?)\[[xX]\] /, "$1[ ] ");
        } else if (/^(\s*[-*+] )/.test(line)) {
            updated = line.replace(/^(\s*[-*+] )/, "$1[ ] ");
        } else {
            updated = "- [ ] " + line;
        }
        const delta = updated.length - line.length;
        const f = editorFlick();
        const savedY = f ? f.contentY : 0;
        editor.text = text.slice(0, lineStart) + updated + text.slice(lineEnd);
        editor.cursorPosition = Math.max(lineStart, Math.min(editor.length, pos + delta));
        restoreEditorScroll(savedY);
    }

    function indentMarkdownLine(outdent) {
        const text = editor.text;
        const pos = editor.cursorPosition;
        const lineStart = text.lastIndexOf("\n", Math.max(0, pos - 1)) + 1;
        let lineEnd = text.indexOf("\n", pos);
        if (lineEnd === -1) lineEnd = text.length;
        const line = text.slice(lineStart, lineEnd);
        let updated = line;
        let delta = 0;
        if (outdent) {
            if (line.startsWith("  ")) {
                updated = line.slice(2);
                delta = -2;
            } else if (line.startsWith("\t") || line.startsWith(" ")) {
                updated = line.slice(1);
                delta = -1;
            } else {
                return;
            }
        } else {
            updated = "  " + line;
            delta = 2;
        }
        const f = editorFlick();
        const savedY = f ? f.contentY : 0;
        editor.text = text.slice(0, lineStart) + updated + text.slice(lineEnd);
        editor.cursorPosition = Math.max(lineStart, Math.min(editor.length, pos + delta));
        restoreEditorScroll(savedY);
    }

    function handleMarkdownEnter() {
        const text = editor.text;
        const pos = editor.cursorPosition;
        const lineStart = text.lastIndexOf("\n", Math.max(0, pos - 1)) + 1;
        const beforeCursor = text.slice(lineStart, pos);
        // If current line is an empty list marker, clear the marker instead of nesting empty bullets.
        const emptyList = /^(\s*)(?:[-*+] (?:\[[ xX]\] )?)$/.exec(beforeCursor);
        if (emptyList) {
            const f = editorFlick();
            const savedY = f ? f.contentY : 0;
            editor.text = text.slice(0, lineStart) + text.slice(pos);
            editor.cursorPosition = lineStart;
            restoreEditorScroll(savedY);
            return true;
        }
        const listPrefix = /^(\s*)([-*+] )(\[[ xX]\] )?/.exec(beforeCursor);
        if (listPrefix) {
            const indent = listPrefix[1] || "";
            const bullet = listPrefix[2] || "- ";
            const box = listPrefix[3] ? "[ ] " : "";
            const insert = "\n" + indent + bullet + box;
            const f = editorFlick();
            const savedY = f ? f.contentY : 0;
            editor.insert(pos, insert);
            restoreEditorScroll(savedY);
            return true;
        }
        return false;
    }

    onContentChanged: {
        if (content.text === undefined || dirty) return;
        const wasLoaded = root.loaded;
        const ef = editorFlick();
        const prevEditorY = ef ? ef.contentY : 0;
        const prevCursor = editor.cursorPosition;
        const prevBoardY = boardFlick.contentY;

        const targetCursor = wasLoaded ? Math.min(prevCursor, content.text.length) : 0;
        const targetEditorY = wasLoaded ? prevEditorY : 0;
        const textChanged = editor.text !== content.text;

        baseText = content.baseText !== undefined ? content.baseText : content.text;
        dirty = !!content.editorDirty;
        revision = content.editorRevision || 0;
        saving = !!content.saving;
        saveError = !!content.saveError;
        saveErrorMessage = content.saveErrorMessage || "";

        applyingContent = true;
        if (textChanged) {
            editor.text = content.text;
            editor.cursorPosition = targetCursor;
        }
        applyingContent = false;
        loaded = true;
        if (textChanged) {
            // Qt 6 TextArea can defer cursor/viewport updates after text or readOnly changes;
            // enforce the desired cursor and scroll position on the next tick too.
            Qt.callLater(function() {
                if (!root.dirty && editor.text === content.text) {
                    editor.cursorPosition = Math.min(targetCursor, editor.length);
                }
                const f = editorFlick();
                if (f) {
                    const maxY = Math.max(0, f.contentHeight - f.height);
                    f.contentY = Math.max(0, Math.min(targetEditorY, maxY));
                }
            });
        }

        if (content.board) {
            const b = content.board;
            const newStats = b.stats || root.gameStats;
            if (wasLoaded && lastKnownLevel > 0 && newStats.level > lastKnownLevel) {
                triggerCelebration(
                    "★ LEVEL " + newStats.level + " · " + newStats.rank + "!",
                    accentAmber,
                    root.width / 2,
                    90,
                    true
                );
            }
            lastKnownLevel = newStats.level || 1;
            gameStats = newStats;
            optimisticDone = ({});
            if (JSON.stringify(boardSections) !== JSON.stringify(b.sections || [])) {
                boardSections = b.sections || [];
            }
            sectionOptions = b.sectionOptions || [];
            syncTargetSection(sectionOptions);
            restoreBoardScroll(wasLoaded ? prevBoardY : 0);
        }
    }

    Component.onDestruction: save()

    Connections {
        target: bar
        function onPopupChanged() { if (bar.openId !== "tasks") root.save(); }
        function onActionFinished(itemId, name, payload, success, message) {
            if (itemId !== "tasks") return;
            root.saving = bar.hasPendingActions("tasks");
            root.saveError = !success;
            root.saveErrorMessage = message;
            if (name === "save" && success) {
                const edit = JSON.parse(payload);
                const saved = edit.text;
                root.baseText = saved;
                if (!root.saving && editor.text === saved && edit.revision === root.revision) {
                    root.dirty = false;
                }
            }
            if (name === "board_op" && !success) {
                root.optimisticDone = ({});
            }
        }
    }

    Timer { id: saveTimer; interval: 1500; onTriggered: root.save() }

    readonly property bool focusable: bar.popupFocus
    onFocusableChanged: {
        if (!focusable) return;
        if (effectiveMode === "markdown") {
            // Preserve scroll position across focus acquisition so clicking near
            // the top never jumps the ScrollView to the bottom.
            const f = editorFlick();
            const savedY = f ? f.contentY : 0;
            editor.forceActiveFocus();
            restoreEditorScroll(savedY);
        }
    }
    Component.onCompleted: {
        if (focusable && effectiveMode === "markdown") {
            editor.forceActiveFocus();
            restoreEditorScroll(0);
        }
    }

    Shortcut {
        sequence: "Ctrl+E"
        enabled: root.hasBoard
        onActivated: root.switchMode(root.viewMode === "tasks" ? "markdown" : "tasks")
    }
    Shortcut {
        sequence: "Ctrl+S"
        onActivated: root.save()
    }

    // Clicking anywhere on a hover-opened Tasks popup pins keyboard focus
    // without disturbing scroll position.
    TapHandler {
        acceptedButtons: Qt.LeftButton
        onPressedChanged: if (pressed) root.pinFocus()
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 8

        // ── Header + Gamification Pills + Mode Switcher ──
        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Label {
                text: "Tasks"
                color: Theme.text
                font.bold: true
                font.pixelSize: 17
            }

            // Level + Rank pill
            Rectangle {
                visible: root.hasBoard
                implicitWidth: lvlRow.implicitWidth + 14
                implicitHeight: 22
                radius: 11
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0.0; color: Qt.rgba(61 / 255, 174 / 255, 233 / 255, 0.28) }
                    GradientStop { position: 1.0; color: Qt.rgba(46 / 255, 204 / 255, 113 / 255, 0.28) }
                }
                border.width: 1
                border.color: Qt.alpha(root.accentCyan, 0.45)
                RowLayout {
                    id: lvlRow
                    anchors.centerIn: parent
                    spacing: 4
                    Label {
                        text: "LVL " + root.gameStats.level
                        color: root.accentCyan
                        font.bold: true
                        font.pixelSize: 11
                    }
                    Label {
                        text: "· " + root.gameStats.rank
                        color: Theme.text
                        font.pixelSize: 11
                        opacity: 0.9
                    }
                }
                HoverHandler { id: lvlHover }
                ToolTip.visible: lvlHover.hovered
                ToolTip.text: root.gameStats.totalXp + " total XP ("
                    + root.gameStats.levelXp + "/" + root.gameStats.nextLevelXp + " to Level "
                    + (root.gameStats.level + 1) + ")"
            }

            // Daily streak pill
            Rectangle {
                visible: root.hasBoard && root.gameStats.streakDays > 0
                implicitWidth: streakLbl.implicitWidth + 12
                implicitHeight: 22
                radius: 11
                color: root.gameStats.streakActiveToday
                    ? Qt.rgba(246 / 255, 185 / 255, 59 / 255, 0.22)
                    : Qt.rgba(1, 1, 1, 0.06)
                border.width: 1
                border.color: root.gameStats.streakActiveToday
                    ? Qt.alpha(root.accentAmber, 0.6)
                    : Qt.alpha(Theme.text, 0.16)
                Label {
                    id: streakLbl
                    anchors.centerIn: parent
                    text: "🔥 " + root.gameStats.streakDays + "d"
                    color: root.gameStats.streakActiveToday ? root.accentAmber : Qt.alpha(Theme.text, 0.75)
                    font.bold: true
                    font.pixelSize: 11
                }
                HoverHandler { id: streakHover }
                ToolTip.visible: streakHover.hovered
                ToolTip.text: root.gameStats.streakActiveToday
                    ? root.gameStats.streakDays + "-day streak active today!"
                    : root.gameStats.streakDays + "-day streak — complete a task today to keep it alive!"
            }

            // Daily goal pill
            Rectangle {
                visible: root.hasBoard
                readonly property bool goalHit: root.gameStats.doneToday >= root.gameStats.dailyGoal
                implicitWidth: dailyLbl.implicitWidth + 12
                implicitHeight: 22
                radius: 11
                color: goalHit
                    ? Qt.rgba(46 / 255, 204 / 255, 113 / 255, 0.24)
                    : Qt.rgba(1, 1, 1, 0.06)
                border.width: 1
                border.color: goalHit
                    ? Qt.alpha(root.accentGreen, 0.6)
                    : Qt.alpha(Theme.text, 0.14)
                Label {
                    id: dailyLbl
                    anchors.centerIn: parent
                    text: (parent.goalHit ? "★ " : "⚡ ") + root.gameStats.doneToday + "/" + root.gameStats.dailyGoal
                    color: parent.goalHit ? root.accentGreen : Qt.alpha(Theme.text, 0.85)
                    font.bold: true
                    font.pixelSize: 11
                }
                HoverHandler { id: dailyHover }
                ToolTip.visible: dailyHover.hovered
                ToolTip.text: parent.goalHit
                    ? "Daily goal reached (" + root.gameStats.doneToday + " tasks completed today)!"
                    : "Daily goal: " + root.gameStats.doneToday + " of " + root.gameStats.dailyGoal + " tasks done today"
            }

            Item { Layout.fillWidth: true }

            // Segmented mode toggle: Board vs Raw Markdown
            Rectangle {
                visible: root.hasBoard
                implicitWidth: modeRow.implicitWidth + 4
                implicitHeight: 26
                radius: 6
                color: Qt.rgba(0, 0, 0, 0.35)
                border.width: 1
                border.color: Qt.alpha(Theme.text, 0.12)
                RowLayout {
                    id: modeRow
                    anchors.centerIn: parent
                    spacing: 2
                    Rectangle {
                        objectName: "modeTasksBtn"
                        implicitWidth: boardBtnLbl.implicitWidth + 14
                        implicitHeight: 22
                        radius: 4
                        color: root.viewMode === "tasks" ? Qt.alpha(root.accentCyan, 0.28) : "transparent"
                        Label {
                            id: boardBtnLbl
                            anchors.centerIn: parent
                            text: "✓ Board"
                            color: root.viewMode === "tasks" ? Theme.text : Qt.alpha(Theme.text, 0.6)
                            font.bold: root.viewMode === "tasks"
                            font.pixelSize: 11
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.switchMode("tasks")
                        }
                    }
                    Rectangle {
                        objectName: "modeMarkdownBtn"
                        implicitWidth: mdBtnLbl.implicitWidth + 14
                        implicitHeight: 22
                        radius: 4
                        color: root.viewMode === "markdown" ? Qt.alpha(root.accentCyan, 0.28) : "transparent"
                        Label {
                            id: mdBtnLbl
                            anchors.centerIn: parent
                            text: "</> .md"
                            color: root.viewMode === "markdown" ? Theme.text : Qt.alpha(Theme.text, 0.6)
                            font.bold: root.viewMode === "markdown"
                            font.pixelSize: 11
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.switchMode("markdown")
                        }
                    }
                }
            }

            ToolButton {
                implicitWidth: 26
                implicitHeight: 26
                icon.source: "image://icon/internet-services"
                icon.color: "transparent"
                ToolTip.visible: hovered
                ToolTip.text: "Open TASKS.md on GitHub"
                onClicked: {
                    Qt.openUrlExternally("https://github.com/zackees/tasks/blob/main/TASKS.md");
                    bar.close();
                }
            }
        }

        // ── Animated XP Bar + Sync Status ──
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4

            Rectangle {
                visible: root.hasBoard
                Layout.fillWidth: true
                height: 6
                radius: 3
                color: Qt.rgba(1, 1, 1, 0.08)
                clip: true
                Rectangle {
                    height: parent.height
                    width: Math.max(parent.width * root.gameStats.levelProgress, root.gameStats.levelProgress > 0 ? 6 : 0)
                    radius: 3
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0.0; color: root.accentCyan }
                        GradientStop { position: 1.0; color: root.accentGreen }
                    }
                    Behavior on width {
                        NumberAnimation { duration: 420; easing.type: Easing.OutCubic }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Label {
                    visible: root.hasBoard
                    text: root.gameStats.levelXp + "/" + root.gameStats.nextLevelXp + " XP · "
                        + root.gameStats.openCount + " open · "
                        + root.gameStats.doneCount + " done · "
                        + root.gameStats.noteCount + " notes"
                    color: Theme.text
                    opacity: 0.58
                    font.pixelSize: 11
                }
                Item { Layout.fillWidth: true }
                Label {
                    text: !root.loaded ? "loading…"
                        : root.saveError ? "Save failed; draft kept"
                        : root.saving ? "saving…"
                        : root.dirty ? "editing…"
                        : root.content.synced ? "synced" : "local commit · syncs at 0/6/12/18h"
                    color: root.saveError ? Theme.negative : Theme.text
                    opacity: root.saveError ? 0.95 : 0.55
                    font.pixelSize: 11
                    HoverHandler { id: saveStatusHover }
                    ToolTip.visible: saveStatusHover.hovered && root.saveError
                    ToolTip.text: root.saveErrorMessage
                }
            }
        }

        // ── Save Error Recovery Banner ──
        Rectangle {
            visible: root.saveError
            Layout.fillWidth: true
            implicitHeight: errRow.implicitHeight + 12
            radius: 6
            color: Qt.rgba(229 / 255, 50 / 255, 45 / 255, 0.18)
            border.width: 1
            border.color: Qt.alpha(Theme.negative, 0.5)
            RowLayout {
                id: errRow
                anchors.fill: parent
                anchors.margins: 6
                spacing: 8
                Label {
                    Layout.fillWidth: true
                    text: root.saveErrorMessage || "Save failed or TASKS.md changed outside this editor."
                    color: Theme.text
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
                Button {
                    text: "Retry save"
                    enabled: !root.saving
                    onClicked: root.save()
                }
                Button {
                    text: "Discard draft"
                    enabled: !root.saving
                    onClicked: {
                        root.dirty = false;
                        bar.discardDraft("tasks");
                    }
                }
            }
        }

        // ── INTERACTIVE BOARD MODE ──
        ColumnLayout {
            visible: root.effectiveMode === "tasks"
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 8

            // Quick-capture bar (always pinned at top — never scroll to jot a thought!)
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: captureCol.implicitHeight + 14
                radius: 8
                color: Qt.rgba(0, 0, 0, 0.28)
                border.width: 1
                border.color: quickAddInput.activeFocus ? Qt.alpha(root.accentCyan, 0.65) : root.cardBorder

                ColumnLayout {
                    id: captureCol
                    anchors.fill: parent
                    anchors.margins: 7
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        TextField {
                            id: quickAddInput
                            objectName: "quickAddInput"
                            Layout.fillWidth: true
                            placeholderText: root.quickKind === "task"
                                ? "Add a task… (Enter = task, Shift+Enter = note)"
                                : "Jot a markdown note… (Enter = note, Shift+Enter = task)"
                            color: Theme.text
                            placeholderTextColor: Qt.alpha(Theme.text, 0.42)
                            font.pixelSize: 13
                            background: null
                            selectByMouse: true
                            TapHandler {
                                acceptedButtons: Qt.LeftButton
                                onPressedChanged: {
                                    if (pressed) {
                                        root.pinFocus();
                                        quickAddInput.forceActiveFocus();
                                    }
                                }
                            }
                            Keys.onReturnPressed: event => {
                                const alt = (event.modifiers & Qt.ShiftModifier) !== 0;
                                const kind = alt ? (root.quickKind === "task" ? "note" : "task") : root.quickKind;
                                root.submitQuickAdd(kind);
                            }
                            Keys.onEnterPressed: event => {
                                const alt = (event.modifiers & Qt.ShiftModifier) !== 0;
                                const kind = alt ? (root.quickKind === "task" ? "note" : "task") : root.quickKind;
                                root.submitQuickAdd(kind);
                            }
                        }

                        // Submit button
                        Rectangle {
                            implicitWidth: addBtnLbl.implicitWidth + 16
                            implicitHeight: 26
                            radius: 5
                            color: quickAddInput.text.trim().length > 0
                                ? root.accentCyan
                                : Qt.rgba(1, 1, 1, 0.08)
                            Label {
                                id: addBtnLbl
                                anchors.centerIn: parent
                                text: "+ Add"
                                color: quickAddInput.text.trim().length > 0 ? "#11161a" : Qt.alpha(Theme.text, 0.45)
                                font.bold: true
                                font.pixelSize: 11
                            }
                            MouseArea {
                                anchors.fill: parent
                                enabled: quickAddInput.text.trim().length > 0
                                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: root.submitQuickAdd("")
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        // Target section picker pill
                        Rectangle {
                            id: secPickerBtn
                            implicitWidth: Math.min(260, secPickerLbl.implicitWidth + 16)
                            implicitHeight: 22
                            radius: 5
                            color: Qt.rgba(1, 1, 1, 0.06)
                            border.width: 1
                            border.color: Qt.alpha(Theme.text, 0.12)
                            Label {
                                id: secPickerLbl
                                anchors.centerIn: parent
                                width: Math.min(implicitWidth, 244)
                                elide: Text.ElideMiddle
                                text: "↳ " + (root.targetSectionLabel || "Top Items") + " ▾"
                                color: Qt.alpha(Theme.text, 0.8)
                                font.pixelSize: 11
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.pinFocus();
                                    sectionMenu.popup(secPickerBtn, 0, secPickerBtn.height + 2);
                                }
                            }
                            Menu {
                                id: sectionMenu
                                Repeater {
                                    model: root.sectionOptions
                                    MenuItem {
                                        text: modelData.label
                                        onTriggered: {
                                            root.targetSectionLine = modelData.line;
                                            root.targetSectionLabel = modelData.label;
                                        }
                                    }
                                }
                            }
                        }

                        // Task vs Note kind toggle pill
                        Rectangle {
                            implicitWidth: kindToggleLbl.implicitWidth + 14
                            implicitHeight: 22
                            radius: 5
                            color: root.quickKind === "task"
                                ? Qt.alpha(root.accentGreen, 0.18)
                                : Qt.alpha(root.accentCyan, 0.18)
                            border.width: 1
                            border.color: root.quickKind === "task"
                                ? Qt.alpha(root.accentGreen, 0.45)
                                : Qt.alpha(root.accentCyan, 0.45)
                            Label {
                                id: kindToggleLbl
                                anchors.centerIn: parent
                                text: root.quickKind === "task" ? "☐ Task" : "• Note"
                                color: Theme.text
                                font.pixelSize: 11
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.quickKind = root.quickKind === "task" ? "note" : "task"
                            }
                        }

                        Item { Layout.fillWidth: true }

                        Label {
                            text: "Ctrl+E for raw .md"
                            color: Theme.text
                            opacity: 0.35
                            font.pixelSize: 10
                        }
                    }
                }
            }

            // Filter pills + live search + + Section
            RowLayout {
                Layout.fillWidth: true
                spacing: 5

                Repeater {
                    model: [
                        {id: "all", label: "All"},
                        {id: "open", label: "Open (" + root.gameStats.openCount + ")"},
                        {id: "done", label: "Done (" + root.gameStats.doneCount + ")"},
                        {id: "notes", label: "Notes (" + root.gameStats.noteCount + ")"},
                        {id: "claimed", label: "⚙ Agent (" + root.gameStats.claimedCount + ")", hideWhenZero: true}
                    ]
                    delegate: Rectangle {
                        visible: !modelData.hideWhenZero || root.gameStats.claimedCount > 0
                        readonly property bool active: root.filterMode === modelData.id
                        implicitWidth: fLbl.implicitWidth + 14
                        implicitHeight: 24
                        radius: 12
                        color: active ? Qt.alpha(root.accentCyan, 0.25) : Qt.rgba(1, 1, 1, 0.05)
                        border.width: 1
                        border.color: active ? Qt.alpha(root.accentCyan, 0.65) : Qt.alpha(Theme.text, 0.1)
                        Label {
                            id: fLbl
                            anchors.centerIn: parent
                            text: modelData.label
                            color: active ? Theme.text : Qt.alpha(Theme.text, 0.72)
                            font.bold: active
                            font.pixelSize: 11
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.filterMode = modelData.id
                        }
                    }
                }

                Item { Layout.fillWidth: true }

                // Search filter box
                Rectangle {
                    Layout.preferredWidth: 148
                    implicitHeight: 24
                    radius: 12
                    color: Qt.rgba(0, 0, 0, 0.28)
                    border.width: 1
                    border.color: searchInput.activeFocus ? Qt.alpha(root.accentCyan, 0.55) : Qt.alpha(Theme.text, 0.12)
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 8
                        anchors.rightMargin: 6
                        spacing: 4
                        TextField {
                            id: searchInput
                            Layout.fillWidth: true
                            placeholderText: "Filter…"
                            color: Theme.text
                            placeholderTextColor: Qt.alpha(Theme.text, 0.4)
                            font.pixelSize: 11
                            background: null
                            leftPadding: 0
                            rightPadding: 0
                            topPadding: 0
                            bottomPadding: 0
                            onTextChanged: root.searchQuery = text
                            TapHandler {
                                acceptedButtons: Qt.LeftButton
                                onPressedChanged: {
                                    if (pressed) {
                                        root.pinFocus();
                                        searchInput.forceActiveFocus();
                                    }
                                }
                            }
                        }
                        Label {
                            visible: searchInput.text.length > 0
                            text: "×"
                            color: Qt.alpha(Theme.text, 0.65)
                            font.pixelSize: 13
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: searchInput.text = ""
                            }
                        }
                    }
                }

                // + Section button
                Rectangle {
                    implicitWidth: addSecLbl.implicitWidth + 12
                    implicitHeight: 24
                    radius: 12
                    color: root.addingSection ? Qt.alpha(root.accentCyan, 0.22) : Qt.rgba(1, 1, 1, 0.05)
                    border.width: 1
                    border.color: Qt.alpha(Theme.text, 0.14)
                    Label {
                        id: addSecLbl
                        anchors.centerIn: parent
                        text: "+ #"
                        color: Qt.alpha(Theme.text, 0.8)
                        font.bold: true
                        font.pixelSize: 11
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.pinFocus();
                            root.addingSection = !root.addingSection;
                            if (root.addingSection) Qt.callLater(() => newSectionInput.forceActiveFocus());
                        }
                    }
                    HoverHandler { id: addSecHover }
                    ToolTip.visible: addSecHover.hovered
                    ToolTip.text: "Add a new Markdown # section"
                }
            }

            // Inline new-section bar
            Rectangle {
                visible: root.addingSection
                Layout.fillWidth: true
                implicitHeight: 34
                radius: 6
                color: Qt.rgba(0, 0, 0, 0.3)
                border.width: 1
                border.color: Qt.alpha(root.accentCyan, 0.5)
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 10
                    anchors.rightMargin: 6
                    spacing: 6
                    Label { text: "#"; color: root.accentCyan; font.bold: true; font.pixelSize: 13 }
                    TextField {
                        id: newSectionInput
                        Layout.fillWidth: true
                        placeholderText: "New section heading…"
                        color: Theme.text
                        placeholderTextColor: Qt.alpha(Theme.text, 0.42)
                        font.pixelSize: 12
                        background: null
                        Keys.onReturnPressed: root.submitNewSection()
                        Keys.onEnterPressed: root.submitNewSection()
                        Keys.onEscapePressed: { text = ""; root.addingSection = false; }
                    }
                    Button { text: "Create"; enabled: newSectionInput.text.trim().length > 0; onClicked: root.submitNewSection() }
                }
            }

            // Scrollable section cards
            Flickable {
                id: boardFlick
                objectName: "tasksBoardScroll"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: width
                contentHeight: sectionsCol.implicitHeight + 12
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: sectionsCol
                    width: boardFlick.width - 10
                    spacing: 8

                    Repeater {
                        model: root.boardSections
                        delegate: Rectangle {
                            id: secCard
                            required property var modelData
                            readonly property var secItems: root.filteredItems(modelData)
                            readonly property bool collapsed: root.isSectionCollapsed(modelData.id)
                            readonly property int secTotalTasks: (modelData.openCount || 0) + (modelData.doneCount || 0)
                            readonly property bool secAllDone: secTotalTasks > 0 && (modelData.openCount || 0) === 0

                            visible: root.sectionVisible(modelData)
                            Layout.fillWidth: true
                            implicitHeight: secInner.implicitHeight + 16
                            radius: 8
                            color: root.cardBg
                            border.width: 1
                            border.color: secAllDone ? Qt.alpha(root.accentGreen, 0.32) : root.cardBorder

                            ColumnLayout {
                                id: secInner
                                anchors.fill: parent
                                anchors.margins: 8
                                spacing: 4

                                // Section header row
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    HoverHandler { id: secHeadHover }

                                    Label {
                                        text: secCard.collapsed ? "▸" : "▾"
                                        color: root.accentCyan
                                        font.pixelSize: 12
                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.toggleSectionCollapse(secCard.modelData.id)
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 0
                                        Label {
                                            visible: (secCard.modelData.breadcrumb || "") !== ""
                                            text: secCard.modelData.breadcrumb || ""
                                            color: Theme.text
                                            opacity: 0.45
                                            font.pixelSize: 10
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            text: secCard.modelData.title
                                            color: Theme.text
                                            font.bold: true
                                            font.pixelSize: secCard.modelData.level <= 1 ? 14 : 13
                                            elide: Text.ElideRight
                                        }
                                        TapHandler {
                                            acceptedButtons: Qt.LeftButton
                                            onTapped: root.toggleSectionCollapse(secCard.modelData.id)
                                        }
                                    }

                                    // Section completion pill
                                    Rectangle {
                                        visible: secCard.secTotalTasks > 0
                                        implicitWidth: secCountLbl.implicitWidth + 10
                                        implicitHeight: 18
                                        radius: 9
                                        color: secCard.secAllDone
                                            ? Qt.alpha(root.accentGreen, 0.24)
                                            : Qt.rgba(1, 1, 1, 0.08)
                                        Label {
                                            id: secCountLbl
                                            anchors.centerIn: parent
                                            text: secCard.secAllDone
                                                ? "✓ " + secCard.modelData.doneCount
                                                : secCard.modelData.doneCount + "/" + secCard.secTotalTasks
                                            color: secCard.secAllDone ? root.accentGreen : Qt.alpha(Theme.text, 0.72)
                                            font.bold: secCard.secAllDone
                                            font.pixelSize: 10
                                        }
                                    }

                                    // Quick-add directly into THIS section
                                    Rectangle {
                                        opacity: secHeadHover.hovered ? 1.0 : 0.4
                                        implicitWidth: 20
                                        implicitHeight: 20
                                        radius: 5
                                        color: secAddMouse.containsMouse ? Qt.alpha(root.accentCyan, 0.28) : "transparent"
                                        Label {
                                            anchors.centerIn: parent
                                            text: "+"
                                            color: root.accentCyan
                                            font.bold: true
                                            font.pixelSize: 13
                                        }
                                        MouseArea {
                                            id: secAddMouse
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                root.pinFocus();
                                                root.targetSectionLine = secCard.modelData.line;
                                                root.targetSectionLabel = (secCard.modelData.breadcrumb
                                                    ? secCard.modelData.breadcrumb + " / " : "") + secCard.modelData.title;
                                                quickAddInput.forceActiveFocus();
                                            }
                                        }
                                        ToolTip.visible: secAddMouse.containsMouse
                                        ToolTip.text: "Add to " + secCard.modelData.title
                                    }
                                }

                                // Items list inside section
                                Repeater {
                                    model: secCard.collapsed ? [] : secCard.secItems
                                    delegate: Rectangle {
                                        id: itemRow
                                        required property var modelData
                                        readonly property bool isCheckbox: modelData.kind === "checkbox"
                                        readonly property bool isDone: root.optimisticDone.hasOwnProperty(modelData.line)
                                            ? root.optimisticDone[modelData.line]
                                            : (modelData.done === true)
                                        readonly property bool isEditing: root.editingLine === modelData.line

                                        Layout.fillWidth: true
                                        Layout.leftMargin: Math.min(modelData.depth || 0, 3) * 16
                                        implicitHeight: itemCol.implicitHeight + 8
                                        radius: 6
                                        color: rowHover.hovered ? Qt.rgba(1, 1, 1, 0.055) : "transparent"

                                        HoverHandler { id: rowHover }

                                        ColumnLayout {
                                            id: itemCol
                                            anchors.fill: parent
                                            anchors.leftMargin: 6
                                            anchors.rightMargin: 6
                                            anchors.topMargin: 4
                                            anchors.bottomMargin: 4
                                            spacing: 3

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 8

                                                // Checkbox OR Bullet indicator
                                                Item {
                                                    Layout.alignment: Qt.AlignTop
                                                    Layout.topMargin: 2
                                                    implicitWidth: 18
                                                    implicitHeight: 18

                                                    Rectangle {
                                                        id: checkBoxRect
                                                        visible: itemRow.isCheckbox
                                                        anchors.fill: parent
                                                        radius: 5
                                                        color: itemRow.isDone ? root.accentGreen : "transparent"
                                                        border.width: itemRow.isDone ? 0 : 1.5
                                                        border.color: checkMouse.containsMouse
                                                            ? root.accentCyan
                                                            : Qt.alpha(Theme.text, 0.42)
                                                        Behavior on color { ColorAnimation { duration: 150 } }
                                                        Label {
                                                            visible: itemRow.isDone
                                                            anchors.centerIn: parent
                                                            text: "✓"
                                                            color: "#0e1512"
                                                            font.bold: true
                                                            font.pixelSize: 12
                                                        }
                                                        MouseArea {
                                                            id: checkMouse
                                                            anchors.fill: parent
                                                            hoverEnabled: true
                                                            cursorShape: Qt.PointingHandCursor
                                                            onClicked: {
                                                                const nextDone = !itemRow.isDone;
                                                                const nextOpt = Object.assign({}, root.optimisticDone);
                                                                nextOpt[itemRow.modelData.line] = nextDone;
                                                                root.optimisticDone = nextOpt;
                                                                if (nextDone) {
                                                                    const pt = checkBoxRect.mapToItem(root, 12, 0);
                                                                    const xp = itemRow.modelData.xp || 10;
                                                                    root.triggerCelebration("+" + xp + " XP!", root.accentGreen, pt.x + 28, pt.y, true);
                                                                }
                                                                root.runBoardOp({op: "toggle", line: itemRow.modelData.line});
                                                            }
                                                        }
                                                    }

                                                    // Plain bullet dot (hovering shows 1-click convert to checkbox)
                                                    Item {
                                                        visible: !itemRow.isCheckbox
                                                        anchors.fill: parent
                                                        Rectangle {
                                                            visible: !bulletMouse.containsMouse
                                                            anchors.centerIn: parent
                                                            width: 6
                                                            height: 6
                                                            radius: 3
                                                            color: Qt.alpha(root.accentCyan, 0.72)
                                                        }
                                                        Label {
                                                            visible: bulletMouse.containsMouse
                                                            anchors.centerIn: parent
                                                            text: "☐"
                                                            color: root.accentCyan
                                                            font.pixelSize: 13
                                                        }
                                                        MouseArea {
                                                            id: bulletMouse
                                                            anchors.fill: parent
                                                            hoverEnabled: true
                                                            cursorShape: Qt.PointingHandCursor
                                                            onClicked: root.runBoardOp({op: "convert", line: itemRow.modelData.line})
                                                        }
                                                        ToolTip.visible: bulletMouse.containsMouse
                                                        ToolTip.text: "Convert note to checkable task"
                                                    }
                                                }

                                                // Rendered Markdown label OR inline TextField editor
                                                Label {
                                                    visible: !itemRow.isEditing
                                                    Layout.fillWidth: true
                                                    text: itemRow.modelData.richHtml || itemRow.modelData.text
                                                    textFormat: Text.RichText
                                                    wrapMode: Text.Wrap
                                                    color: Theme.text
                                                    opacity: itemRow.isDone ? 0.48 : 0.94
                                                    font.strikeout: itemRow.isDone
                                                    font.pixelSize: 13
                                                    onLinkActivated: link => {
                                                        Qt.openUrlExternally(link);
                                                        bar.close();
                                                    }
                                                    TapHandler {
                                                        acceptedButtons: Qt.LeftButton
                                                        onDoubleTapped: {
                                                            root.pinFocus();
                                                            root.editingLine = itemRow.modelData.line;
                                                            root.editingText = itemRow.modelData.text;
                                                        }
                                                    }
                                                }

                                                TextField {
                                                    id: inlineEditor
                                                    visible: itemRow.isEditing
                                                    Layout.fillWidth: true
                                                    text: itemRow.isEditing ? root.editingText : ""
                                                    color: Theme.text
                                                    font.pixelSize: 13
                                                    selectByMouse: true
                                                    background: Rectangle {
                                                        radius: 4
                                                        color: Qt.rgba(0, 0, 0, 0.42)
                                                        border.width: 1
                                                        border.color: root.accentCyan
                                                    }
                                                    onVisibleChanged: if (visible) Qt.callLater(() => { forceActiveFocus(); selectAll(); })
                                                    Keys.onReturnPressed: {
                                                        const body = text.trim();
                                                        root.editingLine = -1;
                                                        if (body && body !== itemRow.modelData.text) {
                                                            root.runBoardOp({op: "edit", line: itemRow.modelData.line, body: body});
                                                        }
                                                    }
                                                    Keys.onEnterPressed: {
                                                        const body = text.trim();
                                                        root.editingLine = -1;
                                                        if (body && body !== itemRow.modelData.text) {
                                                            root.runBoardOp({op: "edit", line: itemRow.modelData.line, body: body});
                                                        }
                                                    }
                                                    Keys.onEscapePressed: root.editingLine = -1
                                                }

                                                // Agent claimed badge
                                                Rectangle {
                                                    visible: !itemRow.isEditing && (itemRow.modelData.claimedBy || []).length > 0
                                                    Layout.alignment: Qt.AlignTop
                                                    implicitWidth: claimLbl.implicitWidth + 10
                                                    implicitHeight: 18
                                                    radius: 9
                                                    color: Qt.alpha(root.accentPurple, 0.28)
                                                    border.width: 1
                                                    border.color: Qt.alpha(root.accentPurple, 0.65)
                                                    Label {
                                                        id: claimLbl
                                                        anchors.centerIn: parent
                                                        text: "⚙ " + (itemRow.modelData.claimedBy || []).join(", ")
                                                        color: "#d4c4ff"
                                                        font.pixelSize: 10
                                                        font.bold: true
                                                    }
                                                }

                                                // Subtle row hover actions: Edit & Delete
                                                RowLayout {
                                                    visible: !itemRow.isEditing && rowHover.hovered
                                                    Layout.alignment: Qt.AlignTop
                                                    spacing: 2
                                                    Label {
                                                        text: "✎"
                                                        color: Qt.alpha(Theme.text, 0.65)
                                                        font.pixelSize: 12
                                                        padding: 2
                                                        MouseArea {
                                                            anchors.fill: parent
                                                            cursorShape: Qt.PointingHandCursor
                                                            onClicked: {
                                                                root.pinFocus();
                                                                root.editingLine = itemRow.modelData.line;
                                                                root.editingText = itemRow.modelData.text;
                                                            }
                                                        }
                                                    }
                                                    Label {
                                                        text: "×"
                                                        color: Qt.alpha(Theme.negative, 0.8)
                                                        font.pixelSize: 14
                                                        padding: 2
                                                        MouseArea {
                                                            anchors.fill: parent
                                                            cursorShape: Qt.PointingHandCursor
                                                            onClicked: root.runBoardOp({op: "delete", line: itemRow.modelData.line})
                                                        }
                                                    }
                                                }
                                            }

                                            // Agent notes attached beneath item
                                            Repeater {
                                                model: itemRow.modelData.notes || []
                                                delegate: Label {
                                                    required property var modelData
                                                    Layout.fillWidth: true
                                                    Layout.leftMargin: 26
                                                    text: "⚙ " + modelData.agent + " (" + modelData.date + "): " + modelData.text
                                                    color: "#c8b6ff"
                                                    opacity: 0.78
                                                    font.pixelSize: 11
                                                    wrapMode: Text.Wrap
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Friendly empty-filter state
                    Label {
                        visible: root.loaded && root.boardSections.filter(s => root.sectionVisible(s)).length === 0
                        Layout.fillWidth: true
                        Layout.topMargin: 24
                        horizontalAlignment: Text.AlignHCenter
                        text: root.searchQuery.trim() !== ""
                            ? "No tasks or notes match \"" + root.searchQuery.trim() + "\"."
                            : root.filterMode === "done"
                                ? "No completed tasks yet — check one off for +10 XP!"
                                : "Clean slate! Capture a task or note above."
                        color: Theme.text
                        opacity: 0.55
                        font.pixelSize: 13
                    }
                }
            }
        }

        // ── RAW MARKDOWN EDITOR MODE (scroll-to-bottom bug fixed!) ──
        ColumnLayout {
            visible: root.effectiveMode === "markdown"
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 6

            ScrollView {
                id: editorScroll
                objectName: "tasksEditorScroll"
                Layout.fillWidth: true
                Layout.fillHeight: true
                background: Rectangle {
                    radius: 6
                    color: Qt.rgba(0, 0, 0, 0.28)
                    border.width: 1
                    border.color: editor.activeFocus ? Qt.alpha(root.accentCyan, 0.55) : Qt.alpha(Theme.text, 0.1)
                }
                TextArea {
                    id: editor
                    objectName: "tasksEditor"
                    color: Theme.text
                    selectionColor: Qt.alpha(Theme.highlight, 0.5)
                    font.family: "monospace"
                    font.pixelSize: 13
                    wrapMode: TextEdit.Wrap
                    textFormat: TextEdit.PlainText
                    selectByMouse: true
                    readOnly: !root.loaded
                    background: null
                    TapHandler {
                        acceptedButtons: Qt.LeftButton
                        onPressedChanged: {
                            if (!pressed) return;
                            const f = root.editorFlick();
                            const savedY = f ? f.contentY : 0;
                            const pt = point.position;
                            editor.cursorPosition = editor.positionAt(pt.x, pt.y);
                            if (bar.openId === "tasks" && !bar.popupFocus) bar.click("tasks");
                            root.restoreEditorScroll(savedY);
                        }
                    }
                    Keys.onPressed: event => {
                        if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter)
                            && (event.modifiers & Qt.ControlModifier)) {
                            root.toggleMarkdownLineCheckbox();
                            event.accepted = true;
                        } else if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter)
                            && event.modifiers === Qt.NoModifier) {
                            if (root.handleMarkdownEnter()) event.accepted = true;
                        } else if (event.key === Qt.Key_Tab) {
                            root.indentMarkdownLine(false);
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Backtab) {
                            root.indentMarkdownLine(true);
                            event.accepted = true;
                        }
                    }
                    onTextChanged: {
                        if (!root.loaded || root.applyingContent) return;
                        if (!root.dirty && text === root.baseText) return;
                        root.dirty = true;
                        root.revision = bar.setDraft("tasks", text, root.baseText);
                        saveTimer.restart();
                    }
                }
            }

            // Handy Markdown mini-toolbar
            RowLayout {
                visible: root.hasBoard
                Layout.fillWidth: true
                spacing: 6
                Button {
                    text: "+ Task"
                    onClicked: {
                        const f = root.editorFlick();
                        const y = f ? f.contentY : 0;
                        editor.insert(editor.cursorPosition, "- [ ] ");
                        editor.forceActiveFocus();
                        root.restoreEditorScroll(y);
                    }
                }
                Button {
                    text: "+ Heading"
                    onClicked: {
                        const f = root.editorFlick();
                        const y = f ? f.contentY : 0;
                        editor.insert(editor.cursorPosition, "\n## ");
                        editor.forceActiveFocus();
                        root.restoreEditorScroll(y);
                    }
                }
                Button {
                    text: "Toggle [x]"
                    onClicked: {
                        root.toggleMarkdownLineCheckbox();
                        editor.forceActiveFocus();
                    }
                }
                Item { Layout.fillWidth: true }
                Label {
                    text: editor.lineCount + " lines · Enter continues list · Ctrl+Enter toggles"
                    color: Theme.text
                    opacity: 0.45
                    font.pixelSize: 11
                }
                Button {
                    text: "Save"
                    enabled: root.dirty && !root.saving
                    onClicked: root.save()
                }
            }
        }
    }

    // ── Non-blocking XP Toast + Particle Micro-Burst Overlay ──
    Item {
        anchors.fill: parent
        z: 100
        enabled: false

        Repeater {
            model: 8
            delegate: Rectangle {
                required property int index
                readonly property real angle: index * Math.PI / 4
                readonly property real dist: 28 * root.burstProgress
                visible: root.burstProgress < 0.99
                width: 6 * (1 - root.burstProgress * 0.5)
                height: width
                radius: width / 2
                color: index % 3 === 0 ? root.accentGreen : (index % 3 === 1 ? root.accentCyan : root.accentAmber)
                opacity: Math.max(0, 1 - root.burstProgress)
                x: root.toastOriginX - 24 + Math.cos(angle) * dist - width / 2
                y: root.toastOriginY + 8 + Math.sin(angle) * dist - height / 2
            }
        }

        Rectangle {
            id: xpToast
            opacity: 0
            x: root.toastOriginX - width / 2
            y: root.toastOriginY
            implicitWidth: xpToastLbl.implicitWidth + 16
            implicitHeight: 24
            radius: 12
            color: Qt.rgba(16 / 255, 22 / 255, 26 / 255, 0.92)
            border.width: 1
            border.color: root.toastColor
            Label {
                id: xpToastLbl
                anchors.centerIn: parent
                text: root.toastText
                color: root.toastColor
                font.bold: true
                font.pixelSize: 12
            }
        }

        ParallelAnimation {
            id: toastAnim
            NumberAnimation {
                target: xpToast
                property: "y"
                from: root.toastOriginY
                to: root.toastOriginY - 34
                duration: 850
                easing.type: Easing.OutCubic
            }
            SequentialAnimation {
                NumberAnimation { target: xpToast; property: "opacity"; from: 0; to: 1; duration: 110 }
                PauseAnimation { duration: 420 }
                NumberAnimation { target: xpToast; property: "opacity"; from: 1; to: 0; duration: 320 }
            }
        }

        NumberAnimation {
            id: burstAnim
            target: root
            property: "burstProgress"
            from: 0.0
            to: 1.0
            duration: 420
            easing.type: Easing.OutQuad
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ApplicationWindow {
    id: win
    width: 1240
    height: 840
    minimumWidth: 920
    minimumHeight: 640
    visible: true
    title: "MSTR Strategy"
    color: win.bgColor

    // Exact Strategy & Bitcoin palette mirroring GitHub Pages (site/styles.css)
    readonly property bool isLight: theme.light
    readonly property bool isDanish: translator.language.indexOf("da") === 0
    readonly property bool rightToLeft: Qt.application.layoutDirection === Qt.RightToLeft

    property bool showNeonPanel: true
    property int workbenchTab: 0 // 0 = Gemini AI-chat, 1 = Saxo vs. Nordnet (5y)

    readonly property color btcOrange: isLight ? "#D97706" : "#F7931A"
    readonly property color btcOrangeText: isLight ? "#FFFFFF" : "#0D0E12"
    readonly property color strategyRed: isLight ? "#C81E1E" : "#FF4B33"
    readonly property color buyGreen: isLight ? "#15803D" : "#22C55E"
    readonly property color bgColor: isLight ? "#FAF7F2" : "#0C0E13"
    readonly property color cardColor: isLight ? "#FFFFFF" : "#141821"
    readonly property color elevatedColor: isLight ? "#F3EDE4" : "#1B202C"
    readonly property color selectedCardColor: isLight ? "#FFF7ED" : "#1D202A"
    readonly property color barTrackColor: isLight ? "#ECE6DC" : "#252A36"
    readonly property color borderColor: isLight ? "#E4DDD2" : "#252B38"
    readonly property color briefingBorderColor: isLight ? "#E8C38E" : "#6A471B"
    readonly property color inkColor: isLight ? "#14161A" : "#F4F6FA"
    readonly property color mutedColor: isLight ? "#5B616E" : "#96A0B3"
    readonly property int cardRadius: Math.max(theme.radius, 8)
    readonly property int pillRadius: Math.max(Math.min(6, theme.radius), 4)

    Material.theme: isLight ? Material.Light : Material.Dark
    Material.accent: btcOrange
    Material.background: bgColor
    Material.foreground: inkColor

    // Pause single-key shortcuts whenever a modal is open or a text input has focus.
    readonly property bool typing: resetDialog.opened || keyDialog.opened || help.opened || chatInput.activeFocus

    Shortcut { sequence: "1"; enabled: !win.typing; onActivated: backend.selectStrategy(0) }
    Shortcut { sequence: "2"; enabled: !win.typing; onActivated: backend.selectStrategy(1) }
    Shortcut { sequence: "3"; enabled: !win.typing; onActivated: backend.selectStrategy(2) }
    Shortcut { sequence: "4"; enabled: !win.typing; onActivated: backend.selectStrategy(3) }
    Shortcut { sequence: "R"; enabled: !win.typing && !backend.busy; onActivated: backend.refresh(true) }
    Shortcut { sequence: "Space"; enabled: !win.typing && !backend.busy && backend.hasData; onActivated: backend.rebalanceSelected() }
    Shortcut { sequence: "N"; enabled: !win.typing; onActivated: { win.workbenchTab = 0; win.showNeonPanel = !win.showNeonPanel; } }
    Shortcut {
        sequence: "D"
        enabled: !win.typing && !backend.chatBusy && backend.hasData
        onActivated: {
            win.jumpToChat();
            backend.requestDailyAdvice(win.isDanish);
        }
    }
    Shortcut { sequence: "?"; enabled: !resetDialog.opened && !keyDialog.opened && !chatInput.activeFocus; onActivated: help.opened ? help.close() : help.open() }
    Shortcut { sequence: "Q"; enabled: !win.typing; onActivated: Qt.quit() }
    Shortcut { sequence: "Ctrl+Q"; onActivated: Qt.quit() }

    function formatNumber(val, decimals) {
        const lang = translator.language;
        void lang;
        return Number(val || 0).toLocaleString(Qt.locale(), "f", decimals);
    }

    function formatDkk(val, decimals) {
        return qsTr("%1 DKK").arg(formatNumber(val, decimals));
    }

    function signalColor(code) {
        if (code === "BUY") return win.buyGreen;
        if (code === "SELL" || code === "REDUCE") return win.strategyRed;
        if (code === "HOLD") return win.btcOrange;
        return win.mutedColor;
    }

    function signalBg(code) {
        if (code === "BUY") return win.isLight ? "#DCFCE7" : "#122B1E";
        if (code === "SELL" || code === "REDUCE") return win.isLight ? "#FEE2E2" : "#301619";
        if (code === "HOLD") return win.isLight ? "#FEF3C7" : "#2D2112";
        return win.isLight ? "#F3EFE8" : "#1F2430";
    }

    function brokerMinDkk() {
        const minDkk = Number(backend.broker.min_commission_dkk || 0);
        const minUsd = Number(backend.broker.min_commission_usd || 0);
        return Math.max(minDkk, minUsd * Number(backend.usddkk || 6.85));
    }

    function statusBannerText() {
        const code = backend.statusCode;
        if (code === "loading") return qsTr("Fetching latest MSTR & Bitcoin market data...");
        if (code === "rebalancing") return qsTr("Running paper rebalance...");
        if (code === "resetting") return qsTr("Resetting paper account...");
        if (code === "updated") return qsTr("Updated with latest market close (%1)").arg(backend.marketDate);
        if (code === "rebalanced") return qsTr("Paper trade executed: %1").arg(backend.statusDetail);
        if (code === "no_trade") return qsTr("Paper account already matches target allocation.");
        if (code === "reset") return qsTr("Paper account reset to 10,000 DKK.");
        if (code === "error") return qsTr("Error: %1").arg(backend.statusDetail);
        return "";
    }

    function jumpToChat() {
        win.showNeonPanel = true;
        win.workbenchTab = 0;
        const maxY = Math.max(0, mainFlick.contentHeight - mainFlick.height);
        mainFlick.contentY = maxY;
        chatInput.forceActiveFocus();
    }

    function sendChatMessage() {
        const text = chatInput.text.trim();
        if (text === "" || backend.chatBusy)
            return;
        chatInput.text = "";
        backend.askNeon(text);
    }

    function brokerRowStats(brokerId) {
        const comp = backend.brokerComparison[brokerId];
        if (!comp) return null;
        const sid = String(backend.selectedStrategy.id || "ensemble");
        const strats = comp.strategies || {};
        return {
            profile: comp.profile || {},
            stats: strats[sid] || {}
        };
    }

    Item {
        anchors.fill: parent
        LayoutMirroring.enabled: win.rightToLeft
        LayoutMirroring.childrenInherit: true

        ColumnLayout {
            anchors.fill: parent
            spacing: 0

            // STICKY TOPBAR (Mirrors GitHub Pages .topbar)
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 62
                color: win.cardColor

                Rectangle {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    height: 1
                    color: win.borderColor
                }

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 20
                    anchors.rightMargin: 20
                    spacing: 16

                    // Brand emblem + title
                    RowLayout {
                        spacing: 10

                        Rectangle {
                            Layout.preferredWidth: 34
                            Layout.preferredHeight: 34
                            radius: win.pillRadius
                            color: win.btcOrange

                            Label {
                                anchors.centerIn: parent
                                text: "₿"
                                color: win.btcOrangeText
                                font.pixelSize: 19
                                font.weight: Font.Bold
                            }
                        }

                        ColumnLayout {
                            spacing: 0
                            RowLayout {
                                spacing: 6
                                Label {
                                    text: "MSTR Strategy"
                                    color: win.inkColor
                                    font.pixelSize: 16
                                    font.weight: Font.Bold
                                }
                                Rectangle {
                                    Layout.preferredWidth: 6
                                    Layout.preferredHeight: 6
                                    radius: 3
                                    color: win.strategyRed
                                }
                            }
                            Label {
                                text: backend.marketDate !== ""
                                      ? qsTr("Daily signals · %1").arg(backend.marketDate)
                                      : qsTr("Daily signals")
                                color: win.mutedColor
                                font.pixelSize: 12
                            }
                        }
                    }

                    Item { Layout.fillWidth: true }

                    // Live Market Strip
                    RowLayout {
                        spacing: 22
                        visible: backend.hasData

                        ColumnLayout {
                            spacing: 1
                            Label { text: "MSTR"; color: win.strategyRed; font.pixelSize: 11; font.weight: Font.DemiBold }
                            Label {
                                text: "$" + win.formatNumber(backend.mstrUsd, 2) + " · " + win.formatDkk(backend.mstrDkk, 0)
                                color: win.inkColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                        }

                        ColumnLayout {
                            spacing: 1
                            Label { text: "Bitcoin"; color: win.btcOrange; font.pixelSize: 11; font.weight: Font.DemiBold }
                            Label {
                                text: "$" + win.formatNumber(backend.btcUsd, 0)
                                color: win.inkColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                        }

                        ColumnLayout {
                            spacing: 1
                            Label { text: "VIX"; color: win.mutedColor; font.pixelSize: 11; font.weight: Font.DemiBold }
                            Label {
                                readonly property double vixVal: Number(backend.quant.vix_close || 20)
                                text: win.formatNumber(vixVal, 1)
                                color: vixVal >= 32 ? win.strategyRed : (vixVal >= 25 ? win.btcOrange : win.inkColor)
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                        }

                        ColumnLayout {
                            spacing: 1
                            Label { text: "USD/DKK"; color: win.mutedColor; font.pixelSize: 11; font.weight: Font.DemiBold }
                            Label {
                                text: win.formatNumber(backend.usddkk, 2)
                                color: win.inkColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                        }
                    }

                    Item { Layout.fillWidth: true }

                    // Broker Picker + Refresh + Help (Right side of topbar)
                    RowLayout {
                        spacing: 8

                        Label {
                            text: qsTr("Broker:")
                            color: win.mutedColor
                            font.pixelSize: 12
                        }

                        ComboBox {
                            id: brokerCombo
                            objectName: "brokerCombo"
                            readonly property var brokerIds: ["saxo_auto", "saxo_usd", "nordnet_auto", "nordnet_usd"]
                            model: [
                                qsTr("Saxo Bank (DKK / ASK)"),
                                qsTr("Saxo Bank (USD account)"),
                                qsTr("Nordnet (DKK / ASK)"),
                                qsTr("Nordnet (USD account)")
                            ]
                            currentIndex: Math.max(0, brokerIds.indexOf(backend.brokerProfile))
                            enabled: !backend.busy
                            focusPolicy: Qt.NoFocus
                            font.pixelSize: 12
                            Layout.preferredWidth: 196
                            Layout.preferredHeight: 36
                            onActivated: function(idx) {
                                if (idx >= 0 && idx < brokerIds.length)
                                    backend.setBrokerProfile(brokerIds[idx]);
                            }
                        }

                        Button {
                            id: refreshButton
                            objectName: "refreshButton"
                            text: backend.busy ? qsTr("Updating...") : qsTr("Refresh")
                            enabled: !backend.busy
                            focusPolicy: Qt.NoFocus
                            Material.roundedScale: theme.radius
                            onClicked: backend.refresh(true)
                        }

                        ToolButton {
                            objectName: "helpButton"
                            text: "?"
                            font.weight: Font.DemiBold
                            focusPolicy: Qt.NoFocus
                            onClicked: help.opened ? help.close() : help.open()
                        }
                    }
                }
            }

            // SCROLLABLE MAIN SHELL (Mirrors GitHub Pages .shell)
            Flickable {
                id: mainFlick
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: width
                contentHeight: shellCol.implicitHeight + 36
                boundsBehavior: Flickable.StopAtBounds

                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: shellCol
                    width: Math.min(parent.width - 36, 1220)
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.top: parent.top
                    anchors.topMargin: 16
                    spacing: 14

                    // Degraded Data Warning Banner
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: degradedLbl.implicitHeight + 18
                        visible: backend.dataDegraded && backend.dataWarningText !== ""
                        radius: win.pillRadius
                        color: win.isLight ? "#FEE2E2" : "#2D1418"
                        border.color: win.strategyRed
                        border.width: 1

                        Label {
                            id: degradedLbl
                            anchors.fill: parent
                            anchors.margins: 9
                            text: backend.dataWarningText
                            color: win.strategyRed
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                            wrapMode: Text.Wrap
                        }
                    }

                    // Transient Status / Error Banner
                    Rectangle {
                        id: statusBanner
                        objectName: "statusBanner"
                        Layout.fillWidth: true
                        Layout.preferredHeight: 34
                        visible: win.statusBannerText() !== ""
                        radius: win.pillRadius
                        color: backend.hasError
                               ? (win.isLight ? "#FEE2E2" : "#301619")
                               : (win.isLight ? "#FFF3E0" : "#221D15")
                        border.color: backend.hasError ? win.strategyRed : win.btcOrange
                        border.width: 1

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            spacing: 10

                            BusyIndicator {
                                Layout.preferredWidth: 16
                                Layout.preferredHeight: 16
                                running: backend.busy
                                visible: backend.busy
                            }

                            Label {
                                Layout.fillWidth: true
                                text: win.statusBannerText()
                                color: backend.hasError ? win.strategyRed : win.inkColor
                                font.pixelSize: 12
                                elide: Text.ElideRight
                            }
                        }
                    }

                    // FEE STRIP CARD (Mirrors GitHub Pages .fee-strip with 3px orange left bar)
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: feeStripCol.implicitHeight + 22
                        visible: backend.hasData
                        radius: win.pillRadius
                        color: win.cardColor
                        border.color: win.borderColor
                        border.width: 1
                        clip: true

                        Rectangle {
                            anchors.left: parent.left
                            anchors.top: parent.top
                            anchors.bottom: parent.bottom
                            width: 3
                            color: win.btcOrange
                        }

                        ColumnLayout {
                            id: feeStripCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 16
                            anchors.rightMargin: 14
                            spacing: 4

                            Label {
                                Layout.fillWidth: true
                                readonly property string bName: win.isDanish
                                    ? String(backend.broker.name_da || "Saxo Bank (DKK / ASK)")
                                    : String(backend.broker.name_en || "Saxo Bank (DKK / ASK)")
                                readonly property string bNote: win.isDanish
                                    ? String(backend.broker.note_da || "")
                                    : String(backend.broker.note_en || "")
                                text: qsTr("%1: %2 (min. ~%3/trade)")
                                    .arg(bName)
                                    .arg(bNote)
                                    .arg(win.formatDkk(win.brokerMinDkk(), 0))
                                color: win.inkColor
                                font.pixelSize: 13
                                wrapMode: Text.Wrap
                            }

                            Label {
                                Layout.fillWidth: true
                                text: qsTr("Excl. Danish tax (17% ASK mark-to-market · 27%/42% equity income)")
                                color: win.mutedColor
                                font.pixelSize: 12
                                wrapMode: Text.Wrap
                            }
                        }
                    }

                    // SECTION HEADER: Daily Recommendations
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12

                        Label {
                            text: qsTr("Daily buy and sell recommendations")
                            color: win.inkColor
                            font.pixelSize: 17
                            font.weight: Font.Bold
                        }

                        Item { Layout.fillWidth: true }

                        Label {
                            text: qsTr("Long-only in DKK · Next-Day Open (zero look-ahead) · Select 1-4")
                            color: win.mutedColor
                            font.pixelSize: 12
                        }
                    }

                    // FULL-WIDTH 2x2 STRATEGY CARDS (Mirrors GitHub Pages .strategy-grid)
                    GridLayout {
                        id: strategyGrid
                        objectName: "strategyGrid"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        columns: 2
                        uniformCellWidths: true
                        rowSpacing: 12
                        columnSpacing: 12
                        visible: backend.hasData

                        Repeater {
                            model: backend.strategies
                            delegate: Rectangle {
                                id: card
                                required property int index
                                required property var modelData
                                readonly property bool selected: backend.selectedIndex === index
                                readonly property double weightPct: Number(modelData.target_weight_pct || 0)
                                readonly property string sigCode: String(modelData.signal || "CASH")
                                readonly property double estFee: Number(modelData.est_commission_dkk || 0) + Number(modelData.est_fx_fee_dkk || 0)

                                objectName: "strategyCard_" + index
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Layout.preferredWidth: 1
                                Layout.preferredHeight: 162
                                clip: true
                                radius: win.cardRadius
                                color: selected ? win.selectedCardColor : win.cardColor
                                border.color: selected ? win.btcOrange : win.borderColor
                                border.width: selected ? 2 : 1

                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: backend.selectStrategy(card.index)
                                }

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 16
                                    spacing: 8

                                    // Row 1: Index + Name + Signal Pill
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: 8

                                        Rectangle {
                                            Layout.preferredWidth: 22
                                            Layout.preferredHeight: 22
                                            radius: 4
                                            color: card.selected ? win.btcOrange : win.barTrackColor

                                            Label {
                                                anchors.centerIn: parent
                                                text: String(card.index + 1)
                                                color: card.selected ? win.btcOrangeText : win.mutedColor
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                            }
                                        }

                                        Label {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            text: String(card.modelData.name || "")
                                            color: win.inkColor
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            elide: Text.ElideRight
                                        }

                                        Rectangle {
                                            Layout.preferredHeight: 24
                                            Layout.preferredWidth: signalLabel.implicitWidth + 16
                                            radius: win.pillRadius
                                            color: win.signalBg(card.sigCode)
                                            border.color: win.signalColor(card.sigCode)
                                            border.width: 1

                                            Label {
                                                id: signalLabel
                                                anchors.centerIn: parent
                                                text: win.isDanish
                                                      ? String(card.modelData.action_da || "")
                                                      : String(card.modelData.action_en || "")
                                                color: win.signalColor(card.sigCode)
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                            }
                                        }
                                    }

                                    // Row 2: Big % MSTR + MSTR/Cash/Fee split
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: 8

                                        Label {
                                            text: qsTr("%1% MSTR").arg(win.formatNumber(card.weightPct, 0))
                                            color: card.weightPct > 0 ? win.btcOrange : win.inkColor
                                            font.pixelSize: 22
                                            font.weight: Font.Bold
                                            font.letterSpacing: -0.3
                                        }

                                        Item { Layout.fillWidth: true }

                                        Label {
                                            Layout.maximumWidth: card.width * 0.64
                                            text: card.weightPct > 0
                                                  ? qsTr("MSTR: %1 · Cash: %2 · Fee ~%3")
                                                        .arg(win.formatDkk(card.modelData.target_mstr_dkk, 0))
                                                        .arg(win.formatDkk(card.modelData.target_cash_dkk, 0))
                                                        .arg(win.formatDkk(card.estFee, 0))
                                                  : qsTr("MSTR: %1 · Cash: %2")
                                                        .arg(win.formatDkk(card.modelData.target_mstr_dkk, 0))
                                                        .arg(win.formatDkk(card.modelData.target_cash_dkk, 0))
                                            color: win.mutedColor
                                            font.pixelSize: 12
                                            elide: Text.ElideRight
                                        }
                                    }

                                    // Row 3: Allocation progress bar
                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.preferredHeight: 6
                                        radius: 3
                                        color: win.barTrackColor

                                        Rectangle {
                                            width: Math.max(0, Math.min(parent.width, parent.width * (card.weightPct / 100.0)))
                                            height: parent.height
                                            radius: 3
                                            color: card.sigCode === "BUY" ? win.buyGreen : win.btcOrange
                                        }
                                    }

                                    // Row 4: Short rationale
                                    Label {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        text: win.isDanish
                                              ? String(card.modelData.reason_da || "")
                                              : String(card.modelData.reason_en || "")
                                        color: win.mutedColor
                                        font.pixelSize: 12
                                        elide: Text.ElideRight
                                    }

                                    Item { Layout.fillHeight: true }

                                    // Row 5: 3-column 5y footer (Return | Fees | Max DD)
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: 12

                                        Label {
                                            readonly property double retPct: Number(card.modelData.backtest_return_pct || 0)
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            text: qsTr("5y: %1 (%2%)")
                                                .arg(win.formatDkk(card.modelData.backtest_final_dkk, 0))
                                                .arg((retPct >= 0 ? "+" : "") + win.formatNumber(retPct, 1))
                                            color: retPct >= 0 ? win.buyGreen : win.strategyRed
                                            font.pixelSize: 12
                                            font.weight: Font.Bold
                                            elide: Text.ElideRight
                                        }

                                        Label {
                                            text: qsTr("Fees: %1").arg(win.formatDkk(card.modelData.backtest_total_cost_dkk, 0))
                                            color: win.mutedColor
                                            font.pixelSize: 12
                                        }

                                        Item { Layout.fillWidth: true }

                                        Label {
                                            text: qsTr("Max DD -%1%").arg(win.formatNumber(card.modelData.backtest_max_dd_pct, 1))
                                            color: win.strategyRed
                                            font.pixelSize: 12
                                            font.weight: Font.Medium
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Loading state before first payload
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 200
                        visible: !backend.hasData
                        radius: win.cardRadius
                        color: win.cardColor
                        border.color: win.borderColor
                        border.width: 1

                        ColumnLayout {
                            anchors.centerIn: parent
                            spacing: 10
                            BusyIndicator { Layout.alignment: Qt.AlignHCenter; running: backend.busy }
                            Label {
                                Layout.alignment: Qt.AlignHCenter
                                text: qsTr("Loading MSTR Strategy signals from qtmath...")
                                color: win.mutedColor
                                font.pixelSize: 14
                            }
                        }
                    }

                    // 50/50 GUIDANCE SPLIT: Today's Action Guide (Left) | Daily AI Advice (Right)
                    GridLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        columns: 2
                        uniformCellWidths: true
                        columnSpacing: 12
                        rowSpacing: 12
                        visible: backend.hasData

                        // LEFT: Today's Action Guide
                        Rectangle {
                            id: guideCard
                            objectName: "guideCard"
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.preferredWidth: 1
                            Layout.fillHeight: true
                            Layout.minimumHeight: guideCol.implicitHeight + 32
                            radius: win.cardRadius
                            color: win.cardColor
                            border.color: win.borderColor
                            border.width: 1

                            ColumnLayout {
                                id: guideCol
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                anchors.margins: 16
                                spacing: 8

                                Label {
                                    Layout.fillWidth: true
                                    text: qsTr("Today's action guide: %1").arg(String(backend.selectedStrategy.name || ""))
                                    color: win.btcOrange
                                    font.pixelSize: 15
                                    font.weight: Font.Bold
                                    elide: Text.ElideRight
                                }

                                Label {
                                    Layout.fillWidth: true
                                    readonly property bool ivOk: Boolean(backend.quant.iv_available) && Number(backend.quant.atm_iv_pct || 0) > 0
                                    readonly property double atmIv: Number(backend.quant.atm_iv_pct || 0)
                                    text: ivOk
                                          ? qsTr("GARCH %1% · IV %2% · VIX %3 · z %4")
                                                .arg(win.formatNumber(backend.quant.garch_ann_vol_pct, 0))
                                                .arg(win.formatNumber(atmIv, 0))
                                                .arg(win.formatNumber(backend.quant.vix_close, 1))
                                                .arg((Number(backend.quant.spread_zscore || 0) >= 0 ? "+" : "") + win.formatNumber(backend.quant.spread_zscore, 2))
                                          : qsTr("GARCH %1% · VIX %2 · z %3")
                                                .arg(win.formatNumber(backend.quant.garch_ann_vol_pct, 0))
                                                .arg(win.formatNumber(backend.quant.vix_close, 1))
                                                .arg((Number(backend.quant.spread_zscore || 0) >= 0 ? "+" : "") + win.formatNumber(backend.quant.spread_zscore, 2))
                                    color: win.mutedColor
                                    font.pixelSize: 12
                                    elide: Text.ElideRight
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.topMargin: 4
                                    spacing: 10
                                    Label {
                                        Layout.preferredWidth: 86
                                        Layout.alignment: Qt.AlignTop
                                        text: qsTr("Action")
                                        color: win.inkColor
                                        font.pixelSize: 13
                                        font.weight: Font.DemiBold
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        text: win.isDanish
                                              ? String(backend.selectedStrategy.guide_action_da || backend.selectedStrategy.reason_da || "")
                                              : String(backend.selectedStrategy.guide_action_en || backend.selectedStrategy.reason_en || "")
                                        color: win.inkColor
                                        font.pixelSize: 13
                                        lineHeight: 1.35
                                        wrapMode: Text.Wrap
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Label {
                                        Layout.preferredWidth: 86
                                        Layout.alignment: Qt.AlignTop
                                        text: qsTr("Fees & FX")
                                        color: win.inkColor
                                        font.pixelSize: 13
                                        font.weight: Font.DemiBold
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        readonly property string brokerName: win.isDanish
                                            ? String(backend.broker.name_da || "")
                                            : String(backend.broker.name_en || "")
                                        readonly property string brokerNote: win.isDanish
                                            ? String(backend.broker.note_da || "")
                                            : String(backend.broker.note_en || "")
                                        readonly property double estComm: Number(backend.selectedStrategy.est_commission_dkk || 0)
                                        readonly property double estFx: Number(backend.selectedStrategy.est_fx_fee_dkk || 0)
                                        text: Number(backend.selectedStrategy.target_mstr_dkk || 0) > 0
                                              ? qsTr("Est. trade: comm %1 + FX %2 · %3")
                                                    .arg(win.formatDkk(estComm, 0))
                                                    .arg(win.formatDkk(estFx, 0))
                                                    .arg(brokerNote)
                                              : qsTr("%1: 0 DKK today (100% cash). %2").arg(brokerName).arg(brokerNote)
                                        color: win.mutedColor
                                        font.pixelSize: 12
                                        lineHeight: 1.35
                                        wrapMode: Text.Wrap
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Label {
                                        Layout.preferredWidth: 86
                                        Layout.alignment: Qt.AlignTop
                                        text: qsTr("Why")
                                        color: win.inkColor
                                        font.pixelSize: 13
                                        font.weight: Font.DemiBold
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        text: win.isDanish
                                              ? String(backend.selectedStrategy.guide_why_da || "")
                                              : String(backend.selectedStrategy.guide_why_en || "")
                                        color: win.mutedColor
                                        font.pixelSize: 12
                                        lineHeight: 1.35
                                        wrapMode: Text.Wrap
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Label {
                                        Layout.preferredWidth: 86
                                        Layout.alignment: Qt.AlignTop
                                        text: qsTr("Next trigger")
                                        color: win.inkColor
                                        font.pixelSize: 13
                                        font.weight: Font.DemiBold
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        text: win.isDanish
                                              ? String(backend.selectedStrategy.guide_watch_da || "")
                                              : String(backend.selectedStrategy.guide_watch_en || "")
                                        color: win.mutedColor
                                        font.pixelSize: 12
                                        lineHeight: 1.35
                                        wrapMode: Text.Wrap
                                    }
                                }
                            }
                        }

                        // RIGHT: Daily AI Advice (Mirrors GitHub Pages .briefing-panel)
                        Rectangle {
                            id: briefingCard
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.preferredWidth: 1
                            Layout.fillHeight: true
                            Layout.minimumHeight: briefingCol.implicitHeight + 32
                            radius: win.cardRadius
                            color: win.cardColor
                            border.color: win.briefingBorderColor
                            border.width: 1

                            ColumnLayout {
                                id: briefingCol
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                anchors.margins: 16
                                spacing: 10

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 10

                                    Label {
                                        text: qsTr("Daily AI advice")
                                        color: win.btcOrange
                                        font.pixelSize: 15
                                        font.weight: Font.Bold
                                    }

                                    Item { Layout.fillWidth: true }

                                    Label {
                                        readonly property string src: String(backend.briefing.source || "qtmath")
                                        readonly property string bDate: String(backend.briefing.date || backend.marketDate)
                                        text: src === "gemini"
                                              ? qsTr("Google Gemini · %1").arg(bDate)
                                              : qsTr("Daily quant summary · %1").arg(bDate)
                                        color: win.mutedColor
                                        font.pixelSize: 12
                                    }

                                    Label {
                                        text: qsTr("Open Gemini chat")
                                        color: win.btcOrange
                                        font.pixelSize: 12
                                        font.weight: Font.DemiBold
                                        font.underline: true

                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: win.jumpToChat()
                                        }
                                    }
                                }

                                Label {
                                    Layout.fillWidth: true
                                    text: String(backend.briefing.text || "") !== ""
                                          ? String(backend.briefing.text)
                                          : qsTr("Click 'Open Gemini chat' to ask Neon for today's briefing.")
                                    textFormat: Text.MarkdownText
                                    color: win.inkColor
                                    font.pixelSize: 13
                                    lineHeight: 1.45
                                    wrapMode: Text.Wrap
                                }
                            }
                        }
                    }

                    // COMPACT PAPER ACCOUNT BAR (Always 1 click away)
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 68
                        visible: backend.hasData
                        radius: win.cardRadius
                        color: win.cardColor
                        border.color: win.btcOrange
                        border.width: 1

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 16
                            anchors.rightMargin: 16
                            spacing: 14

                            ColumnLayout {
                                spacing: 2
                                RowLayout {
                                    spacing: 10
                                    Label {
                                        text: qsTr("Paper account")
                                        color: win.inkColor
                                        font.pixelSize: 14
                                        font.weight: Font.DemiBold
                                    }
                                    Label {
                                        readonly property double pnl: Number(backend.paper.pnl_dkk || 0)
                                        objectName: "paperEquityLabel"
                                        text: win.formatDkk(backend.paper.equity_dkk, 2)
                                        color: pnl >= 0 ? win.buyGreen : win.strategyRed
                                        font.pixelSize: 15
                                        font.weight: Font.Bold
                                    }
                                }
                                Label {
                                    text: qsTr("Cash %1 · MSTR %2 (%3%) · Fees %4")
                                        .arg(win.formatDkk(backend.paper.cash_dkk, 0))
                                        .arg(win.formatNumber(backend.paper.shares, 0))
                                        .arg(win.formatNumber(backend.paper.current_weight_pct, 0))
                                        .arg(win.formatDkk(backend.paper.total_cost_dkk, 0))
                                    color: win.mutedColor
                                    font.pixelSize: 12
                                }
                            }

                            Item { Layout.fillWidth: true }

                            Button {
                                id: rebalanceButton
                                objectName: "rebalanceButton"
                                text: qsTr("Rebalance (%1)").arg(String(backend.selectedStrategy.name || ""))
                                highlighted: true
                                enabled: !backend.busy && backend.hasData
                                focusPolicy: Qt.NoFocus
                                Material.roundedScale: theme.radius
                                onClicked: backend.rebalanceSelected()
                                contentItem: Label {
                                    text: rebalanceButton.text
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                    color: win.btcOrangeText
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                    elide: Text.ElideRight
                                }
                            }

                            Button {
                                objectName: "resetButton"
                                text: qsTr("Reset")
                                enabled: !backend.busy
                                focusPolicy: Qt.NoFocus
                                Material.roundedScale: theme.radius
                                onClicked: resetDialog.open()
                            }
                        }
                    }

                    // TABBED WORKBENCH (Mirrors GitHub Pages .workbench: Gemini AI-chat + Saxo vs. Nordnet)
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: workbenchCol.implicitHeight
                        visible: backend.hasData
                        radius: win.cardRadius
                        color: win.cardColor
                        border.color: win.borderColor
                        border.width: 1

                        ColumnLayout {
                            id: workbenchCol
                            width: parent.width
                            spacing: 0

                            // Tab bar with orange active underline
                            RowLayout {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 44
                                Layout.leftMargin: 14
                                Layout.rightMargin: 14
                                spacing: 4

                                Repeater {
                                    model: [
                                        qsTr("Gemini AI chat"),
                                        qsTr("Saxo vs. Nordnet (5y fees)")
                                    ]
                                    delegate: Item {
                                        required property int index
                                        required property string modelData
                                        readonly property bool active: win.workbenchTab === index
                                        Layout.preferredWidth: tabLbl.implicitWidth + 24
                                        Layout.fillHeight: true

                                        Label {
                                            id: tabLbl
                                            anchors.centerIn: parent
                                            text: parent.modelData
                                            color: parent.active ? win.inkColor : win.mutedColor
                                            font.pixelSize: 13
                                            font.weight: parent.active ? Font.DemiBold : Font.Normal
                                        }

                                        Rectangle {
                                            anchors.left: parent.left
                                            anchors.right: parent.right
                                            anchors.bottom: parent.bottom
                                            height: 3
                                            color: win.btcOrange
                                            visible: parent.active
                                        }

                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                win.workbenchTab = index;
                                                if (index === 0) win.showNeonPanel = true;
                                            }
                                        }
                                    }
                                }

                                Item { Layout.fillWidth: true }

                                Label {
                                    text: backend.hasGeminiApiKey
                                          ? qsTr("Gemini API active (direct)")
                                          : qsTr("Daily MSTR & Bitcoin guidance")
                                    color: backend.hasGeminiApiKey ? win.buyGreen : win.mutedColor
                                    font.pixelSize: 12
                                }

                                ToolButton {
                                    objectName: "apiKeyButton"
                                    Layout.preferredWidth: 32
                                    Layout.preferredHeight: 32
                                    padding: 0
                                    text: "🔑"
                                    font.pixelSize: 13
                                    focusPolicy: Qt.NoFocus
                                    ToolTip.visible: hovered
                                    ToolTip.text: qsTr("Set Gemini API key")
                                    onClicked: {
                                        apiKeyInput.text = "";
                                        keyDialog.open();
                                    }
                                }

                                Button {
                                    id: dailyAdviceButton
                                    objectName: "dailyAdviceButton"
                                    text: qsTr("Daily advice")
                                    leftPadding: 10
                                    rightPadding: 10
                                    enabled: !backend.chatBusy && backend.hasData
                                    focusPolicy: Qt.NoFocus
                                    Material.roundedScale: theme.radius
                                    onClicked: {
                                        win.workbenchTab = 0;
                                        win.showNeonPanel = true;
                                        backend.requestDailyAdvice(win.isDanish);
                                    }
                                }

                                ToolButton {
                                    objectName: "clearChatButton"
                                    Layout.preferredWidth: 30
                                    Layout.preferredHeight: 30
                                    padding: 0
                                    text: "×"
                                    font.pixelSize: 16
                                    enabled: backend.chatMessages.length > 0 && !backend.chatBusy
                                    focusPolicy: Qt.NoFocus
                                    onClicked: backend.clearChat()
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 1
                                color: win.borderColor
                            }

                            // TAB 0: GEMINI / NEON ADVISOR CHAT (objectName: neonPane)
                            Item {
                                id: neonPane
                                objectName: "neonPane"
                                Layout.fillWidth: true
                                Layout.preferredHeight: visible ? neonCol.implicitHeight + 28 : 0
                                visible: win.workbenchTab === 0 && win.showNeonPanel

                                ColumnLayout {
                                    id: neonCol
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.top: parent.top
                                    anchors.margins: 16
                                    spacing: 12

                                    // 1-Click Starter Prompts Row
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Button {
                                            id: dailyStarterButton
                                            text: qsTr("Give me today's daily briefing")
                                            highlighted: true
                                            enabled: backend.hasData && !backend.chatBusy
                                            focusPolicy: Qt.NoFocus
                                            Material.roundedScale: theme.radius
                                            onClicked: backend.requestDailyAdvice(win.isDanish)
                                            contentItem: Label {
                                                text: dailyStarterButton.text
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                                color: dailyStarterButton.enabled ? win.btcOrangeText : win.mutedColor
                                                horizontalAlignment: Text.AlignHCenter
                                                verticalAlignment: Text.AlignVCenter
                                            }
                                        }

                                        Button {
                                            text: qsTr("Why does the model recommend this today?")
                                            enabled: backend.hasData && !backend.chatBusy
                                            focusPolicy: Qt.NoFocus
                                            Material.roundedScale: theme.radius
                                            onClicked: backend.askNeon(win.isDanish
                                                ? "Hvorfor anbefaler strategierne præcis denne vægt i dag, og hvornår skifter signalet?"
                                                : "Why do the strategies recommend this exact weight today, and what triggers a change?")
                                        }

                                        Button {
                                            text: qsTr("Which strategy fits 10,000 DKK best?")
                                            enabled: backend.hasData && !backend.chatBusy
                                            focusPolicy: Qt.NoFocus
                                            Material.roundedScale: theme.radius
                                            onClicked: backend.askNeon(win.isDanish
                                                ? "Sammenlign Saxo Bank og Nordnet (kurtage + FX) for de 4 strategier på 10.000 kr. Hvilken passer bedst?"
                                                : "Compare Saxo Bank and Nordnet fees (commission + FX) for the 4 strategies on 10,000 DKK. Which fits best?")
                                        }

                                        Item { Layout.fillWidth: true }
                                    }

                                    // Chat Message History
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        visible: backend.chatMessages.length > 0

                                        Repeater {
                                            model: backend.chatMessages
                                            delegate: Rectangle {
                                                id: msgBubble
                                                required property int index
                                                required property var modelData
                                                readonly property bool isUser: String(modelData.role) === "user"

                                                Layout.fillWidth: true
                                                Layout.preferredHeight: msgCol.implicitHeight + 18
                                                radius: win.pillRadius
                                                color: msgBubble.isUser ? win.elevatedColor : win.bgColor
                                                border.color: msgBubble.isUser ? win.borderColor : win.btcOrange
                                                border.width: 1

                                                ColumnLayout {
                                                    id: msgCol
                                                    anchors.left: parent.left
                                                    anchors.right: parent.right
                                                    anchors.top: parent.top
                                                    anchors.margins: 10
                                                    spacing: 4

                                                    RowLayout {
                                                        Layout.fillWidth: true
                                                        Label {
                                                            text: msgBubble.isUser ? qsTr("You") : "Neon / Gemini"
                                                            color: msgBubble.isUser ? win.mutedColor : win.btcOrange
                                                            font.pixelSize: 11
                                                            font.weight: Font.DemiBold
                                                        }
                                                        Item { Layout.fillWidth: true }
                                                        Label {
                                                            text: String(msgBubble.modelData.time || "")
                                                            color: win.mutedColor
                                                            font.pixelSize: 10
                                                        }
                                                    }

                                                    Label {
                                                        Layout.fillWidth: true
                                                        text: String(msgBubble.modelData.text || "")
                                                        textFormat: msgBubble.isUser ? Text.PlainText : Text.MarkdownText
                                                        color: win.inkColor
                                                        font.pixelSize: 13
                                                        lineHeight: 1.4
                                                        wrapMode: Text.Wrap
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    // Thinking / Error indicator
                                    RowLayout {
                                        Layout.fillWidth: true
                                        visible: backend.chatBusy || backend.chatError !== ""
                                        spacing: 8

                                        BusyIndicator {
                                            Layout.preferredWidth: 18
                                            Layout.preferredHeight: 18
                                            running: backend.chatBusy
                                            visible: backend.chatBusy
                                        }

                                        Label {
                                            Layout.fillWidth: true
                                            text: backend.chatBusy
                                                  ? qsTr("Neon is analyzing today's qtmath signals...")
                                                  : backend.chatError
                                            color: backend.chatBusy ? win.btcOrange : win.strategyRed
                                            font.pixelSize: 12
                                            wrapMode: Text.Wrap
                                        }
                                    }

                                    // Composer Input Row
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 10

                                        TextField {
                                            id: chatInput
                                            objectName: "chatInput"
                                            Layout.fillWidth: true
                                            placeholderText: qsTr("Ask Neon...")
                                            enabled: !backend.chatBusy
                                            onAccepted: win.sendChatMessage()
                                            Keys.onEscapePressed: chatInput.focus = false
                                        }

                                        Button {
                                            id: sendButton
                                            objectName: "sendButton"
                                            Layout.preferredWidth: 88
                                            text: qsTr("Send")
                                            highlighted: true
                                            enabled: !backend.chatBusy && chatInput.text.trim() !== ""
                                            focusPolicy: Qt.NoFocus
                                            Material.roundedScale: theme.radius
                                            onClicked: win.sendChatMessage()
                                            contentItem: Label {
                                                text: sendButton.text
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                                color: sendButton.enabled ? win.btcOrangeText : win.mutedColor
                                                horizontalAlignment: Text.AlignHCenter
                                                verticalAlignment: Text.AlignVCenter
                                            }
                                        }
                                    }
                                }
                            }

                            // TAB 1: SAXO BANK VS. NORDNET 5-YEAR FEE COMPARISON TABLE
                            Item {
                                Layout.fillWidth: true
                                Layout.preferredHeight: visible ? brokerTblCol.implicitHeight + 28 : 0
                                visible: win.workbenchTab === 1

                                ColumnLayout {
                                    id: brokerTblCol
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.top: parent.top
                                    anchors.margins: 16
                                    spacing: 8

                                    Label {
                                        Layout.fillWidth: true
                                        text: qsTr("Saxo Bank vs. Nordnet — 5-year impact on %1 (10,000 DKK, Next-Day Open)")
                                            .arg(String(backend.selectedStrategy.name || ""))
                                        color: win.inkColor
                                        font.pixelSize: 14
                                        font.weight: Font.DemiBold
                                    }

                                    // Header Row
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 12
                                        Label { Layout.preferredWidth: 190; text: qsTr("Broker profile"); color: win.mutedColor; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Label { Layout.fillWidth: true; text: qsTr("Tariff (US / Nasdaq)"); color: win.mutedColor; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Label { Layout.preferredWidth: 100; horizontalAlignment: Text.AlignRight; text: qsTr("Final value"); color: win.mutedColor; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Label { Layout.preferredWidth: 80; horizontalAlignment: Text.AlignRight; text: qsTr("Return"); color: win.mutedColor; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Label { Layout.preferredWidth: 88; horizontalAlignment: Text.AlignRight; text: qsTr("Commission"); color: win.mutedColor; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Label { Layout.preferredWidth: 80; horizontalAlignment: Text.AlignRight; text: qsTr("FX fee"); color: win.mutedColor; font.pixelSize: 12; font.weight: Font.DemiBold }
                                        Label { Layout.preferredWidth: 92; horizontalAlignment: Text.AlignRight; text: qsTr("Total cost"); color: win.mutedColor; font.pixelSize: 12; font.weight: Font.DemiBold }
                                    }

                                    Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: win.borderColor }

                                    Repeater {
                                        model: ["saxo_auto", "saxo_usd", "nordnet_auto", "nordnet_usd"]
                                        delegate: Rectangle {
                                            required property string modelData
                                            readonly property var rowData: win.brokerRowStats(modelData)
                                            readonly property bool isCurrent: backend.brokerProfile === modelData
                                            readonly property double retPct: rowData ? Number(rowData.stats.total_return_pct || 0) : 0

                                            Layout.fillWidth: true
                                            Layout.preferredHeight: 38
                                            radius: 4
                                            color: isCurrent ? win.selectedCardColor : "transparent"

                                            RowLayout {
                                                anchors.fill: parent
                                                anchors.leftMargin: 6
                                                anchors.rightMargin: 6
                                                spacing: 12

                                                Label {
                                                    Layout.preferredWidth: 184
                                                    text: rowData ? (win.isDanish ? String(rowData.profile.name_da || modelData) : String(rowData.profile.name_en || modelData)) : modelData
                                                    color: isCurrent ? win.btcOrange : win.inkColor
                                                    font.pixelSize: 12
                                                    font.weight: Font.DemiBold
                                                    elide: Text.ElideRight
                                                }
                                                Label {
                                                    Layout.fillWidth: true
                                                    text: rowData ? (win.isDanish ? String(rowData.profile.note_da || "") : String(rowData.profile.note_en || "")) : ""
                                                    color: win.mutedColor
                                                    font.pixelSize: 11
                                                    elide: Text.ElideRight
                                                }
                                                Label {
                                                    Layout.preferredWidth: 100
                                                    horizontalAlignment: Text.AlignRight
                                                    text: rowData ? win.formatDkk(rowData.stats.final_equity_dkk, 0) : "-"
                                                    color: win.inkColor
                                                    font.pixelSize: 12
                                                }
                                                Label {
                                                    Layout.preferredWidth: 80
                                                    horizontalAlignment: Text.AlignRight
                                                    text: rowData ? ((retPct >= 0 ? "+" : "") + win.formatNumber(retPct, 1) + "%") : "-"
                                                    color: retPct >= 0 ? win.buyGreen : win.strategyRed
                                                    font.pixelSize: 12
                                                    font.weight: Font.DemiBold
                                                }
                                                Label {
                                                    Layout.preferredWidth: 88
                                                    horizontalAlignment: Text.AlignRight
                                                    text: rowData ? win.formatDkk(rowData.stats.total_commission_dkk, 0) : "-"
                                                    color: win.mutedColor
                                                    font.pixelSize: 12
                                                }
                                                Label {
                                                    Layout.preferredWidth: 80
                                                    horizontalAlignment: Text.AlignRight
                                                    text: rowData ? win.formatDkk(rowData.stats.total_fx_fee_dkk, 0) : "-"
                                                    color: win.mutedColor
                                                    font.pixelSize: 12
                                                }
                                                Label {
                                                    Layout.preferredWidth: 92
                                                    horizontalAlignment: Text.AlignRight
                                                    text: rowData ? win.formatDkk(rowData.stats.total_cost_dkk, 0) : "-"
                                                    color: win.strategyRed
                                                    font.pixelSize: 12
                                                    font.weight: Font.DemiBold
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // Gemini API Key dialog (saved locally with 0600 permissions)
    Dialog {
        id: keyDialog
        objectName: "keyDialog"
        anchors.centerIn: Overlay.overlay
        modal: true
        title: qsTr("Gemini API key")
        Material.roundedScale: theme.radius
        background: Rectangle {
            color: win.cardColor
            border.color: win.btcOrange
            border.width: 1
            radius: win.cardRadius
        }
        standardButtons: Dialog.Save | Dialog.Cancel
        onAccepted: backend.saveGeminiApiKey(apiKeyInput.text)

        ColumnLayout {
            implicitWidth: 360
            spacing: 10
            LayoutMirroring.enabled: win.rightToLeft
            LayoutMirroring.childrenInherit: true

            Label {
                Layout.fillWidth: true
                text: qsTr("Saved locally in ~/.config/mstrbot/gemini_key (owner-only). Leave empty and save to clear.")
                color: win.mutedColor
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            TextField {
                id: apiKeyInput
                objectName: "apiKeyInput"
                Layout.fillWidth: true
                echoMode: TextInput.Password
                placeholderText: "AIza..."
                onAccepted: keyDialog.accept()
            }
        }
    }

    // Confirmation dialog before resetting paper account
    Dialog {
        id: resetDialog
        objectName: "resetDialog"
        anchors.centerIn: Overlay.overlay
        modal: true
        title: qsTr("Reset paper account?")
        Material.roundedScale: theme.radius
        background: Rectangle {
            color: win.cardColor
            border.color: win.btcOrange
            border.width: 1
            radius: win.cardRadius
        }
        standardButtons: Dialog.Ok | Dialog.Cancel
        onAccepted: backend.resetPaper(10000.0)

        Item {
            implicitWidth: 340
            implicitHeight: resetBodyLabel.implicitHeight
            LayoutMirroring.enabled: win.rightToLeft
            LayoutMirroring.childrenInherit: true

            Label {
                id: resetBodyLabel
                width: parent.width
                text: qsTr("This clears all recorded paper trades and restores the balance to 10,000 DKK.")
                color: win.mutedColor
                wrapMode: Text.Wrap
            }
        }
    }

    // Keyboard shortcuts popup (?)
    Popup {
        id: help
        objectName: "help"
        anchors.centerIn: Overlay.overlay
        modal: true
        focus: true
        padding: 24
        background: Rectangle {
            color: win.cardColor
            border.color: win.btcOrange
            border.width: 1
            radius: win.cardRadius
        }

        ColumnLayout {
            spacing: 8
            LayoutMirroring.enabled: win.rightToLeft
            LayoutMirroring.childrenInherit: true

            Label {
                text: qsTr("Keyboard shortcuts")
                color: win.inkColor
                font.pixelSize: 15
                font.weight: Font.DemiBold
                Layout.bottomMargin: 4
            }

            Repeater {
                model: [
                    { keys: "1 – 4", action: qsTr("Select strategy") },
                    { keys: "Space", action: qsTr("Run paper rebalance for selected strategy") },
                    { keys: "D", action: qsTr("Ask Neon for today's daily briefing") },
                    { keys: "N", action: qsTr("Show or hide Gemini AI chat") },
                    { keys: "R", action: qsTr("Refresh market data") },
                    { keys: "?", action: qsTr("Show or hide the shortcuts") },
                    { keys: "Q", action: qsTr("Quit") }
                ]
                delegate: RowLayout {
                    required property var modelData
                    spacing: 24

                    Label {
                        Layout.preferredWidth: 72
                        text: modelData.keys
                        color: win.btcOrange
                        font.weight: Font.DemiBold
                    }
                    Label {
                        text: modelData.action
                        color: win.inkColor
                    }
                }
            }
        }
    }
}

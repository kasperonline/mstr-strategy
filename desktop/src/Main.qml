import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ApplicationWindow {
    id: win
    width: 1240
    height: 780
    minimumWidth: 920
    minimumHeight: 620
    visible: true
    title: "MSTR Strategy"
    color: win.bgColor

    // Strategy & Bitcoin palette respecting Omarchy light/dark polarity and Hyprland rounding.
    readonly property bool isLight: theme.light
    readonly property bool isDanish: translator.language.indexOf("da") === 0
    readonly property bool rightToLeft: Qt.application.layoutDirection === Qt.RightToLeft

    property bool showNeonPanel: true

    readonly property color btcOrange: isLight ? "#D97706" : "#F7931A"
    readonly property color btcOrangeText: isLight ? "#FFFFFF" : "#0D0E12"
    readonly property color strategyRed: isLight ? "#C81E1E" : "#FF4B33"
    readonly property color buyGreen: isLight ? "#15803D" : "#22C55E"
    readonly property color bgColor: isLight ? "#FAF7F2" : "#0C0E13"
    readonly property color cardColor: isLight ? "#FFFFFF" : "#141821"
    readonly property color elevatedColor: isLight ? "#F5EFE6" : "#1B202C"
    readonly property color selectedCardColor: isLight ? "#FFF7ED" : "#1D202A"
    readonly property color barTrackColor: isLight ? "#ECE6DC" : "#252A36"
    readonly property color borderColor: isLight ? "#E4DDD2" : "#252B38"
    readonly property color inkColor: isLight ? "#14161A" : "#F4F6FA"
    readonly property color mutedColor: isLight ? "#5B616E" : "#96A0B3"
    readonly property int cardRadius: Math.max(theme.radius, 8)
    readonly property int pillRadius: Math.max(Math.min(6, theme.radius), 4)

    Material.theme: isLight ? Material.Light : Material.Dark
    Material.accent: btcOrange
    Material.background: bgColor
    Material.foreground: inkColor

    // Pause single-key shortcuts whenever a modal is open or the chat field has focus.
    readonly property bool typing: resetDialog.opened || keyDialog.opened || help.opened || chatInput.activeFocus

    Shortcut { sequence: "1"; enabled: !win.typing; onActivated: backend.selectStrategy(0) }
    Shortcut { sequence: "2"; enabled: !win.typing; onActivated: backend.selectStrategy(1) }
    Shortcut { sequence: "3"; enabled: !win.typing; onActivated: backend.selectStrategy(2) }
    Shortcut { sequence: "4"; enabled: !win.typing; onActivated: backend.selectStrategy(3) }
    Shortcut { sequence: "R"; enabled: !win.typing && !backend.busy; onActivated: backend.refresh(true) }
    Shortcut { sequence: "Space"; enabled: !win.typing && !backend.busy && backend.hasData; onActivated: backend.rebalanceSelected() }
    Shortcut { sequence: "N"; enabled: !win.typing; onActivated: win.showNeonPanel = !win.showNeonPanel }
    Shortcut { sequence: "D"; enabled: !win.typing && !backend.chatBusy && backend.hasData; onActivated: { win.showNeonPanel = true; backend.requestDailyAdvice(win.isDanish); } }
    Shortcut { sequence: "?"; enabled: !resetDialog.opened && !chatInput.activeFocus; onActivated: help.opened ? help.close() : help.open() }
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

    function sendChatMessage() {
        const text = chatInput.text.trim();
        if (text === "" || backend.chatBusy)
            return;
        chatInput.text = "";
        backend.askNeon(text);
    }

    Item {
        anchors.fill: parent
        LayoutMirroring.enabled: win.rightToLeft
        LayoutMirroring.childrenInherit: true

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 10

            // Top Strategy + Bitcoin Header & Market Ticker
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 62
                radius: win.cardRadius
                color: win.cardColor
                border.color: win.borderColor
                border.width: 1

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 16
                    anchors.rightMargin: 14
                    spacing: 14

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
                                    font.weight: Font.DemiBold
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
                                font.pixelSize: 11
                            }
                        }
                    }

                    Item { Layout.fillWidth: true }

                    // Live Market Strip in unified Adwaita Sans (tabular numerals)
                    RowLayout {
                        spacing: 18
                        visible: backend.hasData

                        ColumnLayout {
                            spacing: 1
                            Label { text: "MSTR"; color: win.strategyRed; font.pixelSize: 10; font.weight: Font.DemiBold }
                            Label {
                                text: "$" + win.formatNumber(backend.mstrUsd, 2) + " · " + win.formatDkk(backend.mstrDkk, 0)
                                color: win.inkColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                        }

                        ColumnLayout {
                            spacing: 1
                            Label { text: "BITCOIN"; color: win.btcOrange; font.pixelSize: 10; font.weight: Font.DemiBold }
                            Label {
                                text: "$" + win.formatNumber(backend.btcUsd, 0)
                                color: win.inkColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                        }

                        ColumnLayout {
                            spacing: 1
                            Label { text: "VIX"; color: win.mutedColor; font.pixelSize: 10; font.weight: Font.DemiBold }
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
                            Label { text: "USD/DKK"; color: win.mutedColor; font.pixelSize: 10; font.weight: Font.DemiBold }
                            Label {
                                text: win.formatNumber(backend.usddkk, 2)
                                color: win.inkColor
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                        }
                    }

                    // Header actions
                    RowLayout {
                        spacing: 6

                        Button {
                            id: refreshButton
                            objectName: "refreshButton"
                            text: backend.busy ? qsTr("Updating...") : qsTr("Refresh")
                            enabled: !backend.busy
                            focusPolicy: Qt.NoFocus
                            Material.roundedScale: theme.radius
                            onClicked: backend.refresh(true)
                        }

                        Button {
                            id: neonToggleButton
                            objectName: "neonToggleButton"
                            text: win.showNeonPanel ? qsTr("Hide Neon") : qsTr("Neon Advisor")
                            focusPolicy: Qt.NoFocus
                            Material.roundedScale: theme.radius
                            onClicked: win.showNeonPanel = !win.showNeonPanel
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

            // Compact Status / Error Banner
            Rectangle {
                id: statusBanner
                objectName: "statusBanner"
                Layout.fillWidth: true
                Layout.preferredHeight: 32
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

            // Main Two-Pane Body: Left = Strategies + Guide + Paper · Right = Neon Advisor Chat
            RowLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 14

                // LEFT PANE: Strategies, Action Guide, Quant & Paper Account
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.fillHeight: true
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Label {
                            text: qsTr("Daily buy and sell recommendations")
                            color: win.inkColor
                            font.pixelSize: 15
                            font.weight: Font.DemiBold
                        }
                        Item { Layout.fillWidth: true }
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
                            Layout.preferredHeight: 34
                            onActivated: function(idx) {
                                if (idx >= 0 && idx < brokerIds.length)
                                    backend.setBrokerProfile(brokerIds[idx]);
                            }
                        }
                    }

                    // 2x2 Grid of Strategy Cards (strictly equal 50/50 columns, zero right-edge clipping)
                    GridLayout {
                        id: strategyGrid
                        objectName: "strategyGrid"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Layout.fillHeight: true
                        columns: 2
                        uniformCellWidths: true
                        rowSpacing: 10
                        columnSpacing: 10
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

                                objectName: "strategyCard_" + index
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Layout.preferredWidth: 1
                                Layout.fillHeight: true
                                Layout.minimumHeight: 124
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
                                    anchors.margins: 12
                                    spacing: 6

                                    // Card Title + Signal Pill
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: 6

                                        Rectangle {
                                            Layout.preferredWidth: 20
                                            Layout.preferredHeight: 20
                                            radius: 4
                                            color: card.selected ? win.btcOrange : win.barTrackColor

                                            Label {
                                                anchors.centerIn: parent
                                                text: String(card.index + 1)
                                                color: card.selected ? win.btcOrangeText : win.mutedColor
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                            }
                                        }

                                        Label {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            text: String(card.modelData.name || "")
                                            color: win.inkColor
                                            font.pixelSize: 14
                                            font.weight: Font.DemiBold
                                            elide: Text.ElideRight
                                        }

                                        Rectangle {
                                            Layout.preferredHeight: 22
                                            Layout.preferredWidth: signalLabel.implicitWidth + 12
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
                                                font.pixelSize: 10
                                                font.weight: Font.DemiBold
                                            }
                                        }
                                    }

                                    // Target Allocation % + DKK Split
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: 6

                                        Label {
                                            text: qsTr("%1% MSTR").arg(win.formatNumber(card.weightPct, 0))
                                            color: card.weightPct > 0 ? win.btcOrange : win.inkColor
                                            font.pixelSize: 19
                                            font.weight: Font.DemiBold
                                            font.letterSpacing: -0.3
                                        }

                                        Item { Layout.fillWidth: true }

                                        Label {
                                            Layout.maximumWidth: card.width * 0.56
                                            text: qsTr("MSTR: %1 · Cash: %2")
                                                .arg(win.formatDkk(card.modelData.target_mstr_dkk, 0))
                                                .arg(win.formatDkk(card.modelData.target_cash_dkk, 0))
                                            color: win.mutedColor
                                            font.pixelSize: 11
                                            elide: Text.ElideRight
                                        }
                                    }

                                    // Bitcoin Orange Allocation Progress Bar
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

                                    // Short Rationale
                                    Label {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        text: win.isDanish
                                              ? String(card.modelData.reason_da || "")
                                              : String(card.modelData.reason_en || "")
                                        color: win.mutedColor
                                        font.pixelSize: 12
                                        lineHeight: 1.25
                                        wrapMode: Text.Wrap
                                        maximumLineCount: 2
                                        elide: Text.ElideRight
                                    }

                                    Item { Layout.fillHeight: true }

                                    // 5-Year Next-Day Open Summary + Danish Broker Fees
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: 8

                                        Label {
                                            readonly property double retPct: Number(card.modelData.backtest_return_pct || 0)
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            text: qsTr("5y: %1 (%2%)")
                                                .arg(win.formatDkk(card.modelData.backtest_final_dkk, 0))
                                                .arg((retPct >= 0 ? "+" : "") + win.formatNumber(retPct, 1))
                                            color: retPct >= 0 ? win.buyGreen : win.strategyRed
                                            font.pixelSize: 11
                                            font.weight: Font.DemiBold
                                            elide: Text.ElideRight
                                        }

                                        Label {
                                            text: qsTr("Fees %1").arg(win.formatDkk(card.modelData.backtest_total_cost_dkk, 0))
                                            color: win.mutedColor
                                            font.pixelSize: 11
                                        }

                                        Label {
                                            text: qsTr("Max DD -%1%").arg(win.formatNumber(card.modelData.backtest_max_dd_pct, 1))
                                            color: win.strategyRed
                                            font.pixelSize: 11
                                            font.weight: Font.Medium
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // Empty State while first fetch runs
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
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

                    // Concrete 3-Step Daily Instruction Box for Selected Strategy
                    Rectangle {
                        id: guideCard
                        objectName: "guideCard"
                        Layout.fillWidth: true
                        Layout.preferredHeight: guideCol.implicitHeight + 24
                        visible: backend.hasData
                        clip: true
                        radius: win.cardRadius
                        color: win.cardColor
                        border.color: win.borderColor
                        border.width: 1

                        ColumnLayout {
                            id: guideCol
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 10
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Label {
                                    text: qsTr("Today's action guide: %1").arg(String(backend.selectedStrategy.name || ""))
                                    color: win.btcOrange
                                    font.pixelSize: 13
                                    font.weight: Font.DemiBold
                                }
                                Item { Layout.fillWidth: true }
                                Label {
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
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Label {
                                    Layout.preferredWidth: 74
                                    text: qsTr("Action")
                                    color: win.inkColor
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: win.isDanish
                                          ? String(backend.selectedStrategy.guide_action_da || backend.selectedStrategy.reason_da || "")
                                          : String(backend.selectedStrategy.guide_action_en || backend.selectedStrategy.reason_en || "")
                                    color: win.inkColor
                                    font.pixelSize: 12
                                    wrapMode: Text.Wrap
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Label {
                                    Layout.preferredWidth: 74
                                    text: qsTr("Fees & FX")
                                    color: win.mutedColor
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                }
                                Label {
                                    Layout.fillWidth: true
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
                                          : brokerNote
                                    color: win.mutedColor
                                    font.pixelSize: 11
                                    wrapMode: Text.Wrap
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Label {
                                    Layout.preferredWidth: 74
                                    text: qsTr("Why")
                                    color: win.mutedColor
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: win.isDanish
                                          ? String(backend.selectedStrategy.guide_why_da || "")
                                          : String(backend.selectedStrategy.guide_why_en || "")
                                    color: win.mutedColor
                                    font.pixelSize: 12
                                    wrapMode: Text.Wrap
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Label {
                                    Layout.preferredWidth: 74
                                    text: qsTr("Next trigger")
                                    color: win.mutedColor
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: win.isDanish
                                          ? String(backend.selectedStrategy.guide_watch_da || "")
                                          : String(backend.selectedStrategy.guide_watch_en || "")
                                    color: win.mutedColor
                                    font.pixelSize: 12
                                    wrapMode: Text.Wrap
                                }
                            }
                        }
                    }

                    // Compact Paper Account Bar (10,000 DKK)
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
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            spacing: 14

                            ColumnLayout {
                                spacing: 2
                                RowLayout {
                                    spacing: 10
                                    Label {
                                        text: qsTr("Paper account")
                                        color: win.inkColor
                                        font.pixelSize: 13
                                        font.weight: Font.DemiBold
                                    }
                                    Label {
                                        readonly property double pnl: Number(backend.paper.pnl_dkk || 0)
                                        objectName: "paperEquityLabel"
                                        text: win.formatDkk(backend.paper.equity_dkk, 2)
                                        color: pnl >= 0 ? win.buyGreen : win.strategyRed
                                        font.pixelSize: 14
                                        font.weight: Font.DemiBold
                                    }
                                }
                                Label {
                                    text: qsTr("Cash %1 · MSTR %2 (%3%) · Fees %4")
                                        .arg(win.formatDkk(backend.paper.cash_dkk, 0))
                                        .arg(win.formatNumber(backend.paper.shares, 0))
                                        .arg(win.formatNumber(backend.paper.current_weight_pct, 0))
                                        .arg(win.formatDkk(backend.paper.total_cost_dkk, 0))
                                    color: win.mutedColor
                                    font.pixelSize: 11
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
                }

                // RIGHT PANE: Neon Advisor Chat Bot (Daily Briefing + Interactive Q&A)
                Rectangle {
                    id: neonPane
                    objectName: "neonPane"
                    visible: win.showNeonPanel
                    Layout.preferredWidth: 340
                    Layout.minimumWidth: 300
                    Layout.fillHeight: true
                    clip: true
                    radius: win.cardRadius
                    color: win.cardColor
                    border.color: win.borderColor
                    border.width: 1

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 14
                        spacing: 10

                        // Neon Panel Header
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Rectangle {
                                Layout.preferredWidth: 10
                                Layout.preferredHeight: 10
                                radius: 5
                                color: win.btcOrange
                            }

                            ColumnLayout {
                                spacing: 0
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Label {
                                    Layout.fillWidth: true
                                    text: qsTr("Neon Advisor")
                                    color: win.inkColor
                                    font.pixelSize: 14
                                    font.weight: Font.DemiBold
                                    elide: Text.ElideRight
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: backend.hasGeminiApiKey
                                          ? qsTr("Gemini API active (direct)")
                                          : qsTr("Daily MSTR & Bitcoin guidance")
                                    color: backend.hasGeminiApiKey ? win.buyGreen : win.mutedColor
                                    font.pixelSize: 11
                                    elide: Text.ElideRight
                                }
                            }

                            ToolButton {
                                objectName: "apiKeyButton"
                                Layout.preferredWidth: 30
                                Layout.preferredHeight: 30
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
                                onClicked: backend.requestDailyAdvice(win.isDanish)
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

                        // Chat History List
                        Item {
                            Layout.fillWidth: true
                            Layout.fillHeight: true

                            ListView {
                                id: chatList
                                objectName: "chatList"
                                anchors.fill: parent
                                clip: true
                                spacing: 10
                                model: backend.chatMessages
                                onCountChanged: Qt.callLater(function() { chatList.positionViewAtEnd(); })

                                delegate: Item {
                                    id: msgItem
                                    required property int index
                                    required property var modelData
                                    readonly property bool isUser: String(modelData.role) === "user"

                                    width: ListView.view.width
                                    height: msgBubble.implicitHeight

                                    Rectangle {
                                        id: msgBubble
                                        width: parent.width
                                        implicitHeight: msgCol.implicitHeight + 18
                                        radius: win.pillRadius
                                        color: msgItem.isUser ? win.elevatedColor : win.bgColor
                                        border.color: msgItem.isUser ? win.borderColor : win.btcOrange
                                        border.width: 1

                                        ColumnLayout {
                                            id: msgCol
                                            anchors.left: parent.left
                                            anchors.right: parent.right
                                            anchors.top: parent.top
                                            anchors.margins: 9
                                            spacing: 4

                                            RowLayout {
                                                Layout.fillWidth: true
                                                Label {
                                                    text: msgItem.isUser ? qsTr("You") : "Neon"
                                                    color: msgItem.isUser ? win.mutedColor : win.btcOrange
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                }
                                                Item { Layout.fillWidth: true }
                                                Label {
                                                    text: String(msgItem.modelData.time || "")
                                                    color: win.mutedColor
                                                    font.pixelSize: 10
                                                }
                                            }

                                            Label {
                                                Layout.fillWidth: true
                                                text: String(msgItem.modelData.text || "")
                                                textFormat: msgItem.isUser ? Text.PlainText : Text.MarkdownText
                                                color: win.inkColor
                                                font.pixelSize: 13
                                                lineHeight: 1.35
                                                wrapMode: Text.Wrap
                                            }
                                        }
                                    }
                                }
                            }

                            // Helpful Empty State with 1-Click Starter Prompts
                            ColumnLayout {
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 10
                                visible: backend.chatMessages.length === 0 && !backend.chatBusy

                                Label {
                                    Layout.fillWidth: true
                                    horizontalAlignment: Text.AlignHCenter
                                    text: qsTr("Ask Neon about today's MSTR signals, Bitcoin spread, risk, or your 10,000 DKK paper plan.")
                                    color: win.mutedColor
                                    font.pixelSize: 13
                                    lineHeight: 1.35
                                    wrapMode: Text.Wrap
                                }

                                Button {
                                    id: dailyStarterButton
                                    Layout.fillWidth: true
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
                                        elide: Text.ElideRight
                                    }
                                }

                                Button {
                                    id: whyStarterButton
                                    Layout.fillWidth: true
                                    text: qsTr("Why does the model recommend this today?")
                                    enabled: backend.hasData && !backend.chatBusy
                                    focusPolicy: Qt.NoFocus
                                    Material.roundedScale: theme.radius
                                    onClicked: backend.askNeon(win.isDanish
                                        ? "Hvorfor anbefaler strategierne præcis denne vægt i dag, og hvornår skifter signalet?"
                                        : "Why do the strategies recommend this exact weight today, and what triggers a change?")
                                    contentItem: Label {
                                        text: whyStarterButton.text
                                        font.pixelSize: 12
                                        color: win.inkColor
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                }

                                Button {
                                    id: bestStarterButton
                                    Layout.fillWidth: true
                                    text: qsTr("Which strategy fits 10,000 DKK best?")
                                    enabled: backend.hasData && !backend.chatBusy
                                    focusPolicy: Qt.NoFocus
                                    Material.roundedScale: theme.radius
                                    onClicked: backend.askNeon(win.isDanish
                                        ? "Sammenlign Saxo Bank og Nordnet (kurtage + FX) for de 4 strategier på 10.000 kr. Hvilken passer bedst?"
                                        : "Compare Saxo Bank and Nordnet fees (commission + FX) for the 4 strategies on 10,000 DKK. Which fits best?")
                                    contentItem: Label {
                                        text: bestStarterButton.text
                                        font.pixelSize: 12
                                        color: win.inkColor
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                }
                            }
                        }

                        // Neon Thinking / Error Indicator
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

                        // Chat Input Composer
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            TextField {
                                id: chatInput
                                objectName: "chatInput"
                                Layout.fillWidth: true
                                Layout.minimumWidth: 120
                                Layout.preferredWidth: 200
                                placeholderText: qsTr("Ask Neon...")
                                enabled: !backend.chatBusy
                                onAccepted: win.sendChatMessage()
                                Keys.onEscapePressed: chatInput.focus = false
                            }

                            Button {
                                id: sendButton
                                objectName: "sendButton"
                                Layout.preferredWidth: 74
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
                    { keys: "N", action: qsTr("Show or hide Neon Advisor panel") },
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

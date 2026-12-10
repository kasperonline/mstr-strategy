#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLocalServer>
#include <QLocalSocket>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickItem>
#include <QQuickStyle>
#include <QQuickWindow>
#include <QRegularExpression>
#include <QTemporaryDir>
#include <QtTest>

#include "backend.h"
#include "theme.h"
#include "translator.h"

namespace {

bool write(const QString &path, const QByteArray &contents) {
    QFile file(path);
    return file.open(QIODevice::WriteOnly) && file.write(contents) == contents.size();
}

int lines(const QString &path) {
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll().count('\n') : 0;
}

// The window's item with this objectName. What a Repeater, ListView or Loader
// makes isn't a QObject child of the window, so findChild never finds it; walk
// the items instead. Popups aren't items: find those with findChild.
QQuickItem *item(QQuickItem *from, const QString &name) {
    for (auto *child : from->childItems()) {
        if (child->objectName() == name)
            return child;
        if (auto *found = item(child, name))
            return found;
    }
    return nullptr;
}

// A hyprctl that answers with response.json beside it and counts its calls.
QString fakeHyprctl(const QString &directory) {
    const QString command = directory + "/hyprctl";
    write(command, "#!/bin/bash\necho >> '" + directory.toUtf8() + "/calls'\ncat '" + directory.toUtf8()
                       + "/response.json'\n");
    QFile::setPermissions(command, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner);
    return command;
}

QJsonObject readCatalog(const QString &path) {
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? QJsonDocument::fromJson(file.readAll()).object() : QJsonObject();
}

// The placeholders in a text, sorted: %1 to %99, and the count (%n, %Ln).
QStringList placeholders(const QString &text) {
    static const QRegularExpression placeholder("%L?(?:[1-9][0-9]?|n)");
    QStringList found;
    for (auto it = placeholder.globalMatch(text); it.hasNext();)
        found << it.next().captured();
    found.sort();
    return found;
}

// Every text the sources hand to qsTr() or tr(), and whether a call passes it
// a count. It walks the code a token at a time, so a string never hides a
// comment or the other way round, C++'s adjacent literals join, and QML's
// single quotes count. A text that isn't a literal can't be in a catalog.
QMap<QString, bool> translatables(const QString &folder, QStringList *problems) {
    QMap<QString, bool> found;
    for (const QFileInfo &info : QDir(folder).entryInfoList({"*.qml", "*.js", "*.cpp", "*.h"}, QDir::Files)) {
        QFile file(info.filePath());
        if (!file.open(QIODevice::ReadOnly))
            continue;
        const QString code = QString::fromUtf8(file.readAll());
        qsizetype i = 0;
        auto literal = [&](QString *text) {
            const QChar quote = code[i++];
            for (; i < code.size() && code[i] != quote; ++i) {
                if (code[i] == '\\' && i + 1 < code.size()) {
                    const QChar escaped = code[++i];
                    const int digits = escaped == 'u' ? 4 : escaped == 'x' ? 2 : 0;
                    bool hex = false;
                    const ushort unit = code.mid(i + 1, digits).toUShort(&hex, 16);
                    if (digits && hex) {
                        *text += QChar(unit);
                        i += digits;
                    } else {
                        *text += escaped == 'n' ? QChar('\n') : escaped == 't' ? QChar('\t') : escaped;
                    }
                } else {
                    *text += code[i];
                }
            }
            ++i;
        };
        auto skipSpace = [&] {
            while (i < code.size() && code[i].isSpace())
                ++i;
        };
        while (i < code.size()) {
            const QChar c = code[i];
            if (code.mid(i, 2) == "//") {
                i = code.indexOf('\n', i);
                if (i < 0)
                    break;
            } else if (code.mid(i, 2) == "/*") {
                i = code.indexOf("*/", i + 2);
                if (i < 0)
                    break;
                i += 2;
            } else if (c == '"' || c == '\'') {
                QString skipped;
                literal(&skipped);
            } else if (c.isLetter() || c == '_') {
                const qsizetype start = i;
                while (i < code.size() && (code[i].isLetterOrNumber() || code[i] == '_'))
                    ++i;
                const QString word = code.mid(start, i - start);
                skipSpace();
                if ((word != "qsTr" && word != "tr") || i >= code.size() || code[i] != '(')
                    continue;
                ++i;
                skipSpace();
                if (i >= code.size() || (code[i] != '"' && code[i] != '\'')) {
                    *problems << info.fileName() + ": not a literal: " + code.mid(start, 40);
                    continue;
                }
                QString text;
                do {
                    literal(&text);
                    skipSpace();
                } while (i < code.size() && code[i] == '"');
                // The arguments after the text, to the call's closing parenthesis.
                int depth = 0, commas = 0;
                while (i < code.size()) {
                    const QChar d = code[i];
                    if (d == '"' || d == '\'') {
                        QString skipped;
                        literal(&skipped);
                        continue;
                    }
                    if (d == '(' || d == '[' || d == '{')
                        ++depth;
                    else if ((d == ')' || d == ']' || d == '}') && depth-- == 0)
                        break;
                    else if (d == ',' && depth == 0)
                        ++commas;
                    ++i;
                }
                found[text] = found.value(text) || commas >= 2;
            } else {
                ++i;
            }
        }
    }
    return found;
}

QByteArray sampleDailyPayload() {
    auto card = [](const QString &id, const QString &name, const QString &sig,
                   const QString &actDa, const QString &actEn, double w, double mstrDkk, double cashDkk,
                   const QString &rDa, const QString &rEn, double fin, double ret, double sr, double dd) {
        return QJsonObject{
            {"id", id}, {"name", name}, {"signal", sig},
            {"action_da", actDa}, {"action_en", actEn},
            {"target_weight_pct", w}, {"prev_weight_pct", w},
            {"target_mstr_dkk", mstrDkk}, {"target_cash_dkk", cashDkk},
            {"reason_da", rDa}, {"reason_en", rEn},
            {"guide_action_da", "Bliv i kontanter."}, {"guide_action_en", "Stay in cash."},
            {"guide_why_da", "Høj volatilitet."}, {"guide_why_en", "High volatility."},
            {"guide_watch_da", "Vent på z < -0,85."}, {"guide_watch_en", "Wait for z < -0.85."},
            {"backtest_final_dkk", fin}, {"backtest_return_pct", ret},
            {"backtest_sharpe", sr}, {"backtest_max_dd_pct", dd},
            {"backtest_dsr_pct", 55.0}, {"backtest_var_95_dkk", 331.0},
            {"backtest_total_cost_dkk", 840.0}, {"backtest_trades", 95},
            {"est_commission_dkk", 7.0}, {"est_fx_fee_dkk", 16.0},
        };
    };
    const QJsonObject root{
        {"market", QJsonObject{
            {"date", "2026-12-10"}, {"mstr_usd", 66.66}, {"mstr_dkk", 461.33},
            {"btc_usd", 47961.4}, {"usddkk", 6.9206}, {"eval_start_date", "2024-08-01"}, {"eval_days", 593},
            {"degraded", false}, {"data_warnings", QJsonArray{}},
        }},
        {"broker", QJsonObject{
            {"id", "saxo_auto"}, {"name_da", "Saxo Bank (DKK / ASK)"}, {"name_en", "Saxo Bank (DKK / ASK)"},
            {"min_commission_dkk", 0.0}, {"min_commission_usd", 1.0},
            {"note_da", "0,08% kurtage (min. 1 USD) + 0,25% FX"},
            {"note_en", "0.08% commission (min. $1) + 0.25% auto FX"},
        }},
        {"briefing", QJsonObject{
            {"source", "qtmath"}, {"date", "2026-12-10"},
            {"text", "**Dagens fokus:** Bliv 100% i kontanter."},
        }},
        {"quant", QJsonObject{
            {"regime_da", "Roligt / Lav-vol"}, {"regime_en", "Calm / Low-vol"},
            {"bull_prob_pct", 86.5}, {"garch_ann_vol_pct", 106.4}, {"garch_daily_vol_pct", 6.7},
            {"spread_zscore", 1.74}, {"spread_corr", 0.81}, {"spread_adf", -2.1},
            {"half_life_days", 3.1}, {"kelly_pct", 0.0},
            {"vix_close", 22.6}, {"macro_da", "Normal"}, {"macro_en", "Normal"},
            {"qqq_bull", true}, {"btc_gap_pct", 0.0},
            {"iv_available", true}, {"atm_iv_pct", 101.7}, {"iv_vrp_pct", -4.7}, {"iv_expiry", "2027-01-08"},
        }},
        {"paper", QJsonObject{
            {"initial_capital_dkk", 10000.0}, {"equity_dkk", 10000.0}, {"cash_dkk", 10000.0},
            {"shares", 0.0}, {"position_value_dkk", 0.0}, {"pnl_dkk", 0.0}, {"pnl_pct", 0.0},
            {"current_weight_pct", 0.0}, {"active_strategy", "ensemble"},
            {"broker_profile", "saxo_auto"}, {"total_commission_dkk", 0.0}, {"total_fx_fee_dkk", 0.0}, {"total_cost_dkk", 0.0},
            {"daily_var_95_dkk", 0.0}, {"daily_es_95_dkk", 0.0}, {"drawdown_pct", 0.0},
            {"kill_switch_active", false}, {"trade_count", 0},
        }},
        {"strategies", QJsonArray{
            card("ensemble", "Quant-Ensemble", "CASH", "KONTANTER (AFVENT)", "STAY IN CASH", 0.0, 0.0, 10000.0, "Afvent i kontanter.", "Stay in cash.", 12241.72, 22.4, 0.34, 37.9),
            card("regime_garch_kelly", "Regime + GARCH Kelly", "BUY", "KØB MSTR", "BUY MSTR", 65.0, 6500.0, 3500.0, "Bull-regime.", "Bull regime.", 13930.0, 39.3, 0.56, 25.3),
            card("mstr_btc_spread", "MSTR/BTC Spread", "HOLD", "HOLD DELVIS", "HOLD PARTIAL", 35.0, 3500.0, 6500.0, "Neutral spread.", "Neutral spread.", 10465.37, 4.7, 0.13, 52.4),
            card("buy_and_hold", "MSTR Buy & Hold", "BUY", "KØB / HØJ MSTR", "BUY / HIGH MSTR", 100.0, 10000.0, 0.0, "Benchmark.", "Benchmark.", 4413.52, -55.7, -0.01, 86.7),
        }},
    };
    return QJsonDocument(root).toJson(QJsonDocument::Compact);
}

} // namespace

class MstrStrategyTests : public QObject {
    Q_OBJECT

private slots:
    void initTestCase() { QQuickStyle::setStyle("Material"); }

    void backendLoadsJsonAndSelectsStrategies() {
        QTemporaryDir dir;
        const QString cachePath = dir.filePath("daily_cache.json");
        Backend backend(nullptr, QStringLiteral("/nonexistent/mstr-bot"), cachePath, false);

        QVERIFY(backend.loadFromJsonBytes(sampleDailyPayload(), true));
        QVERIFY(backend.hasData());
        QCOMPARE(backend.strategies().size(), 4);
        QCOMPARE(backend.marketDate(), QString("2026-12-10"));
        QCOMPARE(backend.selectedIndex(), 0);
        backend.selectStrategy(1);
        QCOMPARE(backend.selectedIndex(), 1);
        QCOMPARE(backend.selectedStrategy().value("id").toString(), QString("regime_garch_kelly"));

        // Verify atomic cache was written and reloads cleanly on a fresh Backend instance.
        QVERIFY(QFileInfo::exists(cachePath));
        Backend reloaded(nullptr, QStringLiteral("/nonexistent/mstr-bot"), cachePath, false);
        QFile f(cachePath);
        QVERIFY(f.open(QIODevice::ReadOnly));
        QVERIFY(reloaded.loadFromJsonBytes(f.readAll(), false));
        QCOMPARE(reloaded.strategies().size(), 4);
    }

    void backendRunsAsyncBotProcess() {
        QTemporaryDir dir;
        const QString fakeBot = dir.filePath("fake-mstr-bot");
        QVERIFY(write(fakeBot,
                      "#!/bin/bash\n"
                      "cat <<'EOF'\n"
                      "{\"market\":{\"date\":\"2026-12-10\",\"mstr_usd\":70.0,\"mstr_dkk\":480.0,\"btc_usd\":50000.0,\"usddkk\":6.85,\"eval_start_date\":\"2024-08-01\",\"eval_days\":500},"
                      "\"quant\":{\"regime_da\":\"Roligt\",\"regime_en\":\"Calm\",\"bull_prob_pct\":80.0,\"garch_ann_vol_pct\":90.0,\"garch_daily_vol_pct\":5.6,\"spread_zscore\":-1.1,\"spread_corr\":0.82,\"spread_adf\":-3.0,\"half_life_days\":5.0,\"kelly_pct\":45.0},"
                      "\"paper\":{\"initial_capital_dkk\":10000.0,\"equity_dkk\":10000.0,\"cash_dkk\":10000.0,\"shares\":0.0,\"position_value_dkk\":0.0,\"pnl_dkk\":0.0,\"pnl_pct\":0.0,\"current_weight_pct\":0.0,\"active_strategy\":\"ensemble\",\"daily_var_95_dkk\":0.0,\"daily_es_95_dkk\":0.0,\"drawdown_pct\":0.0,\"kill_switch_active\":false,\"trade_count\":0},"
                      "\"strategies\":[{\"id\":\"ensemble\",\"name\":\"Quant-Ensemble\",\"signal\":\"BUY\",\"action_da\":\"KØB MSTR\",\"action_en\":\"BUY MSTR\",\"target_weight_pct\":70.0,\"prev_weight_pct\":50.0,\"target_mstr_dkk\":7000.0,\"target_cash_dkk\":3000.0,\"reason_da\":\"Køb.\",\"reason_en\":\"Buy.\",\"backtest_final_dkk\":12500.0,\"backtest_return_pct\":25.0,\"backtest_sharpe\":0.6,\"backtest_max_dd_pct\":22.0,\"backtest_dsr_pct\":65.0,\"backtest_var_95_dkk\":310.0}]}\n"
                      "EOF\n"));
        QFile::setPermissions(fakeBot, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner);

        Backend backend(nullptr, fakeBot, dir.filePath("cache.json"), false);
        backend.refresh(true);
        QTRY_VERIFY(!backend.busy());
        QVERIFY(!backend.hasError());
        QCOMPARE(backend.statusCode(), QString("updated"));
        QCOMPARE(backend.mstrUsd(), 70.0);
        QCOMPARE(backend.strategies().size(), 1);
    }

    void neonChatRunsAsyncAndPersists() {
        QTemporaryDir dir;
        const QString fakeNeon = dir.filePath("fake-agy");
        QVERIFY(write(fakeNeon, "#!/bin/bash\necho 'Hold 10.000 kr. i kontanter i dag.'\n"));
        QFile::setPermissions(fakeNeon, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner);

        const QString chatPath = dir.filePath("neon_chat.json");
        Backend backend(nullptr, QStringLiteral("/nonexistent/mstr-bot"), dir.filePath("cache.json"),
                        false, fakeNeon, chatPath);
        QVERIFY(backend.loadFromJsonBytes(sampleDailyPayload(), false));

        backend.askNeon(QStringLiteral("Hvad skal jeg gøre i dag?"));
        QTRY_VERIFY(!backend.chatBusy());
        QVERIFY(backend.chatError().isEmpty());
        QCOMPARE(backend.chatMessages().size(), 2);
        QCOMPARE(backend.chatMessages().at(0).toMap().value("role").toString(), QString("user"));
        QCOMPARE(backend.chatMessages().at(1).toMap().value("role").toString(), QString("assistant"));
        QVERIFY(backend.chatMessages().at(1).toMap().value("text").toString().contains("10.000 kr."));
        QVERIFY(QFileInfo::exists(chatPath));

        backend.clearChat();
        QCOMPARE(backend.chatMessages().size(), 0);
    }

    void themeFallsBack() {
        QTemporaryDir dir;
        Theme theme(dir.path());
        QCOMPARE(theme.accent(), QColor("#FFD60A"));
        QCOMPARE(theme.accentForeground(), QColor("black"));
        QVERIFY(!theme.light());
        QCOMPARE(theme.radius(), 0);
    }

    void themeReadsThePalette() {
        QTemporaryDir dir;
        QVERIFY(QDir(dir.path()).mkpath("theme"));
        QVERIFY(write(dir.path() + "/theme/colors.toml", "mode = \"light\"\n"
                                                         "theme_type = \"dark\"\n"
                                                         "accent = \"#112233\"\n"
                                                         "bg = #fafafa # paper\n"
                                                         "foreground = '#202020'\n"
                                                         "color1 = \"#aa0000\"\n"));

        Theme theme(dir.path());
        QCOMPARE(theme.accent(), QColor("#112233"));
        QCOMPARE(theme.accentForeground(), QColor("white"));
        QCOMPARE(theme.background(), QColor("#fafafa"));
        QCOMPARE(theme.foreground(), QColor("#202020"));
        QCOMPARE(theme.colors().value("red").value<QColor>(), QColor("#aa0000"));
        QVERIFY(theme.light());
    }

    void themeAsksHyprlandAgainOnlyWhenItReloads() {
        // The fake Hyprland lives outside the theme directory, whose changes
        // the Theme also follows.
        QTemporaryDir dir, hypr;
        const QString command = fakeHyprctl(hypr.path());
        QVERIFY(write(hypr.filePath("response.json"), "{\"int\":4}"));
        QLocalServer events;
        QVERIFY(events.listen(hypr.filePath("events.sock")));

        // Once on start, and once more when the event socket connects.
        Theme theme(dir.path(), nullptr, command, events.fullServerName());
        QTRY_VERIFY(events.hasPendingConnections());
        QLocalSocket *hyprland = events.nextPendingConnection();
        QTRY_COMPARE(lines(hypr.filePath("calls")), 2);
        QTRY_COMPARE(theme.radius(), 4);

        QVERIFY(write(hypr.filePath("response.json"), "{\"int\":10}"));
        QTest::qWait(300);
        QCOMPARE(lines(hypr.filePath("calls")), 2);
        // Events arrive in pieces; only a whole configreloaded line counts.
        hyprland->write("activewindow>>kitty,~\nconfigrel");
        hyprland->flush();
        QTest::qWait(100);
        QCOMPARE(lines(hypr.filePath("calls")), 2);
        hyprland->write("oaded>>\n");
        QTRY_COMPARE(theme.radius(), 10);
        QCOMPARE(lines(hypr.filePath("calls")), 3);
    }

    void themeReachesHyprlandOnceItListens() {
        QTemporaryDir dir, hypr;
        const QString command = fakeHyprctl(hypr.path());
        QVERIFY(write(hypr.filePath("response.json"), "{\"int\":4}"));
        Theme theme(dir.path(), nullptr, command, hypr.filePath("events.sock"));
        QTRY_COMPARE(theme.radius(), 4);

        QVERIFY(write(hypr.filePath("response.json"), "{\"int\":8}"));
        QLocalServer events;
        QVERIFY(events.listen(hypr.filePath("events.sock")));
        QTRY_VERIFY_WITH_TIMEOUT(events.hasPendingConnections(), 5000);
        QTRY_COMPARE(theme.radius(), 8);
    }

    void translatorFallsBackToEnglish() {
        QTemporaryDir dir;
        Translator translator(dir.path() + "/language", dir.path());
        QCOMPARE(translator.language(), QString("en"));
        QVERIFY(translator.translate("Main", "Save").isNull());
    }

    void translatorFollowsTheLanguageFile() {
        QTemporaryDir dir;
        QVERIFY(write(dir.path() + "/language", "pt-BR\n"));
        QVERIFY(write(dir.path() + "/pt.json", R"({"Save": "Guardar", "Open": "Abrir"})"));
        QVERIFY(write(dir.path() + "/pt-BR.json", R"({"Save": "Salvar"})"));

        Translator translator(dir.path() + "/language", dir.path());
        QCOMPARE(translator.language(), QString("pt-BR"));
        QCOMPARE(translator.translate("Main", "Save"), QString("Salvar"));
        QCOMPARE(translator.translate("Main", "Open"), QString("Abrir"));
        QVERIFY(translator.translate("Main", "Quit").isNull());
    }

    void translatorSeesAFirstPick() {
        // Before the first pick there is no ~/.config/omarchy to watch.
        QTemporaryDir dir;
        QVERIFY(write(dir.path() + "/da.json", R"({"Save": "Gem"})"));
        Translator translator(dir.path() + "/omarchy/language", dir.path());
        QVERIFY(QDir(dir.path()).mkpath("omarchy"));
        QVERIFY(write(dir.path() + "/omarchy/language", "da\n"));
        QTRY_COMPARE(translator.translate("Main", "Save"), QString("Gem"));
    }

    void translatorPicksPluralForms() {
        QTemporaryDir dir;
        QVERIFY(write(dir.path() + "/language", "ru\n"));
        QVERIFY(write(dir.path() + "/en.json", R"({"%n clips": {"one": "%n clip", "other": "%n clips"},
                                                   "%n files": {"one": "%n file", "other": "%n files"}})"));
        QVERIFY(write(dir.path() + "/ru.json", R"({"%n clips": {"one": "%n клип", "few": "%n клипа", "many": "%n клипов", "other": "%n клипа"}})"));

        Translator translator(dir.path() + "/language", dir.path());
        QCOMPARE(translator.translate("Main", "%n clips", nullptr, 21), QString("%n клип"));
        QCOMPARE(translator.translate("Main", "%n clips", nullptr, 22), QString("%n клипа"));
        QCOMPARE(translator.translate("Main", "%n clips", nullptr, 25), QString("%n клипов"));
        // An untranslated counted string falls back to English, with English rules.
        QCOMPARE(translator.translate("Main", "%n files", nullptr, 21), QString("%n files"));
    }

    void englishCatalogListsEveryString() {
        // en.json is what translators work from: every text the sources
        // translate is in it, as itself or, when counted, as its English
        // plural forms, and nothing else is.
        const QString sources = QFileInfo(QFINDTESTDATA("../src/Main.qml")).absolutePath();
        QStringList problems;
        const QMap<QString, bool> used = translatables(sources, &problems);
        const QJsonObject english = readCatalog(sources + "/i18n/en.json");
        for (auto it = used.begin(); it != used.end(); ++it) {
            const QJsonValue value = english.value(it.key());
            if (value.isUndefined())
                problems << "missing from en.json: " + it.key();
            else if (it.value() && (value.toObject().keys() != QStringList{"one", "other"}
                                    || value.toObject().value("other").toString() != it.key()))
                problems << "counted, so needs its one and other forms: " + it.key();
            else if (!it.value() && value.toString() != it.key())
                problems << "should be itself: " + it.key();
        }
        for (const QString &key : english.keys())
            if (!used.contains(key))
                problems << "in en.json but no source translates it: " + key;
        QVERIFY2(problems.isEmpty(), qPrintable(problems.join('\n')));
    }

    void catalogsMatchTheEnglishOne() {
        // A catalog may lack a string (it shows in English meanwhile), but what
        // it has translates something in en.json, with the same placeholders,
        // and a counted string has every form its language uses.
        const QString folder = QFileInfo(QFINDTESTDATA("../src/i18n/en.json")).absolutePath();
        const QJsonObject english = readCatalog(folder + "/en.json");
        QStringList problems;
        for (const QFileInfo &file : QDir(folder).entryInfoList({"*.json"}, QDir::Files)) {
            const QString code = file.completeBaseName();
            const QJsonObject catalog = readCatalog(file.filePath());
            if (catalog.isEmpty())
                problems << code + ": not a JSON object, or empty";
            // Some languages reach a form only at a million ("many" in French).
            QSet<QString> categories{"other", Translator::pluralCategory(code, 1000000)};
            for (long long n = 0; n <= 1000; ++n)
                categories << Translator::pluralCategory(code, n);
            for (auto it = catalog.begin(); it != catalog.end(); ++it) {
                const QString where = code + ": " + it.key() + ": ";
                const QJsonValue source = english.value(it.key());
                if (source.isUndefined()) {
                    problems << where + "not in en.json";
                } else if (source.isString()) {
                    if (!it.value().isString() || it.value().toString().isEmpty())
                        problems << where + "needs a translation";
                    else if (placeholders(it.value().toString()) != placeholders(it.key()))
                        problems << where + "has other placeholders than the English";
                } else {
                    const QJsonObject forms = it.value().toObject();
                    const QStringList wanted = placeholders(source.toObject().value("other").toString());
                    for (const QString &category : categories)
                        if (forms.value(category).toString().isEmpty())
                            problems << where + "needs its " + category + " form";
                    // A form other than "other" may say its number in words.
                    for (auto form = forms.begin(); form != forms.end(); ++form) {
                        const QStringList has = placeholders(form.value().toString());
                        QStringList needed = wanted;
                        if (form.key() != "other")
                            needed.removeIf([&](const QString &p) { return p.endsWith('n') && !has.contains(p); });
                        if (has != needed)
                            problems << where + form.key() + " has other placeholders than the English";
                    }
                }
            }
        }
        QVERIFY2(problems.isEmpty(), qPrintable(problems.join('\n')));
    }

    void windowLoadsAndAnswersTheKeyboard() {
        // A temp language and theme, so the test never depends on the desktop's.
        QTemporaryDir dir;
        Translator translator(dir.path() + "/language");
        QCoreApplication::installTranslator(&translator);
        Theme theme(dir.path());
        Backend backend(nullptr, QStringLiteral("/nonexistent/mstr-bot"), dir.filePath("cache.json"), false);
        QVERIFY(backend.loadFromJsonBytes(sampleDailyPayload(), false));

        QQmlApplicationEngine engine;
        QStringList warnings;
        connect(&engine, &QQmlEngine::warnings, this, [&](const QList<QQmlError> &errors) {
            for (const auto &error : errors)
                warnings << error.toString();
        });
        engine.rootContext()->setContextProperty("translator", &translator);
        engine.rootContext()->setContextProperty("theme", &theme);
        engine.rootContext()->setContextProperty("backend", &backend);
        engine.load(QUrl("qrc:/Main.qml"));
        QVERIFY(!engine.rootObjects().isEmpty());
        auto *window = qobject_cast<QQuickWindow *>(engine.rootObjects().first());
        QVERIFY(window);
        QVERIFY(QTest::qWaitForWindowExposed(window));
        window->requestActivate();
        QVERIFY(QTest::qWaitForWindowActive(window));

        // Keys 1-4 switch between the four strategy cards.
        QCOMPARE(backend.selectedIndex(), 0);
        QTest::keyClick(window, Qt::Key_2);
        QCOMPARE(backend.selectedIndex(), 1);
        QTest::keyClick(window, Qt::Key_4);
        QCOMPARE(backend.selectedIndex(), 3);

        auto *rebalanceBtn = item(window->contentItem(), "rebalanceButton");
        QVERIFY(rebalanceBtn);
        QVERIFY(rebalanceBtn->property("text").toString().contains("MSTR Buy & Hold"));

        // Focusing the Neon chat input must pause single-key shortcuts (e.g. pressing 1).
        auto *chatInput = item(window->contentItem(), "chatInput");
        QVERIFY(chatInput);
        chatInput->forceActiveFocus();
        QTRY_VERIFY(chatInput->hasActiveFocus());
        QTest::keyClick(window, Qt::Key_1);
        QCOMPARE(backend.selectedIndex(), 3);
        QTest::keyClick(window, Qt::Key_Escape);
        QTRY_VERIFY(!chatInput->hasActiveFocus());

        // Pressing N toggles the Neon Advisor panel.
        auto *neonPane = item(window->contentItem(), "neonPane");
        QVERIFY(neonPane);
        QVERIFY(neonPane->isVisible());
        QTest::keyClick(window, Qt::Key_N);
        QVERIFY(!neonPane->isVisible());
        QTest::keyClick(window, Qt::Key_N);
        QVERIFY(neonPane->isVisible());

        auto *help = window->findChild<QObject *>("help");
        QTest::keyClick(window, '?');
        QTRY_VERIFY(help->property("opened").toBool());
        QTest::keyClick(window, Qt::Key_Escape);
        QTRY_VERIFY(!help->property("visible").toBool());

        QVERIFY2(warnings.isEmpty(), qPrintable(warnings.join('\n')));
        QCoreApplication::removeTranslator(&translator);
    }
};

QTEST_MAIN(MstrStrategyTests)
#include "mstrbot_tests.moc"

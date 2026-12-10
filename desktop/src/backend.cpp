#include "backend.h"

#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QSaveFile>
#include <QStandardPaths>
#include <QTime>

namespace {

constexpr qint64 kCacheStaleSeconds = 900; // 15 minutes
constexpr int kMaxPersistedChatMessages = 30;

QString defaultBotExecutable() {
    const QString env = qEnvironmentVariable("MSTRBOT_CLI");
    if (!env.isEmpty())
        return env;
    const QString homeVenv = QDir::homePath() + "/Work/mstr-quant-bot/.venv/bin/mstr-bot";
    if (QFileInfo::exists(homeVenv))
        return homeVenv;
    return QStringLiteral("mstr-bot");
}

QString defaultNeonExecutable() {
    const QString env = qEnvironmentVariable("MSTRBOT_NEON_CLI");
    if (!env.isEmpty())
        return env;
    if (QFileInfo::exists(QStringLiteral("/usr/bin/agy")))
        return QStringLiteral("/usr/bin/agy");
    return QStringLiteral("agy");
}

QString appDataDir() {
    const QString base = QStandardPaths::writableLocation(QStandardPaths::AppLocalDataLocation);
    return base.isEmpty() ? QDir::homePath() + "/.local/share/mstrbot" : base;
}

QString defaultCachePath() {
    return appDataDir() + "/daily_cache.json";
}

QString defaultChatCachePath() {
    return appDataDir() + "/neon_chat.json";
}

} // namespace

Backend::Backend(QObject *parent,
                 const QString &botExecutable,
                 const QString &cachePath,
                 bool autoLoad,
                 const QString &neonExecutable,
                 const QString &chatCachePath)
    : QObject(parent),
      m_botExecutable(botExecutable.isEmpty() ? defaultBotExecutable() : botExecutable),
      m_cachePath(cachePath.isEmpty() ? defaultCachePath() : cachePath),
      m_neonExecutable(neonExecutable.isEmpty() ? defaultNeonExecutable() : neonExecutable),
      m_chatCachePath(chatCachePath.isEmpty() ? defaultChatCachePath() : chatCachePath) {
    if (autoLoad) {
        loadCacheIfPresent();
        loadChatIfPresent();
        const QFileInfo info(m_cachePath);
        const bool stale = !info.exists()
            || info.lastModified().secsTo(QDateTime::currentDateTime()) > kCacheStaleSeconds;
        // Skip spawning background network processes during offscreen screenshot capture
        // when cached data is already loaded.
        const bool inScreenshotHarness = !qEnvironmentVariable("OMARCHY_LOOK_SCREENSHOT").isEmpty();
        if (!hasData() || (stale && !inScreenshotHarness))
            refresh(false);
    }
}

Backend::~Backend() {
    if (m_process && m_process->state() != QProcess::NotRunning) {
        m_process->kill();
        m_process->waitForFinished(1000);
    }
    if (m_chatProcess && m_chatProcess->state() != QProcess::NotRunning) {
        m_chatProcess->kill();
        m_chatProcess->waitForFinished(1000);
    }
}

QVariantMap Backend::selectedStrategy() const {
    if (m_selectedIndex >= 0 && m_selectedIndex < m_strategies.size())
        return m_strategies.at(m_selectedIndex).toMap();
    return {};
}

void Backend::selectStrategy(int index) {
    if (m_strategies.isEmpty())
        return;
    const int clamped = qBound(0, index, static_cast<int>(m_strategies.size()) - 1);
    if (clamped == m_selectedIndex)
        return;
    m_selectedIndex = clamped;
    emit selectedIndexChanged();
}

void Backend::refresh(bool forceFresh) {
    QStringList args{QStringLiteral("daily"), QStringLiteral("--json")};
    if (forceFresh)
        args << QStringLiteral("--refresh");
    setStatus(QStringLiteral("loading"));
    runBotCommand(args, JobKind::Refresh);
}

void Backend::rebalanceSelected() {
    const QVariantMap strat = selectedStrategy();
    const QString stratId = strat.value(QStringLiteral("id")).toString();
    if (stratId.isEmpty()) {
        setStatus(QStringLiteral("error"), QStringLiteral("No strategy loaded yet."), true);
        return;
    }
    setStatus(QStringLiteral("rebalancing"));
    runBotCommand({QStringLiteral("paper"), QStringLiteral("run"), QStringLiteral("--json"),
                   QStringLiteral("--strategy"), stratId},
                  JobKind::Rebalance);
}

void Backend::resetPaper(double capitalDkk) {
    const QVariantMap strat = selectedStrategy();
    const QString stratId = strat.value(QStringLiteral("id"), QStringLiteral("ensemble")).toString();
    setStatus(QStringLiteral("resetting"));
    runBotCommand({QStringLiteral("paper"), QStringLiteral("reset"), QStringLiteral("--json"),
                   QStringLiteral("--capital"), QString::number(capitalDkk, 'f', 2),
                   QStringLiteral("--strategy"), stratId},
                  JobKind::Reset);
}

void Backend::runBotCommand(const QStringList &args, JobKind kind) {
    if (m_busy)
        return;
    m_currentJob = kind;
    setBusy(true);

    // Hold a QEventLoopLocker so in-flight paper writes finish cleanly if the window closes.
    m_locker = std::make_unique<QEventLoopLocker>();

    if (!m_process) {
        m_process = new QProcess(this);
        connect(m_process, &QProcess::finished, this, &Backend::onProcessFinished);
        connect(m_process, &QProcess::errorOccurred, this, &Backend::onProcessError);
    }

    m_process->start(m_botExecutable, args);
}

void Backend::onProcessFinished(int exitCode, QProcess::ExitStatus exitStatus) {
    const QByteArray out = m_process->readAllStandardOutput().trimmed();
    const QByteArray err = m_process->readAllStandardError().trimmed();
    m_locker.reset();
    setBusy(false);

    if (exitStatus != QProcess::NormalExit || exitCode != 0) {
        const QString msg = err.isEmpty() ? QStringLiteral("Exit code %1").arg(exitCode) : QString::fromUtf8(err);
        setStatus(QStringLiteral("error"), msg, true);
        return;
    }

    if (!loadFromJsonBytes(out, true)) {
        setStatus(QStringLiteral("error"), QStringLiteral("Invalid JSON from mstr-bot."), true);
        return;
    }

    if (m_currentJob == JobKind::Rebalance) {
        const QJsonObject root = QJsonDocument::fromJson(out).object();
        const QJsonValue trade = root.value(QStringLiteral("last_trade"));
        if (trade.isObject()) {
            const QJsonObject t = trade.toObject();
            const QString side = t.value(QStringLiteral("side")).toString().toUpper();
            const double notional = t.value(QStringLiteral("notional_dkk")).toDouble();
            setStatus(QStringLiteral("rebalanced"), QStringLiteral("%1 %2 DKK").arg(side).arg(notional, 0, 'f', 0));
        } else {
            setStatus(QStringLiteral("no_trade"));
        }
    } else if (m_currentJob == JobKind::Reset) {
        setStatus(QStringLiteral("reset"));
    } else {
        setStatus(QStringLiteral("updated"));
    }
}

void Backend::onProcessError(QProcess::ProcessError error) {
    if (error == QProcess::FailedToStart) {
        m_locker.reset();
        setBusy(false);
        setStatus(QStringLiteral("error"),
                  QStringLiteral("Could not start %1").arg(m_botExecutable),
                  true);
    }
}

// --------------------------------------------------------------- Neon Advisor Chat

QString Backend::buildNeonPrompt(const QString &userQuestion) const {
    QStringList lines;
    lines << QStringLiteral(
        "Du er Neon, en venlig, klar og ærlig kvant-rådgiver inde i Omarchy-appen 'MSTR Strategy'. "
        "Svar kort, overskueligt og på brugerens sprog (standard dansk). Brug korte punkter og konkret "
        "dansk hverdags-sprog. Mind om at det er paper trading/uddannelse og ikke finansiel rådgivning, "
        "kun hvis det er naturligt. Giv aldrig kodeblokke medmindre brugeren beder om det.");

    lines << QStringLiteral("\n=== LIVE MARKEDSDATA (%1) ===").arg(m_marketDate);
    lines << QStringLiteral("MSTR: $%1 (%2 kr.) | BTC-USD: $%3 (weekend-gap %4%) | USD/DKK: %5 | VIX: %6 (%7)")
                 .arg(m_mstrUsd, 0, 'f', 2)
                 .arg(m_mstrDkk, 0, 'f', 2)
                 .arg(m_btcUsd, 0, 'f', 0)
                 .arg(m_quant.value(QStringLiteral("btc_gap_pct")).toDouble(), 0, 'f', 2)
                 .arg(m_usddkk, 0, 'f', 4)
                 .arg(m_quant.value(QStringLiteral("vix_close")).toDouble(), 0, 'f', 1)
                 .arg(m_quant.value(QStringLiteral("macro_da")).toString());
    const double atmIv = m_quant.value(QStringLiteral("atm_iv_pct"), -1.0).toDouble();
    const QString ivText = atmIv > 0.0
        ? QStringLiteral(" | Options IV=%1% (VRP %2%)")
              .arg(atmIv, 0, 'f', 1)
              .arg(m_quant.value(QStringLiteral("iv_vrp_pct")).toDouble(), 0, 'f', 1)
        : QString();
    lines << QStringLiteral("Kvant (qtmath): HMM=%1 (%2% bull) | GARCH årlig vol=%3%%4 | Spread z=%5 (korr=%6, half-life=%7d) | Kelly(0.25x)=%8%")
                 .arg(m_quant.value(QStringLiteral("regime_da")).toString())
                 .arg(m_quant.value(QStringLiteral("bull_prob_pct")).toDouble(), 0, 'f', 1)
                 .arg(m_quant.value(QStringLiteral("garch_ann_vol_pct")).toDouble(), 0, 'f', 1)
                 .arg(ivText)
                 .arg(m_quant.value(QStringLiteral("spread_zscore")).toDouble(), 0, 'f', 2)
                 .arg(m_quant.value(QStringLiteral("spread_corr")).toDouble(), 0, 'f', 2)
                 .arg(m_quant.value(QStringLiteral("half_life_days")).toDouble(), 0, 'f', 1)
                 .arg(m_quant.value(QStringLiteral("kelly_pct")).toDouble(), 0, 'f', 1);

    lines << QStringLiteral("Paper-konto (long-only): Total=%1 kr. | Kontant=%2 kr. | MSTR=%3 stk. (%4%) | P&L=%5 kr. | VaR 95%=%6 kr.")
                 .arg(m_paper.value(QStringLiteral("equity_dkk")).toDouble(), 0, 'f', 2)
                 .arg(m_paper.value(QStringLiteral("cash_dkk")).toDouble(), 0, 'f', 2)
                 .arg(m_paper.value(QStringLiteral("shares")).toDouble(), 0, 'f', 4)
                 .arg(m_paper.value(QStringLiteral("current_weight_pct")).toDouble(), 0, 'f', 1)
                 .arg(m_paper.value(QStringLiteral("pnl_dkk")).toDouble(), 0, 'f', 2)
                 .arg(m_paper.value(QStringLiteral("daily_var_95_dkk")).toDouble(), 0, 'f', 0);

    lines << QStringLiteral("\n=== DAGENS 4 STRATEGIER (valgt: %1) ===")
                 .arg(selectedStrategy().value(QStringLiteral("name")).toString());
    for (const QVariant &v : m_strategies) {
        const QVariantMap s = v.toMap();
        lines << QStringLiteral("- %1: %2 (%3% MSTR = %4 kr., kontant %5 kr.) | 5y=%6 kr. (%7%, Sharpe %8, DSR %9%, MaxDD -%10%) | %11")
                     .arg(s.value(QStringLiteral("name")).toString())
                     .arg(s.value(QStringLiteral("action_da")).toString())
                     .arg(s.value(QStringLiteral("target_weight_pct")).toDouble(), 0, 'f', 0)
                     .arg(s.value(QStringLiteral("target_mstr_dkk")).toDouble(), 0, 'f', 0)
                     .arg(s.value(QStringLiteral("target_cash_dkk")).toDouble(), 0, 'f', 0)
                     .arg(s.value(QStringLiteral("backtest_final_dkk")).toDouble(), 0, 'f', 0)
                     .arg(s.value(QStringLiteral("backtest_return_pct")).toDouble(), 0, 'f', 1)
                     .arg(s.value(QStringLiteral("backtest_sharpe")).toDouble(), 0, 'f', 2)
                     .arg(s.value(QStringLiteral("backtest_dsr_pct")).toDouble(), 0, 'f', 1)
                     .arg(s.value(QStringLiteral("backtest_max_dd_pct")).toDouble(), 0, 'f', 1)
                     .arg(s.value(QStringLiteral("guide_action_da")).toString());
    }

    // Include last 6 chat turns for natural follow-up discussion.
    const qsizetype total = m_chatMessages.size();
    const qsizetype start = qMax<qsizetype>(0, total - 7);
    if (start < total - 1) {
        lines << QStringLiteral("\n=== SENESTE SAMTALE ===");
        for (qsizetype i = start; i < total - 1; ++i) {
            const QVariantMap msg = m_chatMessages.at(i).toMap();
            const QString role = msg.value(QStringLiteral("role")).toString() == QStringLiteral("user")
                ? QStringLiteral("Bruger")
                : QStringLiteral("Neon");
            lines << QStringLiteral("%1: %2").arg(role, msg.value(QStringLiteral("text")).toString());
        }
    }

    lines << QStringLiteral("\n=== BRUGERENS SPØRGSMÅL ===");
    lines << userQuestion;
    return lines.join(QLatin1Char('\n'));
}

void Backend::askNeon(const QString &question) {
    const QString trimmed = question.trimmed();
    if (trimmed.isEmpty() || m_chatBusy)
        return;

    setChatError(QString());
    appendChatMessage(QStringLiteral("user"), trimmed);
    setChatBusy(true);
    m_chatLocker = std::make_unique<QEventLoopLocker>();

    if (!m_chatProcess) {
        m_chatProcess = new QProcess(this);
        connect(m_chatProcess, &QProcess::finished, this, &Backend::onChatFinished);
        connect(m_chatProcess, &QProcess::errorOccurred, this, &Backend::onChatError);
    }

    const QString prompt = buildNeonPrompt(trimmed);
    m_chatProcess->start(
        m_neonExecutable,
        {QStringLiteral("-p"), prompt,
         QStringLiteral("--disable-slash-commands"),
         QStringLiteral("--effort"), QStringLiteral("low"),
         QStringLiteral("--print-timeout"), QStringLiteral("60s")});
}

void Backend::requestDailyAdvice(bool danish) {
    if (danish) {
        askNeon(QStringLiteral(
            "Giv mig dagens korte og overskuelige råd ud fra dagens tal: "
            "1) Hvad skal jeg konkret gøre med mine 10.000 kr. i dag? "
            "2) Hvorfor anbefaler strategierne dette? "
            "3) Hvad skal jeg holde øje med i morgen?"));
    } else {
        askNeon(QStringLiteral(
            "Give me today's concise daily briefing based on the live numbers: "
            "1) What should I do with my 10,000 DKK today? "
            "2) Why do the strategies recommend this? "
            "3) What trigger should I watch for tomorrow?"));
    }
}

void Backend::clearChat() {
    m_chatMessages.clear();
    setChatError(QString());
    saveChatAtomic();
    emit chatMessagesChanged();
}

void Backend::appendChatMessage(const QString &role, const QString &text) {
    QVariantMap entry;
    entry.insert(QStringLiteral("role"), role);
    entry.insert(QStringLiteral("text"), text);
    entry.insert(QStringLiteral("time"), QTime::currentTime().toString(QStringLiteral("HH:mm")));
    m_chatMessages.append(entry);
    while (m_chatMessages.size() > kMaxPersistedChatMessages)
        m_chatMessages.removeFirst();
    saveChatAtomic();
    emit chatMessagesChanged();
}

void Backend::onChatFinished(int exitCode, QProcess::ExitStatus exitStatus) {
    const QString reply = QString::fromUtf8(m_chatProcess->readAllStandardOutput()).trimmed();
    const QString err = QString::fromUtf8(m_chatProcess->readAllStandardError()).trimmed();
    m_chatLocker.reset();
    setChatBusy(false);

    if (exitStatus != QProcess::NormalExit || exitCode != 0 || reply.isEmpty()) {
        const QString msg = err.isEmpty() ? QStringLiteral("Neon returned no answer (exit %1)").arg(exitCode) : err;
        setChatError(msg);
        return;
    }
    appendChatMessage(QStringLiteral("assistant"), reply);
}

void Backend::onChatError(QProcess::ProcessError error) {
    if (error == QProcess::FailedToStart) {
        m_chatLocker.reset();
        setChatBusy(false);
        setChatError(QStringLiteral("Could not start %1").arg(m_neonExecutable));
    }
}

void Backend::setChatBusy(bool value) {
    if (m_chatBusy == value)
        return;
    m_chatBusy = value;
    emit chatBusyChanged();
}

void Backend::setChatError(const QString &err) {
    if (m_chatError == err)
        return;
    m_chatError = err;
    emit chatErrorChanged();
}

// --------------------------------------------------------------- JSON & Atomic Cache

bool Backend::loadFromJsonBytes(const QByteArray &bytes, bool saveCache) {
    QJsonParseError parseError;
    const QJsonDocument doc = QJsonDocument::fromJson(bytes, &parseError);
    if (parseError.error != QJsonParseError::NoError || !doc.isObject())
        return false;

    const QJsonObject root = doc.object();
    const QJsonObject market = root.value(QStringLiteral("market")).toObject();
    const QJsonArray strats = root.value(QStringLiteral("strategies")).toArray();
    if (strats.isEmpty())
        return false;

    m_marketDate = market.value(QStringLiteral("date")).toString();
    m_mstrUsd = market.value(QStringLiteral("mstr_usd")).toDouble();
    m_mstrDkk = market.value(QStringLiteral("mstr_dkk")).toDouble();
    m_btcUsd = market.value(QStringLiteral("btc_usd")).toDouble();
    m_usddkk = market.value(QStringLiteral("usddkk")).toDouble(6.85);
    m_evalStartDate = market.value(QStringLiteral("eval_start_date")).toString();
    m_evalDays = market.value(QStringLiteral("eval_days")).toInt();

    m_quant = root.value(QStringLiteral("quant")).toObject().toVariantMap();
    m_paper = root.value(QStringLiteral("paper")).toObject().toVariantMap();
    m_strategies = strats.toVariantList();

    if (m_selectedIndex >= m_strategies.size())
        m_selectedIndex = 0;

    if (saveCache)
        saveBytesAtomic(m_cachePath, bytes);

    emit dataChanged();
    emit selectedIndexChanged();
    return true;
}

bool Backend::saveBytesAtomic(const QString &path, const QByteArray &bytes) const {
    const QFileInfo info(path);
    if (!QDir().mkpath(info.absolutePath()))
        return false;

    // Atomic save via QSaveFile without direct-write fallback to avoid truncating cached data.
    QSaveFile file(path);
    file.setDirectWriteFallback(false);
    if (!file.open(QIODevice::WriteOnly))
        return false;
    if (file.write(bytes) != bytes.size()) {
        file.cancelWriting();
        return false;
    }
    return file.commit();
}

void Backend::loadCacheIfPresent() {
    QFile file(m_cachePath);
    if (!file.open(QIODevice::ReadOnly))
        return;
    loadFromJsonBytes(file.readAll(), false);
}

void Backend::loadChatIfPresent() {
    QFile file(m_chatCachePath);
    if (!file.open(QIODevice::ReadOnly))
        return;
    const QJsonDocument doc = QJsonDocument::fromJson(file.readAll());
    if (!doc.isArray())
        return;
    m_chatMessages = doc.array().toVariantList();
    emit chatMessagesChanged();
}

void Backend::saveChatAtomic() const {
    const QJsonArray arr = QJsonArray::fromVariantList(m_chatMessages);
    saveBytesAtomic(m_chatCachePath, QJsonDocument(arr).toJson(QJsonDocument::Compact));
}

void Backend::setBusy(bool value) {
    if (m_busy == value)
        return;
    m_busy = value;
    emit busyChanged();
}

void Backend::setStatus(const QString &code, const QString &detail, bool isError) {
    m_statusCode = code;
    m_statusDetail = detail;
    m_hasError = isError;
    emit statusChanged();
}

#pragma once

#include <QByteArray>
#include <QEventLoopLocker>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QObject>
#include <QProcess>
#include <QString>
#include <QTimer>
#include <QVariantList>
#include <QVariantMap>

#include <memory>

class Backend : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool busy READ busy NOTIFY busyChanged)
    Q_PROPERTY(bool hasData READ hasData NOTIFY dataChanged)
    Q_PROPERTY(bool hasError READ hasError NOTIFY statusChanged)
    Q_PROPERTY(QString statusCode READ statusCode NOTIFY statusChanged)
    Q_PROPERTY(QString statusDetail READ statusDetail NOTIFY statusChanged)

    Q_PROPERTY(QString marketDate READ marketDate NOTIFY dataChanged)
    Q_PROPERTY(double mstrUsd READ mstrUsd NOTIFY dataChanged)
    Q_PROPERTY(double mstrDkk READ mstrDkk NOTIFY dataChanged)
    Q_PROPERTY(double btcUsd READ btcUsd NOTIFY dataChanged)
    Q_PROPERTY(double usddkk READ usddkk NOTIFY dataChanged)
    Q_PROPERTY(QString evalStartDate READ evalStartDate NOTIFY dataChanged)
    Q_PROPERTY(int evalDays READ evalDays NOTIFY dataChanged)
    Q_PROPERTY(bool dataDegraded READ dataDegraded NOTIFY dataChanged)
    Q_PROPERTY(QString dataWarningText READ dataWarningText NOTIFY dataChanged)

    Q_PROPERTY(QString brokerProfile READ brokerProfile NOTIFY dataChanged)
    Q_PROPERTY(QVariantMap broker READ broker NOTIFY dataChanged)
    Q_PROPERTY(QVariantMap brokerComparison READ brokerComparison NOTIFY dataChanged)
    Q_PROPERTY(QVariantMap briefing READ briefing NOTIFY dataChanged)
    Q_PROPERTY(QVariantMap quant READ quant NOTIFY dataChanged)
    Q_PROPERTY(QVariantMap paper READ paper NOTIFY dataChanged)
    Q_PROPERTY(QVariantList strategies READ strategies NOTIFY dataChanged)
    Q_PROPERTY(int selectedIndex READ selectedIndex WRITE selectStrategy NOTIFY selectedIndexChanged)
    Q_PROPERTY(QVariantMap selectedStrategy READ selectedStrategy NOTIFY selectedIndexChanged)

    // Neon advisor chat state
    Q_PROPERTY(bool chatBusy READ chatBusy NOTIFY chatBusyChanged)
    Q_PROPERTY(QVariantList chatMessages READ chatMessages NOTIFY chatMessagesChanged)
    Q_PROPERTY(QString chatError READ chatError NOTIFY chatErrorChanged)
    Q_PROPERTY(bool hasGeminiApiKey READ hasGeminiApiKey NOTIFY geminiKeyChanged)

public:
    explicit Backend(QObject *parent = nullptr,
                     const QString &botExecutable = QString(),
                     const QString &cachePath = QString(),
                     bool autoLoad = true,
                     const QString &neonExecutable = QString(),
                     const QString &chatCachePath = QString());
    ~Backend() override;

    bool busy() const { return m_busy; }
    bool hasData() const { return !m_strategies.isEmpty(); }
    bool hasError() const { return m_hasError; }
    QString statusCode() const { return m_statusCode; }
    QString statusDetail() const { return m_statusDetail; }

    QString marketDate() const { return m_marketDate; }
    double mstrUsd() const { return m_mstrUsd; }
    double mstrDkk() const { return m_mstrDkk; }
    double btcUsd() const { return m_btcUsd; }
    double usddkk() const { return m_usddkk; }
    QString evalStartDate() const { return m_evalStartDate; }
    int evalDays() const { return m_evalDays; }
    bool dataDegraded() const { return m_dataDegraded; }
    QString dataWarningText() const { return m_dataWarningText; }

    QString brokerProfile() const { return m_brokerProfile; }
    QVariantMap broker() const { return m_broker; }
    QVariantMap brokerComparison() const { return m_brokerComparison; }
    QVariantMap briefing() const { return m_briefing; }
    QVariantMap quant() const { return m_quant; }
    QVariantMap paper() const { return m_paper; }
    QVariantList strategies() const { return m_strategies; }
    int selectedIndex() const { return m_selectedIndex; }
    QVariantMap selectedStrategy() const;

    bool chatBusy() const { return m_chatBusy; }
    QVariantList chatMessages() const { return m_chatMessages; }
    QString chatError() const { return m_chatError; }
    bool hasGeminiApiKey() const;

    Q_INVOKABLE void selectStrategy(int index);
    Q_INVOKABLE void setBrokerProfile(const QString &brokerId);
    Q_INVOKABLE void refresh(bool forceFresh = true);
    Q_INVOKABLE void rebalanceSelected();
    Q_INVOKABLE void resetPaper(double capitalDkk = 10000.0);

    Q_INVOKABLE void askNeon(const QString &question);
    Q_INVOKABLE void requestDailyAdvice(bool danish = true);
    Q_INVOKABLE void clearChat();
    Q_INVOKABLE void saveGeminiApiKey(const QString &apiKey);

    bool loadFromJsonBytes(const QByteArray &bytes, bool saveCache = false);
    QString cacheFilePath() const { return m_cachePath; }
    QString chatCacheFilePath() const { return m_chatCachePath; }

signals:
    void busyChanged();
    void dataChanged();
    void statusChanged();
    void selectedIndexChanged();
    void chatBusyChanged();
    void chatMessagesChanged();
    void chatErrorChanged();
    void geminiKeyChanged();

private:
    enum class JobKind { Refresh, Rebalance, Reset, BrokerChange };

    void runBotCommand(const QStringList &args, JobKind kind);
    void onProcessFinished(int exitCode, QProcess::ExitStatus exitStatus);
    void onProcessError(QProcess::ProcessError error);
    void onBotTimeout();
    void setBusy(bool value);
    void setStatus(const QString &code, const QString &detail = QString(), bool isError = false);

    QString effectiveGeminiApiKey() const;
    QString buildNeonPrompt(const QString &userQuestion) const;
    void appendChatMessage(const QString &role, const QString &text);
    void sendViaGeminiApi(const QString &apiKey, const QString &prompt);
    void onGeminiReplyFinished();
    void onChatFinished(int exitCode, QProcess::ExitStatus exitStatus);
    void onChatError(QProcess::ProcessError error);
    void onChatTimeout();
    void setChatBusy(bool value);
    void setChatError(const QString &err);

    bool saveBytesAtomic(const QString &path, const QByteArray &bytes) const;
    void loadCacheIfPresent();
    void loadChatIfPresent();
    void saveChatAtomic() const;

    QString m_botExecutable;
    QString m_cachePath;
    QString m_neonExecutable;
    QString m_chatCachePath;
    QString m_geminiKeyPath;

    QProcess *m_process = nullptr;
    QTimer *m_botTimer = nullptr;
    std::unique_ptr<QEventLoopLocker> m_locker;
    JobKind m_currentJob = JobKind::Refresh;

    QProcess *m_chatProcess = nullptr;
    QTimer *m_chatTimer = nullptr;
    QNetworkAccessManager *m_nam = nullptr;
    QNetworkReply *m_geminiReply = nullptr;
    std::unique_ptr<QEventLoopLocker> m_chatLocker;

    bool m_busy = false;
    bool m_hasError = false;
    QString m_statusCode;
    QString m_statusDetail;

    QString m_marketDate;
    double m_mstrUsd = 0.0;
    double m_mstrDkk = 0.0;
    double m_btcUsd = 0.0;
    double m_usddkk = 6.85;
    QString m_evalStartDate;
    int m_evalDays = 0;
    bool m_dataDegraded = false;
    QString m_dataWarningText;

    QString m_brokerProfile = QStringLiteral("saxo_auto");
    QVariantMap m_broker;
    QVariantMap m_brokerComparison;
    QVariantMap m_briefing;
    QVariantMap m_quant;
    QVariantMap m_paper;
    QVariantList m_strategies;
    int m_selectedIndex = 0;

    bool m_chatBusy = false;
    QVariantList m_chatMessages;
    QString m_chatError;
};

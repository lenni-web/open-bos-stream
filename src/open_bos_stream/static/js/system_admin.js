let streamLogRefreshTimer = null;

function setSystemAdminFeedback(message, isError = false) {
    const feedback = document.getElementById("system-admin-feedback");
    if (!feedback) {
        return;
    }
    feedback.textContent = message;
    feedback.classList.toggle("is-error", isError);
}

async function refreshStreamLog() {
    const status = document.getElementById("stream-log-status");
    const content = document.getElementById("stream-log-content");
    const button = document.getElementById("stream-log-refresh");
    if (!status || !content) {
        return;
    }

    status.textContent = "Wird geladen …";
    if (button) {
        button.disabled = true;
    }
    try {
        const result = await api.streamLog();
        content.textContent = result.content || "Keine Meldungen vorhanden.";
        status.textContent =
            `Aktualisiert ${new Date(result.generated_at).toLocaleTimeString("de-DE")}`;
        content.scrollTop = content.scrollHeight;
        setSystemAdminFeedback("");
    } catch (error) {
        status.textContent = "Abruf fehlgeschlagen";
        setSystemAdminFeedback(error.message, true);
    } finally {
        if (button) {
            button.disabled = false;
        }
    }
}

function stopStreamLogRefresh() {
    if (streamLogRefreshTimer !== null) {
        window.clearInterval(streamLogRefreshTimer);
        streamLogRefreshTimer = null;
    }
}

async function toggleStreamLog() {
    const panel = document.getElementById("stream-log-panel");
    const button = document.getElementById("stream-log-toggle");
    if (!panel || !button) {
        return;
    }

    panel.hidden = !panel.hidden;
    button.textContent = panel.hidden
        ? "Stream-Log anzeigen"
        : "Stream-Log schließen";
    stopStreamLogRefresh();
    if (!panel.hidden) {
        await refreshStreamLog();
        streamLogRefreshTimer = window.setInterval(
            refreshStreamLog,
            5000
        );
    }
}

async function requestSystemReboot() {
    if (!window.confirm(
        "Server wirklich neu starten? Alle laufenden Streams werden kurz unterbrochen."
    )) {
        return;
    }
    if (!window.confirm(
        "Neustart endgültig bestätigen. Die Oberfläche ist danach kurz nicht erreichbar."
    )) {
        return;
    }

    const button = document.getElementById("system-reboot");
    if (button) {
        button.disabled = true;
    }
    try {
        const result = await api.rebootSystem();
        setSystemAdminFeedback(result.message);
    } catch (error) {
        setSystemAdminFeedback(error.message, true);
        if (button) {
            button.disabled = false;
        }
    }
}

document.getElementById("stream-log-toggle")?.addEventListener(
    "click",
    toggleStreamLog
);
document.getElementById("stream-log-refresh")?.addEventListener(
    "click",
    refreshStreamLog
);
document.getElementById("system-reboot")?.addEventListener(
    "click",
    requestSystemReboot
);

// Stand der Datensicherung (die Sicherung selbst läuft außerhalb der Anwendung).
const BACKUP_STATES = {
    ok: "In Ordnung", stale: "Veraltet", failed: "Fehlgeschlagen", external: "Kopie fehlt", never: "Noch keine",
};
const BACKUP_KINDS = {smb: "NAS", sftp: "SFTP", nextcloud: "Nextcloud", webdav: "WebDAV", ordner: "Ordner"};

function renderBackupTargets(targets) {
    const list = document.getElementById("system-backup-targets");
    if (!list) {
        return;
    }
    list.hidden = !targets.length;
    list.replaceChildren(...targets.map((target) => {
        const item = document.createElement("li");
        item.classList.toggle("is-error", !target.ok);
        const when = target.last_success
            ? `zuletzt am ${new Date(target.last_success).toLocaleString("de-DE")}` : "noch nie übertragen";
        const kind = BACKUP_KINDS[target.kind];
        item.textContent = `${target.name}${kind ? ` (${kind})` : ""}: ${when}.`
            + (target.message ? ` ${target.message}` : "");
        return item;
    }));
}

async function refreshBackupStatus() {
    const state = document.getElementById("system-backup-state");
    const text = document.getElementById("system-backup-text");
    if (!state || !text) {
        return;
    }
    try {
        const data = await api.get("/system/backup");
        state.textContent = BACKUP_STATES[data.state] ?? data.state;
        state.classList.toggle("is-error", data.problem);
        const when = data.last_success ? new Date(data.last_success).toLocaleString("de-DE") : null;
        const size = data.size ? ` · ${(data.size / 1024 / 1024).toFixed(1)} MB` : "";
        text.textContent = [
            when ? `Zuletzt erfolgreich am ${when}${size}.` : "Es gibt noch keine Sicherung.",
            data.target ? `Ziel: ${data.target}${data.with_media ? " (mit Aufnahmen)" : " (ohne Aufnahmen)"}.` : "",
            data.message && data.state !== "external" ? `Fehler: ${data.message}` : "",
            data.state === "never" ? "Auf dem Server: ./scripts/backup.sh" : "",
            when && !data.external.length
                ? "Die Sicherung liegt nur auf diesem Server und schützt nicht vor dessen Ausfall." : "",
        ].filter(Boolean).join(" ");
        renderBackupTargets(data.external);
    } catch (error) {
        text.textContent = error.message;
    }
}


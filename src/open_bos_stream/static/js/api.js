class OBSApi {

    // ---------------------------------------------------------
    // HTTP Helper
    // ---------------------------------------------------------

    async request(url, options = {}) {
        let response;
        const timeoutMs = options.timeoutMs ?? 0;
        const requestOptions = {...options};
        delete requestOptions.timeoutMs;
        const controller = timeoutMs > 0
            ? new AbortController()
            : null;
        const timeout = controller
            ? window.setTimeout(
                () => controller.abort(),
                timeoutMs
            )
            : null;
        if (controller) {
            requestOptions.signal = controller.signal;
        }

        try {
            response = await fetch(url, requestOptions);
        } catch (error) {
            if (error.name === "AbortError") {
                throw new Error(
                    "Speichern dauert ungewöhnlich lange. " +
                    "Der Vorgang wurde nach " +
                    `${Math.round(timeoutMs / 1000)} Sekunden beendet.`
                );
            }

            throw new Error(
                "Verbindung zur Anwendung fehlgeschlagen."
            );
        } finally {
            if (timeout !== null) {
                window.clearTimeout(timeout);
            }
        }

        const contentType =
            response.headers.get("content-type") ?? "";

        let payload = null;

        if (contentType.includes("application/json")) {
            payload = await response.json();
        } else {
            payload = await response.text();
        }

        if (!response.ok) {
            const detail = payload?.detail;
            const message =
                detail?.message ??
                detail?.[0]?.msg ??
                (
                    typeof detail === "string"
                        ? detail
                        : null
                ) ??
                payload?.error ??
                `Anfrage fehlgeschlagen (HTTP ${response.status}).`;

            const error = new Error(message);
            error.status = response.status;
            error.url = url;
            throw error;
        }

        return payload;
    }

    async get(url) {
        return await this.request(url);
    }

    async post(url, body = null) {
        const options = {
            method: "POST",
        };

        if (body !== null) {
            options.headers = {
                "Content-Type": "application/json",
            };

            options.body = JSON.stringify(body);
        }

        return await this.request(url, options);
    }

    async put(url, body, options = {}) {

        return await this.request(url, {
            ...options,
            method: "PUT",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify(body),
        });
    }

    async patch(url, body) {
        return await this.request(url, {
            method: "PATCH",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify(body),
        });
    }

    async testConfig(config) {
        return await this.post(
            "/config/test",
            config
        );
    }

    async restoreConfig() {
        return await this.post(
            "/config/restore"
        );
    }

    async probeSource(sourceId) {
        return await this.post(
            `/dashboard/sources/${encodeURIComponent(sourceId)}/probe`
        );
    }

    async delete(url) {

        return await this.request(url, {
            method: "DELETE",
        });
    }

    // ---------------------------------------------------------
    // Dashboard
    // ---------------------------------------------------------

    async dashboard(eventsAfter = null) {

        // Nur neue Einträge des Ereignisprotokolls abholen.
        const query = Number.isInteger(eventsAfter)
            ? `?events_after=${eventsAfter}`
            : "";
        return await this.get(
            "/dashboard/status" + query
        );

    }

    // ---------------------------------------------------------
    // Stream
    // ---------------------------------------------------------

    async status() {

        return await this.get(
            "/stream/status"
        );

    }

    async start() {

        return await this.post(
            "/stream/start"
        );

    }

    async stop() {

        return await this.post(
            "/stream/stop"
        );

    }

    // ---------------------------------------------------------
    // Health
    // ---------------------------------------------------------

    async health() {

        return await this.get(
            "/system/health"
        );

    }

    async loadHistory() {
        return await this.get("/system/load-history");
    }

    async streamLog() {
        return await this.get("/system/stream-log");
    }

    async rebootSystem() {
        return await this.post("/system/reboot");
    }

    // ---------------------------------------------------------
    // Recording
    // ---------------------------------------------------------

    async startRecording(sourceId) {

        return await this.post(
            `/recording/sources/${encodeURIComponent(sourceId)}/start`
        );

    }

    async stopRecording(sourceId) {

        return await this.post(
            `/recording/sources/${encodeURIComponent(sourceId)}/stop`
        );

    }

    async recordingFiles() {

        return await this.get(
            "/recording/files"
        );

    }

    async deleteRecording(filename) {

        return await this.delete(
            "/recording/" + filename
        );

    }

    // ---------------------------------------------------------
    // Snapshot
    // ---------------------------------------------------------

    async createSnapshot(sourceId) {

        return await this.post(
            `/snapshot/sources/${encodeURIComponent(sourceId)}`
        );

    }

    async snapshotFiles() {

        return await this.get(
            "/snapshot/files"
        );

    }

    async deleteSnapshot(filename) {

        return await this.delete(
            "/snapshot/" + filename
        );

    }

    snapshotUrl(filename) {

        return "/snapshot/view/" + filename;

    }

    // ---------------------------------------------------------
    // Configuration
    // ---------------------------------------------------------

    async config() {

        return await this.get(
            "/config/"
        );

    }

    async mediaFiles() {

        return this.get(
            "/media/files"
        );

    }

    async saveConfig(config) {

        return await this.put(
            "/config/",
            config,
            {timeoutMs: 35000}
        );

    }

    async saveSources(sources) {

        return await this.put(
            "/config/sources",
            sources,
            {timeoutMs: 35000}
        );

    }

    async saveMediaCapture(mediaCapture) {

        return await this.put(
            "/config/media-capture",
            mediaCapture
        );

    }

    async notificationSettings() {

        return await this.get("/config/notifications");

    }

    async saveNotificationSettings(settings) {

        return await this.put(
            "/config/notifications",
            settings
        );

    }

    async sendTestNotification() {

        return await this.post("/config/notifications/test");

    }

    async saveStorage(storage) {

        return await this.put(
            "/config/storage",
            storage
        );

    }

    async setRecordingProtected(filename, protectedFlag) {

        return await this.put(
            `/recording/${encodeURIComponent(filename)}/protected`,
            {protected: protectedFlag}
        );

    }

    async setSnapshotProtected(filename, protectedFlag) {

        return await this.put(
            `/snapshot/${encodeURIComponent(filename)}/protected`,
            {protected: protectedFlag}
        );

    }

    async encoders(source) {

        return await this.post(
            "/encoder/",
            source,
        );

    }

    async displayConfig() {
        return await this.get(
            "/display/config"
        );
    }

    async displayStatus() {
        return await this.get(
            "/display/status"
        );
    }

    async saveDisplayConfig(config) {
        return await this.put(
            "/display/config",
            config
        );
    }

    async webAccessConfig() {
        return await this.get("/web-access/config");
    }

    async webAccessStatus() {
        return await this.get("/web-access/status");
    }

    async saveWebAccessConfig(config) {
        return await this.put("/web-access/config", config);
    }
}

async function apiStartStreamOutput(name) {
    return await api.post(
        `/stream-output/${encodeURIComponent(name)}/start`,
    );
}

async function apiStopStreamOutput(name) {
    return await api.post(
        `/stream-output/${encodeURIComponent(name)}/stop`,
    );
}



const api = new OBSApi();

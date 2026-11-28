"use strict";

// DJI-Geräte auf der Seite Drohnen: benennen, Wehr zuordnen, sperren.

const djiDevices = {data: null, timer: null, message: ""};

// Einsätze je Drohne (Quellen und DJI-Drohnen) mit beteiligten Personen.
const droneHistory = {data: null, open: new Set()};

function droneHistoryCount(count) {
    return count === 1 ? "1 Einsatz" : `${count} Einsätze`;
}

function droneHistoryEntry(entry) {
    const date = new Date(entry.alarm_at).toLocaleDateString("de-DE",
        {day: "2-digit", month: "2-digit", year: "numeric"});
    return `
        <li class="drone-history-entry">
            <div class="dji-device-head">
                <strong>${escapeHTML(date)} · ${escapeHTML(entry.title)}</strong>
                ${entry.exercise ? '<span class="org-chip">Übung</span>' : ""}
                ${entry.running ? '<span class="org-chip is-valid">läuft</span>' : ""}
            </div>
            ${entry.persons.length ? `<ul class="drone-history-persons">${entry.persons.map(person => `
                <li>${escapeHTML(person.name)}
                    <small class="is-muted">${escapeHTML(
                        [person.roles.join(", "), person.organization_name].filter(Boolean).join(" · "))}</small>
                </li>`).join("")}</ul>`
                : '<small class="is-muted">Keine Personen eingetragen.</small>'}
        </li>`;
}

function droneHistoryHTML(kind, key) {
    if (!droneHistory.data) {
        return "";
    }
    const item = droneHistory.data[kind]?.[key] || {count: 0, hidden: 0, incidents: []};
    if (!item.count) {
        return '<p class="drone-history is-muted">Noch in keinem Einsatz.</p>';
    }
    const id = `${kind}:${key}`;
    return `
        <details class="drone-history" data-history-id="${escapeHTML(id)}"
            ${droneHistory.open.has(id) ? "open" : ""} ontoggle="rememberDroneHistory(this)">
            <summary>${droneHistoryCount(item.count)}</summary>
            ${item.incidents.length
                ? `<ul class="drone-history-list">${item.incidents.map(droneHistoryEntry).join("")}</ul>` : ""}
            ${item.hidden ? `<p class="is-muted">${item.incidents.length ? "Weitere " : ""}${droneHistoryCount(item.hidden)}
                ohne Einsichtsrecht.</p>` : ""}
        </details>`;
}

function rememberDroneHistory(element) {
    droneHistory.open[element.open ? "add" : "delete"](element.dataset.historyId);
}

// Platzhalter in den Quellenlisten füllen (auch nach deren Neuaufbau).
function fillDroneHistory() {
    document.querySelectorAll("[data-source-history]").forEach(element => {
        element.innerHTML = droneHistoryHTML("sources", element.dataset.sourceHistory);
    });
}

async function loadDroneHistory() {
    try {
        droneHistory.data = await api.get("/api/drones/history");
    } catch (error) {
        console.debug("Einsätze der Drohnen:", error);
        return;
    }
    fillDroneHistory();
    renderDjiDevices();
}

function renderDjiDevices() {
    const root = document.getElementById("dji-devices");
    const data = djiDevices.data;
    if (!root || !data) {
        return;
    }
    // Laufende Eingaben nicht durch das Nachladen überschreiben.
    if (root.contains(document.activeElement) && ["INPUT", "SELECT"].includes(document.activeElement.tagName)) {
        return;
    }
    const hint = !data.configured
        ? "Die DJI-Anbindung ist auf dem Server noch nicht eingerichtet."
        : (data.broker_connected ? "Der Nachrichtendienst läuft." : "Der Nachrichtendienst ist nicht erreichbar.");
    const organizations = item => [
        `<option value="">– keine Wehr –</option>`,
        ...data.organizations.map(org => `<option value="${Number(org.id)}"
            ${org.id === item.organization_id ? "selected" : ""}>${escapeHTML(org.name)}</option>`),
        item.organization_id && !data.organizations.some(org => org.id === item.organization_id)
            ? `<option value="${Number(item.organization_id)}" selected>
                ${escapeHTML(data.organization_names[item.organization_id] ?? "?")}</option>` : "",
    ].join("");
    root.innerHTML = `
        <p class="incident-hint">${escapeHTML(hint)}</p>
        ${djiDevices.message ? `<p class="service-inline-status">${escapeHTML(djiDevices.message)}</p>` : ""}
        ${data.devices.length ? `<ul class="dji-device-list">${data.devices.map(item => `
            <li data-serial="${escapeHTML(item.serial)}">
                <div class="dji-device-head">
                    <strong>${escapeHTML(item.name || item.model)}</strong>
                    <span class="org-chip ${item.state.online ? "is-valid" : "is-muted"}">
                        ${item.state.online ? "sendet" : "offline"}</span>
                </div>
                <small class="is-muted">${item.kind === "aircraft" ? "Drohne" : "Fernsteuerung"} ·
                    ${escapeHTML(item.model)} · ${escapeHTML(item.serial)}
                    ${item.blocked ? " · gesperrt" : ""}</small>
                ${item.kind === "aircraft" ? droneHistoryHTML("devices", item.serial) : ""}
                ${item.kind === "aircraft" ? djiLiveHTML(item, data.profiles ?? []) : ""}
                ${item.can_manage ? `<form class="dji-device-form" onsubmit="saveDjiDevice(event)">
                    <input class="bos-input" name="name" maxlength="80" value="${escapeHTML(item.name)}"
                        placeholder="Rufname" aria-label="Rufname">
                    <select class="bos-input" name="organization_id" aria-label="Wehr">${organizations(item)}</select>
                    <button class="bos-button bos-button-small bos-button-green" type="submit">Speichern</button>
                    <button class="bos-button bos-button-small" type="button"
                        onclick="blockDjiDevice(this, ${item.blocked ? "false" : "true"})">
                        ${item.blocked ? "Entsperren" : "Sperren"}</button>
                    <button class="bos-button bos-button-small app-logout" type="button"
                        onclick="deleteDjiDevice(this)">Entfernen</button>
                </form>` : ""}
            </li>`).join("")}</ul>`
            : '<p class="incident-empty">Noch kein Gerät. Neue Geräte erscheinen nach dem ersten Verbinden.</p>'}`;
}

const DJI_QUALITIES = [[0, "Automatisch"], [1, "Flüssig (wenig Daten)"], [2, "Standard"], [3, "HD"], [4, "Ultra-HD"]];
const DJI_LENSES = {normal: "Standard", wide: "Weitwinkel", zoom: "Zoom", thermal: "Wärmebild", ir: "Wärmebild"};

const DJI_LIVE_TEXT = {starting: "wird gestartet …", live: "läuft", error: "Fehler", stopped: "aus"};

function djiProfileLabel(value) {
    const known = typeof SOURCE_PROFILES !== "undefined"
        ? SOURCE_PROFILES.find(entry => entry[0] === value) : null;
    return known ? known[1] : value;
}

// Livebild einschalten, Optionen, Autostart, von Hand starten und stoppen.
function djiLiveHTML(item, profiles) {
    if (!item.organization_id) {
        return "";
    }
    const receiver = item.receiver ?? {enabled: false, profile: "direct", record: true};
    const mayStream = item.can_operate || item.can_manage;
    const state = item.live?.status ?? "stopped";
    const running = state === "live" || state === "starting";
    const choices = profiles.includes(receiver.profile) ? profiles : [...profiles, receiver.profile];
    return `
        <div class="dji-live">
            ${item.can_manage ? `
                <label class="switch-row">
                    <input type="checkbox" ${receiver.enabled ? "checked" : ""}
                        onchange="setDjiLive(this, {enabled: this.checked})">
                    <span><strong>Livebild</strong><small>Open BOS richtet den Empfang selbst ein.</small></span>
                </label>`
                : `<small class="is-muted">Livebild: ${receiver.enabled ? "eingerichtet" : "nicht eingerichtet"}</small>`}
            ${receiver.enabled && item.can_manage ? `
                <label class="dji-live-source">Empfangsprofil
                    <select class="bos-input" onchange="setDjiProfile(this)">
                        ${choices.map(value => `<option value="${escapeHTML(value)}"
                            ${value === receiver.profile ? "selected" : ""}>${escapeHTML(djiProfileLabel(value))}</option>`).join("")}
                    </select></label>
                <label class="switch-row">
                    <input type="checkbox" ${receiver.record ? "checked" : ""}
                        onchange="setDjiLive(this, {record: this.checked})">
                    <span><strong>Im Einsatz aufnehmen</strong><small>Aufnahme startet, sobald im Einsatz ein Bild ankommt.</small></span>
                </label>` : ""}
            ${receiver.enabled && mayStream ? `
                <label class="switch-row">
                    <input type="checkbox" ${item.autostart ? "checked" : ""}
                        onchange="setDjiLive(this, {autostart: this.checked})">
                    <span><strong>Autostart</strong><small>Livebild startet von selbst, solange die Drohne
                        in einem Einsatz ist und sendet (Datenvolumen beachten).</small></span>
                </label>` : ""}
            ${receiver.enabled && mayStream ? `
                <label class="dji-live-source">Bildqualität
                    <select class="bos-input" onchange="setDjiLive(this, {quality: Number(this.value)})">
                        ${DJI_QUALITIES.map(([value, label]) => `<option value="${value}"
                            ${value === (receiver.quality ?? 0) ? "selected" : ""}>${label}</option>`).join("")}
                    </select></label>` : ""}
            ${state === "live" && item.can_operate && (item.lenses ?? []).length ? `
                <div class="dji-device-form" role="group" aria-label="Linse">
                    <small class="is-muted">Linse</small>
                    ${item.lenses.map(lens => `<button class="bos-button bos-button-small
                        ${item.live?.lens === lens ? "bos-button-green" : ""}" type="button"
                        data-lens="${escapeHTML(lens)}" onclick="setDjiLens(this)">${escapeHTML(DJI_LENSES[lens] ?? lens)}</button>`).join("")}
                </div>` : ""}
            ${receiver.enabled && item.can_operate ? `
                <div class="dji-device-form">
                    <button class="bos-button bos-button-small" type="button"
                        onclick="switchDjiLive(this, ${running ? "false" : "true"})">
                        Livebild ${running ? "stoppen" : "starten"}</button>
                    <small class="is-muted">${DJI_LIVE_TEXT[state] ?? ""}${item.live?.message
                        ? ` · ${escapeHTML(item.live.message)}` : ""}</small>
                </div>` : ""}
        </div>`;
}

function setDjiProfile(select) {
    if (select.value !== "direct"
        && !window.confirm("Profile mit Umwandlung starten den Videodienst neu; laufende Livebilder setzen kurz aus. Fortfahren?")) {
        select.blur();
        renderDjiDevices();
        return;
    }
    setDjiLive(select, {profile: select.value});
}

function setDjiLive(element, body) {
    const url = `${djiDeviceUrl(element)}/live`;
    djiDeviceRequest(() => api.request(url, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body),
    }), "Gespeichert.");
}

function setDjiLens(button) {
    const url = `${djiDeviceUrl(button)}/live/lens`;
    djiDeviceRequest(() => api.request(url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({lens: button.dataset.lens}),
    }), "Befehl gesendet.");
}

function switchDjiLive(button, start) {
    const url = `${djiDeviceUrl(button)}/live/${start ? "start" : "stop"}`;
    djiDeviceRequest(() => api.request(url, {method: "POST"}),
        start ? "Startbefehl gesendet." : "Livebild gestoppt.");
}

async function djiDeviceRequest(request, message = "") {
    try {
        djiDevices.data = await request();
        djiDevices.message = message;
    } catch (error) {
        djiDevices.message = error.message;
    }
    document.activeElement?.blur();
    renderDjiDevices();
}

function djiDeviceUrl(element) {
    return `/api/dji/devices/${encodeURIComponent(element.closest("li").dataset.serial)}`;
}

function djiPatch(url, body) {
    return api.request(url, {
        method: "PATCH",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body),
    });
}

function saveDjiDevice(event) {
    event.preventDefault();
    const form = event.target;
    const body = {name: form.elements.name.value};
    const device = djiDevices.data.devices.find(item => item.serial === form.closest("li").dataset.serial);
    const organization = Number(form.elements.organization_id.value) || null;
    if (organization !== device.organization_id) {
        body.organization_id = organization;
    }
    djiDeviceRequest(() => djiPatch(djiDeviceUrl(form), body), "Gespeichert.");
}

function blockDjiDevice(button, blocked) {
    djiDeviceRequest(() => djiPatch(djiDeviceUrl(button), {blocked}), blocked ? "Gerät gesperrt." : "Gerät entsperrt.");
}

function deleteDjiDevice(button) {
    if (!window.confirm("Gerät entfernen? Aufzeichnungen in Einsätzen bleiben erhalten.")) {
        return;
    }
    const url = djiDeviceUrl(button);
    djiDeviceRequest(() => api.request(url, {method: "DELETE"}), "Gerät entfernt.");
}

// Ohne Verwaltungsrechte: Quellen der eigenen Wehr als Liste.
function renderDroneSourceList(sources) {
    const root = document.getElementById("drone-source-list");
    if (!root) {
        return;
    }
    root.innerHTML = sources.length
        ? `<ul class="dji-device-list">${sources.map(item => `
            <li>
                <div class="dji-device-head">
                    <strong>${escapeHTML(item.name)}</strong>
                    ${item.enabled ? "" : '<span class="org-chip is-muted">deaktiviert</span>'}
                </div>
                <small class="is-muted">${escapeHTML(
                    [item.drone_type, item.organization_name].filter(Boolean).join(" · ") || "–")}</small>
                <div data-source-history="${escapeHTML(item.id)}"></div>
            </li>`).join("")}</ul>`
        : '<p class="incident-empty">Für die eigene Wehr ist noch keine Drohne eingetragen.</p>';
    fillDroneHistory();
}

function setDjiDevicesActive(active) {
    window.clearInterval(djiDevices.timer);
    // Adresse dieses Servers in die Kurzanleitung eintragen.
    document.querySelectorAll("[data-dji-url]").forEach(element => {
        element.textContent = `${window.location.origin}/dji`;
    });
    if (!active || !document.getElementById("dji-devices")) {
        return;
    }
    if (document.getElementById("drone-source-list")) {
        api.get("/api/drones/sources")
            .then(data => renderDroneSourceList(data.sources))
            .catch(error => console.debug("Drohnen:", error));
    }
    const load = () => {
        if (document.visibilityState === "visible") {
            api.get("/api/dji/devices").then(data => {
                djiDevices.data = data;
                renderDjiDevices();
            }).catch(error => console.debug("DJI-Geräte:", error));
        }
    };
    load();
    loadDroneHistory();
    djiDevices.timer = window.setInterval(load, 5000);
}

"use strict";

// ==========================================================
// Flugbuch und Akkus (Seite „Drohnen“)
// ==========================================================
// Flüge entstehen automatisch aus den DJI-Flugdaten (Start bis Landung).
// Eigene Flüge sieht jede Person, Flüge der Wehr alle mit Einsicht in deren
// Drohnen. Admins der Wehr korrigieren den Piloten, Pilot und Admins
// tragen Notizen ein.

const flightLog = {
    data: null,
    batteries: null,
    filters: {period: "12m", pilot: "", serial: ""},
    open: null,          // Flug, dessen Bearbeitung offen ist
    pilots: {},          // Auswahl je Flug
    message: "",
    error: false,
    timer: null,
};

function formatFlightDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0) / 60);
    const hours = Math.floor(total / 60);
    const minutes = Math.round(total % 60);
    return `${hours}:${String(minutes).padStart(2, "0")}`;
}

function flightDateTime(value) {
    return new Date(value).toLocaleString("de-DE",
        {day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit"});
}

function flightLogRange() {
    const now = new Date();
    const day = date => date.toISOString().slice(0, 10);
    switch (flightLog.filters.period) {
    case "12m": {
        const since = new Date(now);
        since.setFullYear(now.getFullYear() - 1);
        return {since: day(since)};
    }
    case "year":
        return {since: `${now.getFullYear()}-01-01`};
    case "last-year":
        return {since: `${now.getFullYear() - 1}-01-01`, until: `${now.getFullYear() - 1}-12-31`};
    default:
        return {};
    }
}

function flightLogQuery() {
    const params = new URLSearchParams(flightLogRange());
    if (flightLog.filters.pilot) {
        params.set("pilot", flightLog.filters.pilot);
    }
    if (flightLog.filters.serial) {
        params.set("serial", flightLog.filters.serial);
    }
    return params.toString();
}

async function loadFlightLog() {
    try {
        flightLog.data = await api.get(`/api/flights?${flightLogQuery()}`);
    } catch (error) {
        flightLog.message = error.message;
        flightLog.error = true;
    }
    renderFlightLog();
}

async function loadBatteries() {
    try {
        flightLog.batteries = (await api.get("/api/drones/batteries")).batteries;
    } catch (error) {
        console.debug("Akkus:", error);
        flightLog.batteries = [];
    }
    renderBatteries();
    if (typeof renderDjiDevices === "function") {
        renderDjiDevices();
    }
}

function setFlightLogFilter(name, value) {
    flightLog.filters[name] = value;
    flightLog.open = null;
    loadFlightLog();
}

function flightLogOptions(entries, selected, empty) {
    return `<option value="">${empty}</option>${entries.map(([value, label]) =>
        `<option value="${escapeHTML(value)}" ${String(value) === String(selected) ? "selected" : ""}>${
            escapeHTML(label)}</option>`).join("")}`;
}

function flightLogSummaryHTML(summary) {
    const table = (title, entries, key) => entries.length > 1 ? `
        <details class="flight-log-totals">
            <summary>${title}</summary>
            <table class="flight-log-table">
                <tr><th>${key}</th><th>Flüge</th><th>Flugzeit</th><th>zuletzt</th></tr>
                ${entries.map(entry => `<tr><td>${escapeHTML(entry.name)}</td><td>${Number(entry.flights)}</td>
                    <td>${escapeHTML(formatFlightDuration(entry.seconds))} h</td>
                    <td>${escapeHTML(flightDateTime(entry.last))}</td></tr>`).join("")}
            </table>
        </details>` : "";
    return `<p class="flight-log-sum"><strong>${summary.flights === 1 ? "1 Flug" : `${Number(summary.flights)} Flüge`}</strong>
        · ${escapeHTML(formatFlightDuration(summary.seconds))} h Flugzeit</p>
        ${table("Je Pilot", summary.pilots, "Pilot")}
        ${table("Je Drohne", summary.drones, "Drohne")}`;
}

function flightIncidentHTML(incident) {
    if (!incident) {
        return '<span class="is-muted">–</span>';
    }
    return `<button class="map-unit-link" type="button" onclick="openIncident(${Number(incident.id)})">${
        escapeHTML([incident.exercise ? "Übung" : "", incident.code, incident.keyword].filter(Boolean).join(" · "))}</button>`;
}

function flightRowHTML(flight) {
    const editable = flight.can_edit || flight.can_note;
    const open = flightLog.open === flight.id;
    const battery = flight.battery_start != null ? `${flight.battery_start} → ${flight.battery_end} %` : "–";
    const row = `
        <tr class="${open ? "is-open" : ""}">
            <td>${escapeHTML(flightDateTime(flight.started_at))}</td>
            <td>${flight.open ? '<span class="org-chip is-valid">in der Luft</span>'
                : `${escapeHTML(formatFlightDuration(flight.duration_s))} h`}</td>
            <td>${escapeHTML(flight.drone_name)}</td>
            <td>${escapeHTML(flight.pilot_name || "–")}</td>
            <td>${flightIncidentHTML(flight.incident)}</td>
            <td>${flight.max_height_m != null ? `${Math.round(flight.max_height_m)} m` : "–"}</td>
            <td>${escapeHTML(battery)}</td>
            <td>${escapeHTML(flight.note || "")}
                ${editable ? `<button class="bos-button bos-button-small" type="button"
                    onclick="toggleFlightEdit(${Number(flight.id)})">${open ? "Schließen" : "Bearbeiten"}</button>` : ""}</td>
        </tr>`;
    if (!open) {
        return row;
    }
    const pilots = flightLog.pilots[flight.id];
    return row + `
        <tr class="flight-log-edit"><td colspan="8">
            <form class="dji-device-form" onsubmit="saveFlight(event, ${Number(flight.id)})">
                ${flight.can_edit ? `<label>Pilot
                    <select class="bos-input" name="pilot_user_id">
                        ${pilots ? flightLogOptions(pilots.map(entry => [entry.id, entry.name]),
                            flight.pilot_user_id ?? "", "– ohne Pilot –") : '<option value="">Wird geladen …</option>'}
                    </select></label>` : ""}
                <label>Notiz <input class="bos-input" name="note" maxlength="300" value="${escapeHTML(flight.note || "")}"></label>
                <button class="bos-button bos-button-small bos-button-green" type="submit">Speichern</button>
            </form>
            <small class="is-muted">${escapeHTML(flight.serial)}${flight.batteries.length
                ? ` · Akkus ${escapeHTML(flight.batteries.join(", "))}` : ""}${flight.max_distance_m != null
                ? ` · bis ${Math.round(flight.max_distance_m)} m entfernt` : ""} · ${Math.round(flight.path_m)} m Strecke${
                flight.updated_by ? ` · geändert von ${escapeHTML(flight.updated_by)}` : ""}</small>
        </td></tr>`;
}

function renderFlightLog() {
    const root = document.getElementById("flight-log");
    if (!root) {
        return;
    }
    if (root.contains(document.activeElement) && ["INPUT", "SELECT"].includes(document.activeElement.tagName)
        && document.activeElement.closest(".flight-log-edit")) {
        return;
    }
    const data = flightLog.data;
    if (!data) {
        root.innerHTML = flightLog.message
            ? `<p class="service-inline-status">${escapeHTML(flightLog.message)}</p>`
            : '<p class="service-inline-status">Wird geladen …</p>';
        return;
    }
    const pilots = data.summary.pilots.filter(entry => entry.key !== null).map(entry => [entry.key, entry.name]);
    const drones = data.summary.drones.map(entry => [entry.key, entry.name]);
    if (flightLog.filters.serial && !drones.some(([key]) => key === flightLog.filters.serial)) {
        drones.push([flightLog.filters.serial, flightLog.filters.serial]);
    }
    const periods = [["12m", "Letzte 12 Monate"], ["year", "Dieses Jahr"], ["last-year", "Letztes Jahr"], ["all", "Alle"]];
    root.innerHTML = `
        <div class="flight-log-filters">
            <select class="bos-input" aria-label="Zeitraum" onchange="setFlightLogFilter('period', this.value)">
                ${periods.map(([value, label]) => `<option value="${value}"
                    ${value === flightLog.filters.period ? "selected" : ""}>${label}</option>`).join("")}
            </select>
            <select class="bos-input" aria-label="Pilot" onchange="setFlightLogFilter('pilot', this.value)">
                ${flightLogOptions([["me", "Meine Flüge"], ...pilots.filter(([key]) =>
                    key !== window.currentUser?.user_id)], flightLog.filters.pilot, "Alle Piloten")}
            </select>
            <select class="bos-input" aria-label="Drohne" onchange="setFlightLogFilter('serial', this.value)">
                ${flightLogOptions(drones, flightLog.filters.serial, "Alle Drohnen")}
            </select>
            <a class="bos-button bos-button-small" href="/api/flights.csv?${escapeHTML(flightLogQuery())}" download>
                CSV herunterladen</a>
        </div>
        ${flightLog.message ? `<p class="service-inline-status ${flightLog.error ? "is-error" : ""}">${
            escapeHTML(flightLog.message)}</p>` : ""}
        ${flightLogSummaryHTML(data.summary)}
        ${data.flights.length ? `<div class="flight-log-scroll"><table class="flight-log-table">
            <tr><th>Start</th><th>Dauer</th><th>Drohne</th><th>Pilot</th><th>Einsatz</th><th>max. Höhe</th>
                <th>Akku</th><th>Notiz</th></tr>
            ${data.flights.map(flightRowHTML).join("")}
        </table></div>` : '<p class="incident-empty">Keine Flüge in diesem Zeitraum.</p>'}
        ${data.more ? `<p class="is-muted">${Number(data.more)} ältere Flüge sind in der CSV-Datei.</p>` : ""}`;
}

async function toggleFlightEdit(id) {
    flightLog.open = flightLog.open === id ? null : id;
    renderFlightLog();
    const flight = flightLog.data?.flights.find(item => item.id === id);
    if (flightLog.open && flight?.can_edit && !flightLog.pilots[id]) {
        try {
            flightLog.pilots[id] = (await api.get(`/api/flights/${id}/pilots`)).pilots;
        } catch (error) {
            flightLog.pilots[id] = [];
        }
        renderFlightLog();
    }
}

async function saveFlight(event, id) {
    event.preventDefault();
    const form = new FormData(event.target);
    const body = {note: form.get("note") ?? ""};
    if (form.has("pilot_user_id")) {
        body.pilot_user_id = form.get("pilot_user_id") ? Number(form.get("pilot_user_id")) : null;
    }
    try {
        await api.request(`/api/flights/${id}`, {
            method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
        });
        flightLog.open = null;
        flightLog.message = "Flug gespeichert.";
        flightLog.error = false;
    } catch (error) {
        flightLog.message = error.message;
        flightLog.error = true;
    }
    await loadFlightLog();
}

// ----------------------------------------------------------
// Akkus
// ----------------------------------------------------------

function batteryRowHTML(item) {
    const temperatures = item.min_temperature != null
        ? `${Math.round(item.min_temperature)} bis ${Math.round(item.max_temperature)} °C` : "–";
    return `<li class="battery-entry ${item.warnings.length ? "has-warning" : ""} ${item.retired ? "is-retired" : ""}">
        <div class="dji-device-head">
            <strong>${escapeHTML(item.serial)}</strong>
            ${item.retired ? '<span class="org-chip is-muted">ausgesondert</span>'
                : item.warnings.length ? `<span class="org-chip is-warning">${item.warnings.length === 1
                    ? "1 Hinweis" : `${item.warnings.length} Hinweise`}</span>` : '<span class="org-chip is-valid">unauffällig</span>'}
        </div>
        <small class="is-muted">${escapeHTML(item.aircraft_name)} · ${item.cycles != null ? `${Number(item.cycles)} Ladezyklen · ` : ""}
            ${Number(item.flights) === 1 ? "1 Flug" : `${Number(item.flights)} Flüge`} · ${escapeHTML(formatFlightDuration(item.flight_seconds))} h ·
            ${escapeHTML(temperatures)}${item.last_percent != null ? ` · zuletzt ${Number(item.last_percent)} %` : ""}
            · gesehen ${escapeHTML(flightDateTime(item.last_seen))}</small>
        ${item.warnings.length ? `<ul class="battery-warnings">${item.warnings.map(entry =>
            `<li>${escapeHTML(entry.text)}</li>`).join("")}</ul>` : ""}
        ${item.note ? `<p class="battery-note">${escapeHTML(item.note)}</p>` : ""}
        ${item.can_manage ? `<form class="dji-device-form" data-serial="${escapeHTML(item.serial)}" onsubmit="saveBattery(event)">
            <input class="bos-input" name="note" maxlength="300" value="${escapeHTML(item.note)}"
                placeholder="Notiz, z. B. geprüft am …" aria-label="Notiz zum Akku">
            <button class="bos-button bos-button-small bos-button-green" type="submit">Speichern</button>
            ${item.warnings.some(entry => ["hot", "cold", "deep"].includes(entry.key)) ? `<button
                class="bos-button bos-button-small" type="button" onclick="resetBattery(this)">Geprüft – Hinweise zurücksetzen</button>` : ""}
            <button class="bos-button bos-button-small" type="button" onclick="retireBattery(this, ${item.retired ? "false" : "true"})">
                ${item.retired ? "Wieder in Betrieb" : "Aussondern"}</button>
        </form>` : ""}
    </li>`;
}

function renderBatteries() {
    const root = document.getElementById("drone-batteries");
    if (!root || !flightLog.batteries) {
        return;
    }
    if (root.contains(document.activeElement) && document.activeElement.tagName === "INPUT") {
        return;
    }
    root.innerHTML = flightLog.batteries.length
        ? `<ul class="dji-device-list">${flightLog.batteries.map(batteryRowHTML).join("")}</ul>`
        : '<p class="incident-empty">Noch keine Akkus erkannt. Sie erscheinen nach dem ersten Flug, sofern die Drohne Akkudaten meldet.</p>';
}

async function batteryRequest(serial, body, message) {
    try {
        await api.request(`/api/drones/batteries/${encodeURIComponent(serial)}`, {
            method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
        });
        flightLog.message = message;
    } catch (error) {
        window.alert(error.message);
    }
    document.activeElement?.blur();
    await loadBatteries();
}

function saveBattery(event) {
    event.preventDefault();
    const form = event.target;
    batteryRequest(form.dataset.serial, {note: new FormData(form).get("note")}, "Akku gespeichert.");
}

function resetBattery(button) {
    batteryRequest(button.closest("form").dataset.serial, {reset: true}, "Hinweise zurückgesetzt.");
}

function retireBattery(button, retired) {
    batteryRequest(button.closest("form").dataset.serial, {retired}, retired ? "Akku ausgesondert." : "Akku wieder in Betrieb.");
}

// Kurzinfo je Drohne in der Geräteliste: Flüge und auffällige Akkus.
function djiFlightTotalsHTML(item) {
    if (item.kind !== "aircraft") {
        return "";
    }
    const totals = item.flights ?? {flights: 0, seconds: 0, last: ""};
    const warned = (flightLog.batteries ?? []).filter(entry =>
        entry.aircraft_serial === item.serial && entry.warnings.length && !entry.retired).length;
    return `<p class="dji-flight-totals">
        ${totals.flights ? `<button class="map-unit-link" type="button" data-serial="${escapeHTML(item.serial)}"
            onclick="showDroneFlights(this.dataset.serial)">${totals.flights === 1 ? "1 Flug" : `${Number(totals.flights)} Flüge`}
            · ${escapeHTML(formatFlightDuration(totals.seconds))} h · zuletzt ${escapeHTML(flightDateTime(totals.last))}</button>`
            : '<span class="is-muted">Noch kein Flug im Flugbuch.</span>'}
        ${warned ? `<span class="org-chip is-warning">${warned === 1 ? "1 Akku auffällig" : `${warned} Akkus auffällig`}</span>` : ""}
    </p>`;
}

function showDroneFlights(serial) {
    flightLog.filters = {period: "all", pilot: "", serial};
    loadFlightLog();
    document.getElementById("flight-log-title")?.scrollIntoView({behavior: "smooth"});
}

function setFlightLogActive(active) {
    window.clearInterval(flightLog.timer);
    if (!active || !document.getElementById("flight-log")) {
        return;
    }
    loadFlightLog();
    loadBatteries();
    // Laufende Flüge nachführen, ohne offene Eingaben zu stören.
    flightLog.timer = window.setInterval(() => {
        if (document.visibilityState === "visible" && flightLog.open === null) {
            loadFlightLog();
        }
    }, 30000);
}

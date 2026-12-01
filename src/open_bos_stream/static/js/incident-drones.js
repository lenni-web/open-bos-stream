"use strict";

// Einsatzseite: aufgezeichnete DJI-Daten (Kennzahlen und Download). Die
// Zuordnung steht in der Karte „Drohnen im Einsatz“.

function renderIncidentTelemetry(detail) {
    const incident = detail.incident;
    const summary = detail.telemetry || [];
    const base = `/api/incidents/${Number(incident.id)}`;
    const meters = value => value === null || value === undefined ? "–" : `${Math.round(value)} m`;
    if (!summary.length && !(detail.dji_drones || []).length) {
        return "";
    }
    return `
        <section class="bos-card incident-section" id="incident-sec-telemetry">
            ${incidentSectionHead("Drohnendaten (DJI)", {count: summary.length || null})}
            ${summary.length ? `<ul class="org-memberships">${summary.map(item => `
                <li><span><strong>${escapeHTML(item.name)}</strong>
                    <small class="is-muted">${item.records} Meldungen ·
                        ${escapeHTML(incidentTime(item.first, false))}–${escapeHTML(incidentTime(item.last, false))}${item.aircraft
                            ? ` · max. ${meters(item.max_elevation)} hoch, ${meters(item.max_home_distance)} entfernt` : ""}</small>
                </span></li>`).join("")}</ul>
                <div class="org-form-actions">
                    <a class="bos-button bos-button-small" href="${base}/telemetry.csv" download>Flugwerte (CSV)</a>
                    <a class="bos-button bos-button-small" href="${base}/telemetry.jsonl" download>Alle Daten (JSONL)</a>
                </div>` : '<p class="incident-empty">Noch keine Daten aufgezeichnet.</p>'}
        </section>`;
}

async function loadIncidentDrones(id) {
    try {
        incidentState.drones = {id, data: await api.get(`/api/incidents/${id}/drones`)};
    } catch (error) {
        console.debug("Drohnendaten:", error);
    }
}

async function setIncidentDrone(serial, record) {
    const url = incidentUrl(`/drones/${encodeURIComponent(serial)}`);
    const id = incidentState.openId;
    try {
        incidentState.drones = {id, data: await api.request(url, {method: record ? "POST" : "DELETE"})};
        setIncidentMessage(record ? "Drohne im Einsatz, die Aufzeichnung läuft." : "Drohne aus dem Einsatz genommen.");
    } catch (error) {
        setIncidentMessage(error.message, true);
    }
    await loadIncidentDetail(id, {quiet: true});
}

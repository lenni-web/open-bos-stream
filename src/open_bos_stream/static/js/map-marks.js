"use strict";

// ==========================================================
// Einsatzkarte: Funde, taktische Zeichen und überflogene Fläche
// ==========================================================
// Ergänzt map-incident.js. Funde und Zeichen kommen mit dem Kartenstand
// (incidentMap.data.marks), die überflogene Fläche fragt die Karte alle
// 20 Sekunden ab. Gesetzt wird über das Bedienfeld oder aus dem Livebild.

const INCIDENT_COVERAGE_POLL_MS = 20000;
const INCIDENT_COVERAGE_STORAGE = "openBosCoverageVisible";
// Erdumfang / 512 Pixel je Kachel: Meter je Pixel bei Zoom 0 am Äquator.
const MAP_METERS_PER_PIXEL_Z0 = 78271.517;

const incidentMarks = {
    markers: [],
    selected: null,
    symbol: null,          // gewähltes Zeichen beim Setzen
    draft: null,           // [lon, lat] des neuen Punkts
    origin: "web",
    snapshotSource: "",    // Livebild, von dem ein Snapshot entstehen soll
    moving: null,          // Punkt, der verschoben wird
    coverage: null,
    coverageFor: null,
    coverageTimer: null,
    coverageVisible: true,
    busy: false,
};

try {
    incidentMarks.coverageVisible = localStorage.getItem(INCIDENT_COVERAGE_STORAGE) !== "0";
} catch (error) {
    // Ohne Speicher bleibt die Ebene sichtbar.
}

function incidentMarkList() {
    return incidentMap.data?.marks ?? [];
}

function incidentMarkSignLabel(symbol) {
    return incidentMap.data?.signs?.[symbol] ?? symbol;
}

// ----------------------------------------------------------
// Darstellung
// ----------------------------------------------------------

function incidentMarkIcon(mark) {
    if (mark.kind === "sign") {
        return tacticalSignSVG(mark.symbol, 34);
    }
    return '<span class="incident-finding-pin" aria-hidden="true"><b>!</b></span>';
}

function incidentMarksRender() {
    const m = incidentMap.map;
    if (!m) {
        return;
    }
    incidentMarks.markers.forEach(marker => marker.remove());
    incidentMarks.markers = incidentMarkList().map(mark => {
        const element = document.createElement("button");
        element.type = "button";
        element.className = `incident-mark is-${mark.kind}${mark.id === incidentMarks.selected ? " is-selected" : ""}`;
        element.title = mark.title;
        element.setAttribute("aria-label", mark.title);
        element.innerHTML = `${incidentMarkIcon(mark)}
            <span class="incident-mark-label">${escapeHTML(mark.kind === "finding" ? mark.title : (mark.label || ""))}</span>`;
        element.addEventListener("click", event => {
            event.stopPropagation();
            if (!incidentMap.mode) {
                incidentMarkSelect(mark.id);
            }
        });
        return new maplibregl.Marker({element, anchor: mark.kind === "finding" ? "bottom" : "center"})
            .setLngLat([mark.longitude, mark.latitude])
            .addTo(m);
    });
    incidentMarksRenderDraft();
}

function incidentMarksRenderDraft() {
    incidentMarks.draftMarker?.remove();
    incidentMarks.draftMarker = null;
    if (!incidentMarks.draft || !incidentMap.map) {
        return;
    }
    const element = document.createElement("div");
    element.className = "incident-mark is-draft";
    element.innerHTML = incidentMap.mode === "sign"
        ? tacticalSignSVG(incidentMarks.symbol, 34)
        : '<span class="incident-finding-pin" aria-hidden="true"><b>!</b></span>';
    incidentMarks.draftMarker = new maplibregl.Marker({element, anchor: incidentMap.mode === "sign" ? "center" : "bottom"})
        .setLngLat(incidentMarks.draft)
        .addTo(incidentMap.map);
}

// Liste der Funde im Bedienfeld (antippen: hinfliegen und öffnen).
function incidentMarksSummaryHTML() {
    const findings = incidentMarkList().filter(mark => mark.kind === "finding");
    const signs = incidentMarkList().filter(mark => mark.kind === "sign");
    if (!findings.length && !signs.length) {
        return "";
    }
    return `${findings.length ? `
        <p class="incident-map-hint"><strong>${findings.length === 1 ? "1 Fund" : `${findings.length} Funde`}</strong></p>
        <ul class="map-unit-list incident-finding-list">${findings.map(mark => `
            <li><button class="map-unit-link" type="button" onclick="incidentMarkSelect(${Number(mark.id)}, true)">
                <strong>${escapeHTML(mark.title)}</strong>
                <span>${escapeHTML(new Date(mark.created_at).toLocaleTimeString("de-DE", {hour: "2-digit", minute: "2-digit"}))}
                    · ${escapeHTML(mark.origin_label)}</span></button></li>`).join("")}
        </ul>` : ""}
        ${signs.length ? `<p class="incident-map-hint">${signs.length} taktische${signs.length === 1 ? "s" : ""} Zeichen</p>` : ""}`;
}

function incidentMarkCoordinates(mark) {
    return `${Number(mark.latitude).toFixed(5)}, ${Number(mark.longitude).toFixed(5)}`;
}

// Details bzw. Bearbeiten des gewählten Punkts im Bedienfeld.
function incidentMarkHTML() {
    const mark = incidentMarkList().find(entry => entry.id === incidentMarks.selected);
    if (!mark) {
        return "";
    }
    const time = new Date(mark.created_at).toLocaleString("de-DE",
        {day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"});
    const snapshot = mark.snapshot && !incidentMap.guest
        ? `<a href="/api/incidents/${Number(incidentMap.selectedId)}/media/${encodeURIComponent(mark.snapshot)}"
            target="_blank" rel="noopener"><img class="incident-mark-snapshot" alt="Snapshot zum Fund"
            src="/api/incidents/${Number(incidentMap.selectedId)}/media/${encodeURIComponent(mark.snapshot)}"></a>` : "";
    const head = `
        <div class="incident-mark-head">${incidentMarkIcon(mark)}<strong>${escapeHTML(
            mark.kind === "sign" ? incidentMarkSignLabel(mark.symbol) : mark.title)}</strong></div>
        <small class="incident-map-hint">${escapeHTML(time)} · ${escapeHTML(mark.created_by)} ·
            ${escapeHTML(mark.origin_label)}<br>${escapeHTML(incidentMarkCoordinates(mark))}</small>
        ${snapshot}`;
    if (!incidentMap.canEdit) {
        return `<div class="incident-map-item">${head}
            ${mark.kind === "sign" && mark.label ? `<p>${escapeHTML(mark.label)}</p>` : ""}
            ${mark.note ? `<p>${escapeHTML(mark.note)}</p>` : ""}
            <button class="bos-button bos-button-small" type="button" onclick="incidentMarkSelect(null)">Schließen</button>
        </div>`;
    }
    return `<form class="incident-map-form incident-map-item" onsubmit="incidentMarkSave(event, ${Number(mark.id)})">
        ${head}
        <label>${mark.kind === "finding" ? "Bezeichnung" : "Beschriftung"}
            <input class="bos-input" name="label" maxlength="60" value="${escapeHTML(mark.label)}"></label>
        <label>Notiz <input class="bos-input" name="note" maxlength="300" value="${escapeHTML(mark.note)}"></label>
        <div class="incident-map-row">
            <button class="bos-button bos-button-small bos-button-green" type="submit">Speichern</button>
            <button class="bos-button bos-button-small" type="button" onclick="incidentMarkMove(${Number(mark.id)})">Verschieben</button>
            <button class="bos-button bos-button-small" type="button" onclick="incidentMarkSelect(null)">Schließen</button>
            <button class="bos-button bos-button-small app-logout" type="button"
                onclick="incidentMarkDelete(${Number(mark.id)})">Löschen</button>
        </div>
    </form>`;
}

function incidentMarkSelect(id, fly = false) {
    incidentMarks.selected = id;
    incidentMap.selectedItem = null;
    incidentMapRenderItems();
    incidentMap.forceRender = true;
    renderIncidentMapPanel();
    const mark = incidentMarkList().find(entry => entry.id === id);
    if (mark) {
        incidentMapPanel().open = true;
        if (fly) {
            incidentMap.map.flyTo({center: [mark.longitude, mark.latitude], zoom: Math.max(incidentMap.map.getZoom(), 17)});
        }
    }
}

// ----------------------------------------------------------
// Setzen, Bearbeiten, Löschen
// ----------------------------------------------------------

function incidentMarkStreamOptions(selected) {
    const streams = (typeof droneMap !== "undefined" ? droneMap.streams : []) ?? [];
    if (!streams.length) {
        return "";
    }
    return `<label>Snapshot
        <select class="bos-input" name="snapshot_source">
            <option value="">– kein Snapshot –</option>
            ${streams.map(item => `<option value="${escapeHTML(item.source_id)}"
                ${item.source_id === selected ? "selected" : ""}>vom Livebild ${escapeHTML(item.name)}</option>`).join("")}
        </select></label>`;
}

function incidentMarksToolsHTML() {
    const mode = incidentMap.mode;
    if (mode === "move") {
        return `<p class="incident-map-hint">Neue Stelle auf der Karte antippen.</p>
            <button class="bos-button bos-button-small" type="button" onclick="incidentMapCancel()">Abbrechen</button>`;
    }
    if (mode === "sign" && !incidentMarks.symbol) {
        return `<p class="incident-map-hint">Zeichen wählen (angelehnt an DV 102):</p>
            <div class="tactical-palette">${TACTICAL_GROUPS.map(([title, keys]) => `
                <fieldset><legend>${escapeHTML(title)}</legend>${keys.map(key => `
                    <button type="button" class="tactical-choice" data-symbol="${escapeHTML(key)}"
                        title="${escapeHTML(incidentMarkSignLabel(key))}" onclick="incidentMarkChooseSign(this.dataset.symbol)">
                        ${tacticalSignSVG(key, 30)}<span>${escapeHTML(incidentMarkSignLabel(key))}</span></button>`).join("")}
                </fieldset>`).join("")}</div>
            <button class="bos-button bos-button-small" type="button" onclick="incidentMapCancel()">Abbrechen</button>`;
    }
    if (!incidentMarks.draft) {
        return `<p class="incident-map-hint">${mode === "finding" ? "Stelle des Funds" : `Ort für „${escapeHTML(
            incidentMarkSignLabel(incidentMarks.symbol))}“`} auf der Karte antippen.</p>
            <button class="bos-button bos-button-small" type="button" onclick="incidentMapCancel()">Abbrechen</button>`;
    }
    return `<form class="incident-map-form" onsubmit="incidentMarkCreate(event)">
        <p class="incident-map-hint">${mode === "finding"
            ? (incidentMarks.origin === "live" ? "Fund aus dem Livebild – Stelle geschätzt, bei Bedarf neu antippen."
                : "Fund an dieser Stelle – bei Bedarf neu antippen.")
            : `${escapeHTML(incidentMarkSignLabel(incidentMarks.symbol))} – bei Bedarf neu antippen.`}</p>
        <label>${mode === "finding" ? "Bezeichnung" : "Beschriftung (optional)"}
            <input id="incident-mark-label" class="bos-input" name="label" maxlength="60"
                placeholder="${mode === "finding" ? "z. B. Person, Kleidungsstück, Spur" : "z. B. ELW 1"}"></label>
        <label>Notiz <input class="bos-input" name="note" maxlength="300"></label>
        ${mode === "finding" ? incidentMarkStreamOptions(incidentMarks.snapshotSource) : ""}
        <div class="incident-map-row">
            <button class="bos-button bos-button-small bos-button-green" type="submit"
                ${incidentMarks.busy ? "disabled" : ""}>${mode === "finding" ? "Fund melden" : "Zeichen setzen"}</button>
            <button class="bos-button bos-button-small" type="button" onclick="incidentMapCancel()">Abbrechen</button>
        </div>
        ${mode === "finding" ? '<small class="incident-map-hint">Alle im Einsatz erhalten eine Push-Meldung.</small>' : ""}
    </form>`;
}

function incidentMarkStart(mode, {point = null, origin = "web", source = ""} = {}) {
    incidentMapStart(mode);
    incidentMarks.symbol = null;
    incidentMarks.draft = point;
    incidentMarks.origin = origin;
    incidentMarks.snapshotSource = source;
    incidentMarks.selected = null;
    incidentMarksRenderDraft();
    incidentMap.forceRender = true;
    renderIncidentMapPanel();
    incidentMapPanel().open = true;
    if (point) {
        incidentMap.map.flyTo({center: point, zoom: Math.max(incidentMap.map.getZoom(), 17)});
        document.getElementById("incident-mark-label")?.focus();
    }
}

function incidentMarkChooseSign(symbol) {
    incidentMarks.symbol = symbol;
    incidentMap.forceRender = true;
    renderIncidentMapPanel();
}

function incidentMarksReset() {
    incidentMarks.symbol = null;
    incidentMarks.draft = null;
    incidentMarks.origin = "web";
    incidentMarks.snapshotSource = "";
    incidentMarks.moving = null;
    incidentMarksRenderDraft();
}

// Klick auf die Karte in einem der Punkt-Modi.
async function incidentMarksClick(point) {
    const mode = incidentMap.mode;
    if (mode === "move") {
        const id = incidentMarks.moving;
        incidentMapCancel(false);
        await incidentMapSend(`/marks/${id}`, "PATCH", {longitude: point[0], latitude: point[1]}, "Verschoben.");
        return;
    }
    if (mode === "sign" && !incidentMarks.symbol) {
        return;
    }
    const label = document.getElementById("incident-mark-label")?.value ?? "";
    incidentMarks.draft = point;
    incidentMarksRenderDraft();
    incidentMap.forceRender = true;
    renderIncidentMapPanel();
    const input = document.getElementById("incident-mark-label");
    if (input) {
        input.value = label;
        input.focus();
    }
}

async function incidentMarkSnapshot(sourceId) {
    try {
        const answer = await api.post(`/snapshot/sources/${encodeURIComponent(sourceId)}`);
        return answer.filename || null;
    } catch (error) {
        setIncidentMapMessage(`Snapshot nicht möglich: ${error.message}`, true);
        return null;
    }
}

async function incidentMarkCreate(event) {
    event.preventDefault();
    if (!incidentMarks.draft || incidentMarks.busy) {
        return;
    }
    const data = Object.fromEntries(new FormData(event.target));
    const kind = incidentMap.mode === "sign" ? "sign" : "finding";
    incidentMarks.busy = true;
    const snapshot = kind === "finding" && data.snapshot_source ? await incidentMarkSnapshot(data.snapshot_source) : null;
    const body = {
        kind,
        symbol: kind === "sign" ? incidentMarks.symbol : "",
        longitude: incidentMarks.draft[0],
        latitude: incidentMarks.draft[1],
        label: data.label || "",
        note: data.note || "",
        origin: incidentMarks.origin,
        snapshot,
    };
    const done = await incidentMapSend("/marks", "POST", body,
        kind === "finding" ? "Fund gemeldet." : "Zeichen gesetzt.");
    incidentMarks.busy = false;
    if (done) {
        incidentMapCancel();
    }
}

async function incidentMarkSave(event, id) {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.target));
    await incidentMapSend(`/marks/${id}`, "PATCH", {label: data.label, note: data.note}, "Gespeichert.");
}

function incidentMarkMove(id) {
    incidentMapStart("move");
    incidentMarks.moving = id;
    incidentMap.forceRender = true;
    renderIncidentMapPanel();
}

async function incidentMarkDelete(id) {
    const mark = incidentMarkList().find(entry => entry.id === id);
    if (!window.confirm(`${mark?.title ?? "Punkt"} löschen?`)) {
        return;
    }
    incidentMarks.selected = null;
    await incidentMapSend(`/marks/${id}`, "DELETE", undefined, "Gelöscht.");
}

// ----------------------------------------------------------
// Aus dem Livebild: geschätzte Bildmitte als Fund
// ----------------------------------------------------------

// Stelle, auf die die Kamera zeigt: aus Höhe, Neigung und Flugrichtung.
// Ohne Neigung oder bei fast waagerechter Kamera: die Drohne selbst.
function incidentMarkCameraPoint(state) {
    if (state?.latitude === undefined || state?.longitude === undefined) {
        return null;
    }
    const pitch = state.gimbal_pitch;
    const height = state.elevation;
    if (pitch === undefined || height === undefined || height <= 0 || pitch > -15) {
        return [state.longitude, state.latitude];
    }
    const distance = Math.min(height / Math.tan(-pitch * Math.PI / 180), 500);
    const heading = (state.heading ?? 0) * Math.PI / 180;
    const north = distance * Math.cos(heading);
    const east = distance * Math.sin(heading);
    const lat = state.latitude + north / 111320;
    const lon = state.longitude + east / (111320 * Math.cos(state.latitude * Math.PI / 180));
    return [lon, lat];
}

function incidentMarkFromLive(sourceId) {
    if (!incidentMap.canEdit) {
        return;
    }
    const drone = droneMap.drones.find(item => item.source_id === sourceId && item.state?.online);
    const point = incidentMarkCameraPoint(drone?.state);
    incidentMarkStart("finding", {point, origin: "live", source: sourceId});
    if (!point) {
        setIncidentMapMessage("Keine Position der Drohne – bitte die Stelle auf der Karte antippen.", true);
    }
}

// ----------------------------------------------------------
// Überflogene Fläche
// ----------------------------------------------------------

function incidentCoverageWidth(latitude) {
    const scale = 1 / (MAP_METERS_PER_PIXEL_Z0 * Math.cos(latitude * Math.PI / 180));
    return ["interpolate", ["exponential", 2], ["zoom"],
        0, ["*", ["get", "width_m"], scale],
        24, ["*", ["get", "width_m"], scale * 2 ** 24]];
}

function incidentCoverageLatitude() {
    const data = incidentMap.data;
    if (data?.position) {
        return data.position.latitude;
    }
    const first = incidentMarks.coverage?.strips?.features?.[0]?.geometry?.coordinates?.[0];
    return first ? first[1] : 52;
}

function incidentCoverageEnsureLayer() {
    const m = incidentMap.map;
    if (!m) {
        return;
    }
    try {
        if (!m.getSource("incident-coverage")) {
            m.addSource("incident-coverage", {type: "geojson", data: {type: "FeatureCollection", features: []}});
        }
        if (!m.getLayer("incident-coverage-line")) {
            const before = m.getLayer("incident-items-fill") ? "incident-items-fill" : undefined;
            m.addLayer({
                id: "incident-coverage-line",
                type: "line",
                source: "incident-coverage",
                layout: {"line-cap": "round", "line-join": "round",
                    visibility: incidentMarks.coverageVisible ? "visible" : "none"},
                paint: {"line-color": "#17845b", "line-opacity": 0.28,
                    "line-width": incidentCoverageWidth(incidentCoverageLatitude())},
            }, before);
        }
    } catch (error) {
        console.debug("Ebene „überflogen“ noch nicht bereit:", error);
    }
}

function incidentCoverageRender() {
    incidentCoverageEnsureLayer();
    const m = incidentMap.map;
    const data = incidentMarks.coverage?.strips ?? {type: "FeatureCollection", features: []};
    m?.getSource("incident-coverage")?.setData(data);
    if (m?.getLayer("incident-coverage-line")) {
        m.setPaintProperty("incident-coverage-line", "line-width", incidentCoverageWidth(incidentCoverageLatitude()));
        m.setLayoutProperty("incident-coverage-line", "visibility", incidentMarks.coverageVisible ? "visible" : "none");
    }
}

function incidentCoverageToggle(visible) {
    incidentMarks.coverageVisible = visible;
    try {
        localStorage.setItem(INCIDENT_COVERAGE_STORAGE, visible ? "1" : "0");
    } catch (error) {
        // Ohne Speicher gilt die Wahl nur bis zum Neuladen.
    }
    incidentCoverageRender();
}

function incidentCoveragePercent(itemId) {
    if (incidentMarks.coverageFor !== (incidentMap.data?.incident_id ?? null)) {
        return null;
    }
    const value = incidentMarks.coverage?.items?.[String(itemId)];
    return typeof value === "number" ? value : null;
}

// Zeile im Bedienfeld: Ebene ein/aus und Hinweis zur Schätzung.
function incidentCoverageHTML() {
    const strips = incidentMarks.coverage?.strips?.features?.length ?? 0;
    if (!strips || incidentMarks.coverageFor !== incidentMap.data?.incident_id) {
        return "";
    }
    return `<label class="incident-coverage-toggle">
        <input type="checkbox" ${incidentMarks.coverageVisible ? "checked" : ""}
            onchange="incidentCoverageToggle(this.checked)">
        <span>Überflogene Fläche <small>geschätzt aus Höhe und Bildwinkel ${Number(incidentMarks.coverage.fov_degrees)}°,
            Kamera senkrecht – überflogen heißt nicht abgesucht</small></span></label>`;
}

// Für den gewählten Quadranten: Anteil und Vorschlag „abgesucht“.
function incidentCoverageItemHTML(item) {
    const percent = incidentCoveragePercent(item.id);
    if (percent === null || percent <= 0) {
        return "";
    }
    const suggest = percent >= 90 && incidentMap.canEdit && !["done", "finding"].includes(item.status);
    return `<p class="incident-map-hint incident-coverage-item">≈ ${percent} % überflogen
        ${suggest ? `<button class="bos-button bos-button-small" type="button"
            onclick="incidentCoverageMarkDone(${Number(item.id)})">Als abgesucht markieren</button>` : ""}</p>`;
}

async function incidentCoverageMarkDone(itemId) {
    await incidentMapSend(`/items/${itemId}`, "PATCH", {status: "done"}, "Als abgesucht markiert.");
}

async function incidentCoveragePoll() {
    window.clearTimeout(incidentMarks.coverageTimer);
    const incidentId = incidentMap.data?.incident_id ?? null;
    if (incidentId && incidentMapVisible()) {
        try {
            const url = incidentMap.guest ? "/guest/incident-coverage" : `/api/incidents/${incidentId}/map/coverage`;
            const data = await incidentMapFetch(url);
            if (incidentId === (incidentMap.data?.incident_id ?? null)) {
                const changed = JSON.stringify(data) !== JSON.stringify(incidentMarks.coverage);
                incidentMarks.coverage = data;
                incidentMarks.coverageFor = incidentId;
                if (changed) {
                    incidentCoverageRender();
                    renderIncidentMapPanel();
                }
            }
        } catch (error) {
            console.debug("Überflogene Fläche:", error);
        }
    } else if (!incidentId && incidentMarks.coverage) {
        incidentMarks.coverage = null;
        incidentMarks.coverageFor = null;
        incidentCoverageRender();
    }
    incidentMarks.coverageTimer = window.setTimeout(incidentCoveragePoll, INCIDENT_COVERAGE_POLL_MS);
}

// Neuer Einsatz gewählt: Fläche sofort neu laden.
function incidentCoverageRefresh() {
    if (incidentMarks.coverageFor !== (incidentMap.data?.incident_id ?? null)) {
        incidentMarks.coverage = null;
        incidentCoverageRender();
        incidentCoveragePoll();
    }
}

function initIncidentMarks(mapInstance) {
    incidentCoverageEnsureLayer();
    mapInstance.on("styledata", () => {
        if (!mapInstance.getSource("incident-coverage")) {
            incidentCoverageRender();
        }
    });
    incidentCoveragePoll();
}

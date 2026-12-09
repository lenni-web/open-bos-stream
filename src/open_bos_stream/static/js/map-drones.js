"use strict";

// ==========================================================
// Drohnen und Personen auf der Karte
// ==========================================================
// Mit gewähltem Einsatz: dessen Drohnen mit Flugspur und geteilte Standorte.
// Ohne Einsatz: alle gerade sendenden Drohnen, die das Konto sehen darf, mit
// der Spur des laufenden Flugs.

const DRONE_MAP_POLL_MS = 2000;
const LOCATION_SEND_MS = 10000;

const droneMap = {
    map: null,
    incidentId: null,
    after: 0,
    tracks: {},
    flights: {},     // ohne Einsatz: Spur je Drohne samt Flugkennung
    drones: [],
    persons: [],
    markers: {},
    sharing: null,   // {incidentId, watch, timer, position}
    streams: [],     // Livebilder des gewählten Einsatzes
    video: null,     // {sourceId, player, element, timer}
    message: "",
};

function droneMapEnsureLayers() {
    const m = droneMap.map;
    try {
        if (!m.getSource("drone-tracks")) {
            m.addSource("drone-tracks", {type: "geojson", data: {type: "FeatureCollection", features: []}});
        }
        if (!m.getLayer("drone-tracks-line")) {
            m.addLayer({
                id: "drone-tracks-line",
                type: "line",
                source: "drone-tracks",
                layout: {"line-cap": "round", "line-join": "round"},
                paint: {"line-color": "#c92835", "line-width": 3, "line-opacity": 0.75},
            });
        }
    } catch (error) {
        console.debug("Drohnenebene noch nicht bereit:", error);
    }
}

function droneMapRenderTracks() {
    droneMapEnsureLayers();
    droneMap.map.getSource("drone-tracks")?.setData({
        type: "FeatureCollection",
        features: Object.values(droneMap.tracks).filter(points => points.length > 1).map(points => ({
            type: "Feature",
            properties: {},
            geometry: {type: "LineString", coordinates: points},
        })),
    });
}

function droneValues(state) {
    return [
        state.elevation !== undefined ? `${Math.round(state.elevation)} m` : "",
        state.battery !== undefined ? `Akku ${state.battery} %` : "",
    ].filter(Boolean).join(" · ");
}

// Ein Gerät meldet auch dann weiter, wenn es nichts Neues misst.
// Akkustand der Fernsteuerung, z. B. „Fernsteuerung 74 %“ (leer ohne Wert).
function controllerBattery(controller) {
    return controller?.battery != null ? `Fernsteuerung ${controller.battery} %` : "";
}

function personLabel(person) {
    const minutes = Math.floor((person.age || 0) / 60);
    return minutes ? `${person.name} · Stand vor ${minutes} min` : person.name;
}

// Setzt, verschiebt und entfernt die Marker anhand eines Schlüssels.
function droneMapRenderMarkers() {
    const wanted = new Map();
    droneMap.drones.forEach(drone => {
        const state = drone.state || {};
        if (state.online && state.latitude !== undefined) {
            wanted.set(`drone:${drone.serial}`, {
                lngLat: [state.longitude, state.latitude],
                kind: "drone",
                heading: state.heading,
                label: drone.name,
                detail: droneValues(state),
            });
        }
        if (drone.controller?.latitude != null && drone.controller?.longitude != null) {
            wanted.set(`controller:${drone.serial}`, {
                lngLat: [drone.controller.longitude, drone.controller.latitude],
                kind: "controller",
                label: `Pilot · ${drone.name}`,
                detail: controllerBattery(drone.controller),
            });
        }
    });
    droneMap.persons.forEach(person => wanted.set(`person:${person.name}`, {
        lngLat: [person.longitude, person.latitude],
        kind: "person",
        label: personLabel(person),
    }));
    Object.keys(droneMap.markers).filter(key => !wanted.has(key)).forEach(key => {
        droneMap.markers[key].remove();
        delete droneMap.markers[key];
    });
    wanted.forEach((item, key) => {
        let marker = droneMap.markers[key];
        if (!marker) {
            const element = document.createElement("div");
            element.className = `map-unit is-${item.kind}`;
            element.innerHTML = '<i aria-hidden="true"></i><span></span>';
            marker = droneMap.markers[key] = new maplibregl.Marker({element})
                .setLngLat(item.lngLat)
                .addTo(droneMap.map);
        }
        marker.setLngLat(item.lngLat);
        const element = marker.getElement();
        const icon = element.querySelector("i");
        icon.style.transform = item.kind === "drone" && item.heading !== undefined
            ? `rotate(${Number(item.heading)}deg)` : "";
        element.querySelector("span").textContent = item.detail ? `${item.label} · ${item.detail}` : item.label;
    });
}

function droneMapInfoHTML() {
    if (!droneMap.incidentId) {
        return "";
    }
    const shown = new Set();
    const streamButton = sourceId => {
        const stream = droneMap.streams.find(item => item.source_id === sourceId);
        if (!stream) {
            return "";
        }
        shown.add(sourceId);
        return `<button class="bos-button bos-button-small" type="button" data-source="${escapeHTML(sourceId)}"
            onclick="openMapVideo(this.dataset.source)">▶ Livebild</button>`;
    };
    let rows = droneMap.drones.filter(drone => drone.active).map(drone => {
        const state = drone.state || {};
        const text = [
            state.online ? [state.mode, droneValues(state)].filter(Boolean).join(" · ") || "sendet" : "keine Daten",
            controllerBattery(drone.controller),
        ].filter(Boolean).join(" · ");
        return `<li><button class="map-unit-link" type="button" data-serial="${escapeHTML(drone.serial)}"
            onclick="droneMapFocus(this.dataset.serial)"><strong>${escapeHTML(drone.name)}</strong>
            <span>${escapeHTML(text)}</span></button>${streamButton(drone.source_id)}</li>`;
    }).join("");
    // Livebilder ohne DJI-Daten (z. B. per RTMP von Hand gestartet).
    rows += droneMap.streams.filter(item => !shown.has(item.source_id)).map(item =>
        `<li><span class="map-unit-name"><strong>${escapeHTML(item.name)}</strong></span>${streamButton(item.source_id)}</li>`
    ).join("");
    const running = incidentMap.data?.status === "running" && !incidentMap.guest;
    const sharing = droneMap.sharing?.incidentId === droneMap.incidentId;
    return `
        ${rows ? `<ul class="map-unit-list">${rows}</ul>` : ""}
        ${running ? `<button class="bos-button bos-button-small ${sharing ? "bos-button-green" : ""}" type="button"
            onclick="toggleLocationSharing()" aria-pressed="${sharing}">
            ${sharing ? "● Standort wird geteilt – beenden" : "Meinen Standort teilen"}</button>
            ${sharing ? '<p class="incident-map-hint">Nur solange Open BOS offen und das Gerät entsperrt ist.</p>' : ""}` : ""}
        ${droneMap.message ? `<p class="incident-map-message is-error">${escapeHTML(droneMap.message)}</p>` : ""}`;
}

// Eigener Bereich im Bedienfeld der Einsatzkarte (nach jedem Neuaufbau).
function droneMapRenderInfo() {
    const root = document.getElementById("map-drone-info");
    if (!root) {
        return;
    }
    // Nur bei Änderungen neu aufbauen, damit Klicks nicht verloren gehen.
    const html = droneMapInfoHTML();
    if (root.dataset.html !== html) {
        root.dataset.html = html;
        root.innerHTML = html;
    }
}

// ----------------------------------------------------------
// Livebild als Fenster auf der Karte
// ----------------------------------------------------------

const MAP_VIDEO_FALLBACK_MS = 12000;

function closeMapVideo() {
    const video = droneMap.video;
    if (!video) {
        return;
    }
    droneMap.video = null;
    window.clearTimeout(video.timer);
    video.player.destroy();
    video.element.remove();
}

function openMapVideo(sourceId) {
    const stream = droneMap.streams.find(item => item.source_id === sourceId);
    const container = document.getElementById("map-container");
    if (!stream || !container) {
        return;
    }
    closeMapVideo();
    const element = document.createElement("div");
    element.className = "map-video";
    element.innerHTML = `
        <div class="map-video-head">
            <strong></strong>
            <small role="status">Verbinde …</small>
            ${incidentMap.canEdit ? `<button class="bos-button bos-button-small incident-finding-button" type="button"
                data-action="finding" title="Fund an der Stelle melden, auf die die Kamera zeigt">! Fund</button>` : ""}
            <button class="bos-button bos-button-small" type="button" data-action="large">Größer</button>
            <button class="bos-button bos-button-small" type="button" data-action="close" aria-label="Livebild schließen">✕</button>
        </div>
        <video autoplay muted playsinline controls></video>
        <div class="map-video-controls" hidden></div>`;
    element.querySelector("strong").textContent = stream.name;
    element.querySelector('[data-action="close"]').onclick = closeMapVideo;
    const finding = element.querySelector('[data-action="finding"]');
    if (finding) {
        finding.onclick = () => incidentMarkFromLive(sourceId);
    }
    element.querySelector('[data-action="large"]').onclick = event => {
        event.target.textContent = element.classList.toggle("is-large") ? "Kleiner" : "Größer";
    };
    // Klicks im Fenster nicht als Kartenklick behandeln.
    ["click", "dblclick", "mousedown", "touchstart", "wheel"].forEach(type =>
        element.addEventListener(type, event => event.stopPropagation()));
    container.appendChild(element);
    const player = new LivePlayer(element.querySelector("video"));
    const status = element.querySelector('[role="status"]');
    const video = droneMap.video = {sourceId, player, element, timer: null};
    player.onStateChanged(({state}) => {
        if (state === "playing") {
            window.clearTimeout(video.timer);
            status.textContent = player.mode === "hls" ? "Live (leicht verzögert)" : "Live";
        }
    });
    player.play(stream.viewer_path, "webrtc");
    // Manche Netze lassen WebRTC nicht durch: dann HLS über die Webadresse.
    video.timer = window.setTimeout(() => {
        if (droneMap.video === video && player.state !== "playing") {
            status.textContent = "Verbinde über HLS …";
            player.play(stream.viewer_path, "hls");
        }
    }, MAP_VIDEO_FALLBACK_MS);
    renderMapVideoControls();
}

// Qualität einer bedienbaren DJI-Drohne unter dem Livebild. Die Linse wählt
// der Pilot in Pilot 2; das Livebild folgt ihr.
function renderMapVideoControls() {
    const video = droneMap.video;
    const root = video?.element.querySelector(".map-video-controls");
    if (!root) {
        return;
    }
    const dji = droneMap.streams.find(item => item.source_id === video.sourceId)?.dji;
    root.hidden = !dji;
    if (!dji) {
        return;
    }
    const lenses = {normal: "Standard", wide: "Weitwinkel", zoom: "Zoom", thermal: "Wärmebild", ir: "Wärmebild"};
    const qualities = ["Automatisch", "Flüssig", "Standard", "HD", "Ultra-HD"];
    const html = `
        ${dji.lenses.length ? `<small class="map-video-hint">Kamera in Pilot 2 umschalten:
            ${dji.lenses.map(lens => escapeHTML(lenses[lens] ?? lens)).join(" · ")}</small>` : ""}
        <select class="bos-input" aria-label="Bildqualität">
            ${qualities.map((label, value) => `<option value="${value}"
                ${value === dji.quality ? "selected" : ""}>${label}</option>`).join("")}
        </select>
        <small role="alert">${escapeHTML(video.message || dji.message || "")}</small>`;
    if (root.dataset.html === html || document.activeElement?.closest(".map-video-controls select")) {
        return;
    }
    root.dataset.html = html;
    root.innerHTML = html;
    const base = `/api/dji/devices/${encodeURIComponent(dji.serial)}/live`;
    root.querySelector("select").onchange = event => {
        event.target.blur();
        mapVideoCommand(base, "PUT", {quality: Number(event.target.value)});
    };
}

async function mapVideoCommand(url, method, body) {
    const video = droneMap.video;
    try {
        await incidentMapFetch(url, {method, body});
        video.message = "";
    } catch (error) {
        video.message = error.message;
    }
    renderMapVideoControls();
}

function droneMapFocus(serial) {
    const state = droneMap.drones.find(drone => drone.serial === serial)?.state;
    const track = droneMap.tracks[serial];
    const center = state?.latitude !== undefined ? [state.longitude, state.latitude] : track?.[track.length - 1];
    if (center) {
        droneMap.map.flyTo({center, zoom: Math.max(droneMap.map.getZoom(), 16)});
    }
}

function droneMapReset(incidentId) {
    droneMap.incidentId = incidentId;
    droneMap.after = 0;
    droneMap.tracks = {};
    droneMap.flights = {};
    droneMap.drones = [];
    droneMap.persons = [];
    droneMap.streams = [];
    closeMapVideo();
    if (droneMap.sharing && droneMap.sharing.incidentId !== incidentId && incidentId) {
        stopLocationSharing();
    }
    droneMapRender();
}

function droneMapRender() {
    droneMapRenderTracks();
    droneMapRenderMarkers();
    droneMapRenderInfo();
}

// Neue Punkte anhängen; bei einem neuen Flug beginnt die Spur von vorn.
// Spuren kurz verstummter Drohnen bleiben gemerkt, werden aber nicht gezeigt.
function droneMapUpdateFlights(data) {
    droneMap.after = data.last;
    droneMap.tracks = {};
    data.drones.forEach(drone => {
        let known = droneMap.flights[drone.serial];
        if (known?.flight !== drone.flight) {
            known = droneMap.flights[drone.serial] = {flight: drone.flight, points: []};
        }
        known.points = known.points.concat(drone.track);
        droneMap.tracks[drone.serial] = known.points;
    });
}

async function droneMapPoll() {
    const incidentId = incidentMap.guest ? incidentMap.data?.incident_id ?? null : incidentMap.selectedId;
    if (incidentId !== droneMap.incidentId) {
        droneMapReset(incidentId);
    }
    if (incidentMapVisible()) {
        try {
            if (incidentId) {
                const url = incidentMap.guest ? "/guest/incident-positions" : `/api/incidents/${incidentId}/positions`;
                const data = await incidentMapFetch(`${url}?after=${droneMap.after}`);
                if (incidentId === droneMap.incidentId) {
                    droneMap.after = data.last;
                    data.drones.forEach(drone => {
                        droneMap.tracks[drone.serial] = (droneMap.tracks[drone.serial] || []).concat(drone.track);
                    });
                    droneMap.drones = data.drones;
                    droneMap.persons = data.persons;
                    droneMap.streams = data.streams ?? [];
                    if (droneMap.video && !droneMap.streams.some(item => item.source_id === droneMap.video.sourceId)) {
                        closeMapVideo();
                    }
                    renderMapVideoControls();
                    droneMapRender();
                }
            } else if (!incidentMap.guest) {
                const data = await incidentMapFetch(`/api/dji/live?after=${droneMap.after}`);
                if (!droneMap.incidentId) {
                    droneMapUpdateFlights(data);
                    droneMap.drones = data.drones;
                    droneMapRender();
                }
            }
        } catch (error) {
            console.debug("Positionen:", error);
        }
    }
    window.setTimeout(droneMapPoll, DRONE_MAP_POLL_MS);
}

// ----------------------------------------------------------
// Eigenen Standort teilen
// ----------------------------------------------------------

function sendLocation() {
    const sharing = droneMap.sharing;
    if (!sharing?.position) {
        return;
    }
    const {latitude, longitude, accuracy} = sharing.position;
    const age = (Date.now() - sharing.measured) / 1000;
    incidentMapFetch(`/api/incidents/${sharing.incidentId}/location`,
        {method: "PUT", body: {latitude, longitude, accuracy, age}})
        .catch(error => {
            droneMap.message = `Standort nicht gesendet: ${error.message}`;
            droneMapRenderInfo();
        });
}

function stopLocationSharing() {
    const sharing = droneMap.sharing;
    if (!sharing) {
        return;
    }
    droneMap.sharing = null;
    navigator.geolocation.clearWatch(sharing.watch);
    window.clearInterval(sharing.timer);
    incidentMapFetch(`/api/incidents/${sharing.incidentId}/location`, {method: "DELETE"})
        .catch(error => console.debug("Standort beenden:", error));
    droneMapRenderInfo();
}

function toggleLocationSharing() {
    droneMap.message = "";
    if (droneMap.sharing) {
        stopLocationSharing();
        return;
    }
    if (!navigator.geolocation) {
        droneMap.message = "Dieses Gerät stellt keinen Standort bereit.";
        droneMapRenderInfo();
        return;
    }
    const sharing = droneMap.sharing = {incidentId: droneMap.incidentId, position: null};
    sharing.watch = navigator.geolocation.watchPosition(result => {
        const first = !sharing.position;
        sharing.position = result.coords;
        sharing.measured = Date.now();
        if (first) {
            sendLocation();
        }
    }, error => {
        droneMap.message = error.code === error.PERMISSION_DENIED
            ? "Standortzugriff wurde im Browser abgelehnt." : "Standort derzeit nicht verfügbar.";
        if (error.code === error.PERMISSION_DENIED) {
            stopLocationSharing();
        }
        droneMapRenderInfo();
    }, {enableHighAccuracy: true, maximumAge: 5000});
    sharing.timer = window.setInterval(sendLocation, LOCATION_SEND_MS);
    droneMapRenderInfo();
}

// ----------------------------------------------------------
// In Pilot 2 gezeichnete Elemente (nur lesen)
// ----------------------------------------------------------

const PILOT_DRAWN_POLL_MS = 5000;
const PILOT_DRAWN_LAYERS = ["pilot-drawn-fill", "pilot-drawn-line", "pilot-drawn-point"];

const pilotDrawn = {data: null, text: "", visible: true, control: false};

function pilotDrawnEnsureLayers() {
    const m = droneMap.map;
    try {
        if (!m.getSource("pilot-drawn")) {
            m.addSource("pilot-drawn", {type: "geojson", data: pilotDrawn.data ?? {type: "FeatureCollection", features: []}});
        }
        const visibility = pilotDrawn.visible ? "visible" : "none";
        const layers = [
            {id: "pilot-drawn-fill", type: "fill", filter: ["==", ["geometry-type"], "Polygon"],
                paint: {"fill-color": ["get", "color"], "fill-opacity": 0.2}},
            {id: "pilot-drawn-line", type: "line", filter: ["!=", ["geometry-type"], "Point"],
                paint: {"line-color": ["get", "color"], "line-width": 3}},
            // Größer und dunkel umrandet: Hydranten sind kleine rote Punkte mit weißem Rand.
            {id: "pilot-drawn-point", type: "circle", filter: ["==", ["geometry-type"], "Point"],
                paint: {"circle-radius": 8, "circle-color": ["get", "color"],
                    "circle-stroke-width": 3, "circle-stroke-color": "#0b0f14"}},
        ];
        layers.forEach(layer => {
            if (!m.getLayer(layer.id)) {
                m.addLayer({...layer, source: "pilot-drawn", layout: {visibility}});
            }
        });
    } catch (error) {
        console.debug("Pilot-Ebene noch nicht bereit:", error);
    }
}

// Eintrag unter „Kartenebenen“, sobald das Konto Zeichnungen abrufen darf.
function pilotDrawnControl() {
    const list = document.getElementById("map-layer-list");
    if (pilotDrawn.control || !list) {
        return;
    }
    pilotDrawn.control = true;
    const group = document.createElement("div");
    group.className = "map-layer-group";
    group.innerHTML = `
        <label>
            <input id="layer-group-pilot-drawn" type="checkbox" checked>
            <span>Von den Fernsteuerungen<small>In DJI Pilot 2 gezeichnete Punkte, Linien und Flächen</small></span>
        </label>`;
    list.appendChild(group);
    group.querySelector("input").addEventListener("change", event => {
        pilotDrawn.visible = event.target.checked;
        PILOT_DRAWN_LAYERS.forEach(id => {
            if (droneMap.map.getLayer(id)) {
                droneMap.map.setLayoutProperty(id, "visibility", pilotDrawn.visible ? "visible" : "none");
            }
        });
    });
}

function pilotDrawnPopup(event) {
    if (typeof incidentMapDrawing === "function" && incidentMapDrawing()) {
        return;
    }
    const feature = event.features?.[0];
    if (!feature) {
        return;
    }
    const {id, name, user_name: userName, updated} = feature.properties;
    const editable = incidentMap.selectedId && incidentMap.canEdit;
    let takeOver = "";
    if (editable && feature.geometry.type === "Polygon") {
        takeOver = `<br><button class="bos-button bos-button-small" type="button" data-element="${escapeHTML(id)}"
            onclick="pilotDrawnTakeOver(this.dataset.element)">Als Quadrant übernehmen</button>`;
    } else if (editable && feature.geometry.type === "Point") {
        takeOver = `<br><button class="bos-button bos-button-small" type="button" data-element="${escapeHTML(id)}"
            onclick="pilotDrawnTakeOverPoint(this.dataset.element)">Als Fund übernehmen</button>`;
    }
    const time = updated ? new Date(Number(updated)).toLocaleString("de-DE", {
        day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit"}) : "";
    new maplibregl.Popup({maxWidth: "260px"})
        .setLngLat(event.lngLat)
        .setHTML(`<strong>${escapeHTML(name || "Ohne Namen")}</strong><br>
            <small>Fernsteuerung${userName ? ` · ${escapeHTML(userName)}` : ""}${time ? ` · ${escapeHTML(time)}` : ""}</small>
            ${takeOver}`)
        .addTo(droneMap.map);
}

// Flächen aus Pilot 2, die zum gewählten Einsatz gehören dürften: seit
// Einsatzbeginn gezeichnet und nicht weiter als 10 km vom Einsatz entfernt.
const PILOT_DRAWN_RADIUS_M = 10000;

function pilotDrawnDistance([lon1, lat1], [lon2, lat2]) {
    const radians = Math.PI / 180;
    const x = (lon2 - lon1) * radians * Math.cos((lat1 + lat2) / 2 * radians);
    const y = (lat2 - lat1) * radians;
    return Math.hypot(x, y) * 6371008.8;
}

function pilotDrawnAreas() {
    const data = incidentMap.data;
    if (!data || !pilotDrawn.data) {
        return [];
    }
    const since = data.created_at ? Date.parse(data.created_at) : 0;
    const anchors = data.position ? [[data.position.longitude, data.position.latitude]]
        : (data.items ?? []).map(item => item.geometry.coordinates[0][0]);
    return pilotDrawn.data.features.filter(feature => {
        if (feature.geometry?.type !== "Polygon") {
            return false;
        }
        if (since && Number(feature.properties.created) < since) {
            return false;
        }
        const ring = feature.geometry.coordinates[0];
        return !anchors.length || anchors.some(anchor => pilotDrawnDistance(anchor, ring[0]) <= PILOT_DRAWN_RADIUS_M);
    }).map(feature => ({
        id: feature.properties.id,
        name: feature.properties.name || "Ohne Namen",
        unit: feature.properties.user_name,
        area: searchAreaM2(feature.geometry.coordinates[0].slice(0, -1)),
    }));
}

// Eigene Zeile im Bedienfeld: Flächen aus Pilot 2 zählen nicht zu den
// Quadranten, bis jemand sie übernimmt.
function pilotDrawnRenderInfo() {
    const root = document.getElementById("map-pilot-info");
    if (!root) {
        return;
    }
    const areas = pilotDrawnAreas();
    const editable = incidentMap.canEdit && !incidentMap.guest;
    const total = areas.reduce((sum, item) => sum + item.area, 0);
    const html = areas.length ? `
        <p class="incident-map-hint"><strong>Von den Fernsteuerungen:</strong>
            ${areas.length} ${areas.length === 1 ? "Fläche" : "Flächen"} · ${escapeHTML(formatSearchArea(total))}
            – nicht eingerechnet</p>
        <ul class="map-unit-list">${areas.map(item => `
            <li><span class="map-unit-name"><strong>${escapeHTML(item.name)}</strong>
                <span>${escapeHTML([item.unit, formatSearchArea(item.area)].filter(Boolean).join(" · "))}</span></span>
                ${editable ? `<button class="bos-button bos-button-small" type="button"
                    data-element="${escapeHTML(item.id)}" onclick="pilotDrawnTakeOver(this.dataset.element)">
                    Als Quadrant übernehmen</button>` : ""}</li>`).join("")}
        </ul>` : "";
    if (root.dataset.html !== html) {
        root.dataset.html = html;
        root.innerHTML = html;
    }
}

async function pilotDrawnTakeOver(elementId) {
    const incidentId = incidentMap.selectedId;
    if (!incidentId) {
        return;
    }
    document.querySelectorAll(".maplibregl-popup").forEach(popup => popup.remove());
    try {
        const state = await incidentMapFetch(
            `/api/incidents/${incidentId}/map/items/from-pilot/${encodeURIComponent(elementId)}`, {method: "POST"});
        if (pilotDrawn.data) {
            pilotDrawn.data = {...pilotDrawn.data,
                features: pilotDrawn.data.features.filter(feature => feature.properties.id !== elementId)};
            pilotDrawn.text = JSON.stringify(pilotDrawn.data);
            droneMap.map.getSource("pilot-drawn")?.setData(pilotDrawn.data);
        }
        applyIncidentMapState(state);
        setIncidentMapMessage("Fläche als Quadrant übernommen.");
    } catch (error) {
        setIncidentMapMessage(error.message, true);
    }
}

async function pilotDrawnTakeOverPoint(elementId) {
    const incidentId = incidentMap.selectedId;
    if (!incidentId) {
        return;
    }
    document.querySelectorAll(".maplibregl-popup").forEach(popup => popup.remove());
    try {
        const state = await incidentMapFetch(
            `/api/incidents/${incidentId}/map/marks/from-pilot/${encodeURIComponent(elementId)}`,
            {method: "POST", body: {kind: "finding"}});
        if (pilotDrawn.data) {
            pilotDrawn.data = {...pilotDrawn.data,
                features: pilotDrawn.data.features.filter(feature => feature.properties.id !== elementId)};
            pilotDrawn.text = JSON.stringify(pilotDrawn.data);
            droneMap.map.getSource("pilot-drawn")?.setData(pilotDrawn.data);
        }
        applyIncidentMapState({...state, changed: true});
        setIncidentMapMessage("Punkt als Fund übernommen.");
    } catch (error) {
        setIncidentMapMessage(error.message, true);
    }
}

async function pilotDrawnPoll() {
    if (incidentMapVisible()) {
        try {
            const data = await incidentMapFetch("/api/pilot-elements");
            pilotDrawnControl();
            const text = JSON.stringify(data);
            if (text !== pilotDrawn.text) {
                pilotDrawn.text = text;
                pilotDrawn.data = data;
                pilotDrawnEnsureLayers();
                droneMap.map.getSource("pilot-drawn")?.setData(data);
                pilotDrawnRenderInfo();
            }
        } catch (error) {
            console.debug("Pilot-Zeichnungen:", error);
        }
    }
    window.setTimeout(pilotDrawnPoll, PILOT_DRAWN_POLL_MS);
}

function initPilotDrawn(mapInstance) {
    PILOT_DRAWN_LAYERS.forEach(id => {
        mapInstance.on("click", id, pilotDrawnPopup);
        mapInstance.on("mouseenter", id, () => { mapInstance.getCanvas().style.cursor = "pointer"; });
        mapInstance.on("mouseleave", id, () => { mapInstance.getCanvas().style.cursor = ""; });
    });
    pilotDrawnPoll();
}

function initDroneMap(mapInstance) {
    droneMap.map = mapInstance;
    droneMapEnsureLayers();
    mapInstance.on("styledata", () => {
        if (!mapInstance.getSource("drone-tracks")) {
            droneMapRenderTracks();
        }
        if (pilotDrawn.data && !mapInstance.getSource("pilot-drawn")) {
            pilotDrawnEnsureLayers();
        }
    });
    droneMapPoll();
    // Gastlinks sehen keine Zeichnungen aus Pilot 2.
    if (!incidentMap.guest) {
        initPilotDrawn(mapInstance);
    }
}

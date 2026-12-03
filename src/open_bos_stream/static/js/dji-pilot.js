"use strict";

// Seite für DJI Pilot 2: anmelden, Lizenz prüfen, MQTT-Modul laden.
// window.djiBridge gibt es nur in der Webansicht von Pilot 2. Antworten sind
// Text mit JSON: {code: 0 = Erfolg, message, data}.

const djiStatus = document.getElementById("dji-status");
const djiForm = document.getElementById("dji-login");
const djiRetry = document.getElementById("dji-retry");

function djiLog(text) {
    const entry = document.createElement("li");
    entry.textContent = `${new Date().toLocaleTimeString("de-DE")} ${text}`;
    document.getElementById("dji-log").appendChild(entry);
}

function djiShow(text, error = false) {
    djiStatus.textContent = text;
    djiStatus.classList.toggle("is-error", error);
    djiLog(text);
}

// Ruft eine Funktion der Bridge auf; Zugangsdaten werden nie protokolliert.
function djiCall(name, ...args) {
    const raw = window.djiBridge[name](...args);
    let result = raw;
    try {
        result = JSON.parse(raw);
    } catch (error) {
        // Manche Funktionen liefern reinen Text.
    }
    if (result && typeof result === "object" && "code" in result && result.code !== 0) {
        throw new Error(`${name}: ${result.message || result.code}`);
    }
    djiLog(`${name}: in Ordnung`);
    return result && typeof result === "object" && "data" in result ? result.data : result;
}

// Pilot 2 nimmt je nach Version nicht jede Adressform an. Die Seite probiert
// die vom Server genannten Adressen durch und merkt sich die funktionierende.
const DJI_ADDRESS_KEY = "openBosDjiAddress";
// Der Aufbau kann über Mobilfunk dauern; danach wird weiter nachgefragt.
const DJI_CHECK_MS = [3000, 7000, 12000, 20000, 30000, 45000, 60000];

const djiLink = {addresses: [], index: 0, attempt: 0, connected: false, live: false, map: false};

function djiRemember(value) {
    try {
        if (value === undefined) {
            return localStorage.getItem(DJI_ADDRESS_KEY);
        }
        localStorage.setItem(DJI_ADDRESS_KEY, value);
    } catch (error) {
        // Ohne Speicher beginnt die Seite wieder bei der ersten Adresse.
    }
    return null;
}

function djiConnected() {
    if (!djiLink.connected) {
        djiLink.connected = true;
        djiRemember(djiLink.addresses[djiLink.index]);
        djiShow("Verbunden. Die Drohne meldet ihre Daten an den Server.");
        djiStatus.classList.remove("is-error");
        djiLoadLiveshare();
        djiLoadMap().catch(error => {
            djiLink.map = false;
            djiLog(`Karte: ${error.message}`);
        });
    }
}

// Karte: Module "api" und "ws", danach "map" (Quadranten) und "tsa" (andere
// Drohnen und Standorte). Fehler hier lassen Datenübertragung und Livebild
// unberührt.
let djiMapUser = "";
let djiMapLoaded = false;

function djiUnloadMap() {
    djiMapLoaded = false;
    ["tsa", "map", "ws", "api"].forEach(name => {
        try {
            window.djiBridge.platformUnloadComponent(name);
        } catch (error) {
            djiLog(error.message);
        }
    });
}

function djiLoadMapModule() {
    if (djiMapLoaded) {
        return;
    }
    djiMapLoaded = true;
    try {
        djiCall("platformLoadComponent", "map", JSON.stringify({
            userName: djiMapUser,
            elementPreName: djiMapUser,
        }));
        djiShow("Verbunden. Die Quadranten laufender Einsätze erscheinen auf der Karte.");
    } catch (error) {
        djiMapLoaded = false;
        djiLog(`Karte: ${error.message}`);
        return;
    }
    // Eigener Versuch: Ohne dieses Modul bleiben die Quadranten sichtbar.
    try {
        djiCall("platformLoadComponent", "tsa", "{}");
    } catch (error) {
        djiLog(`Lagebild: ${error.message}`);
    }
}

window.openBosDjiSocket = value => {
    djiLog(`WebSocket: ${JSON.stringify(value)}`);
    if (value === true || value === "true") {
        djiLoadMapModule();
    }
};

async function djiLoadMap() {
    if (djiLink.map) {
        return;
    }
    djiLink.map = true;
    const serial = String(djiCall("platformGetRemoteControllerSN"));
    const response = await fetch("/api/dji/pilot-token", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({serial}),
    });
    const access = await response.json();
    if (!response.ok) {
        throw new Error(typeof access.detail === "string" ? access.detail : `Fehler ${response.status}`);
    }
    djiMapUser = access.user_name;
    // Von früher geladene Module trügen noch den alten Token.
    djiUnloadMap();
    djiCall("platformLoadComponent", "api", JSON.stringify({
        host: window.location.origin,
        token: access.token,
    }));
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    djiCall("platformLoadComponent", "ws", JSON.stringify({
        host: `${scheme}://${window.location.host}/pilot/ws`,
        token: access.token,
        connectCallback: "openBosDjiSocket",
    }));
    // Falls die Rückmeldung ausbleibt, den Zustand selbst erfragen.
    [3000, 10000, 20000].forEach(delay => window.setTimeout(() => {
        if (djiMapLoaded) {
            return;
        }
        try {
            window.openBosDjiSocket(djiCall("wsGetConnectState"));
        } catch (error) {
            djiLog(error.message);
        }
    }, delay));
}

// Ohne dieses Modul meldet Pilot 2 keine Kameras und nimmt keine
// Livebild-Befehle an. "video-demand-aux-manual": Der Server startet und
// stoppt, der Pilot kann es zusätzlich in Pilot 2 selbst.
// Typ laut DJI-Beispiel (Cloud-API-Demo-Web): 1 Agora, 2 RTMP, 3 RTSP, 4 GB28181.
const DJI_LIVE_RTMP = 2;
const DJI_LIVE_CHECK_MS = 30000;
const djiLive = document.getElementById("dji-live");
let djiLiveUrl = null;
let djiLiveTimer = null;

function djiLoadLiveshare() {
    if (djiLink.live) {
        return;
    }
    djiLink.live = true;
    try {
        djiCall("platformLoadComponent", "liveshare", JSON.stringify({
            videoPublishType: "video-demand-aux-manual",
            statusCallback: "openBosDjiLiveStatus",
        }));
    } catch (error) {
        djiLink.live = false;
        djiLog(error.message);
        return;
    }
    djiLiveUrl = null;
    djiPrepareLive();
}

// Empfangsadresse der Drohne an Pilot 2 geben, damit der Pilot das Livebild
// dort starten kann. Sie enthält den Sende-Schlüssel: nie anzeigen oder
// protokollieren. Wechselt die Drohne, holt die Seite die neue Adresse.
async function djiPrepareLive() {
    window.clearTimeout(djiLiveTimer);
    djiLiveTimer = window.setTimeout(djiPrepareLive, DJI_LIVE_CHECK_MS);
    try {
        const serial = String(djiCall("platformGetRemoteControllerSN"));
        const response = await fetch("/api/dji/pilot-live", {
            method: "POST",
            credentials: "same-origin",
            cache: "no-store",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({serial}),
        });
        const live = await response.json();
        if (!response.ok) {
            throw new Error(typeof live.detail === "string" ? live.detail : `Fehler ${response.status}`);
        }
        if (live.url && live.url !== djiLiveUrl) {
            djiCall("liveshareSetConfig", DJI_LIVE_RTMP, JSON.stringify({url: live.url}));
            djiLiveUrl = live.url;
        }
        djiLive.hidden = false;
        djiLive.textContent = live.url
            ? `Livebild von „${live.drone}“ lässt sich auch in Pilot 2 starten.`
            : `Livebild in Pilot 2: ${live.message}`;
    } catch (error) {
        djiLog(`Livebild: ${error.message}`);
    }
}

// Inhalt nicht protokollieren: Er kann die Empfangsadresse enthalten.
window.openBosDjiLiveStatus = () => {};

// Konto dieser Fernsteuerung (an ihrer Seriennummer, nicht am Benutzer).
async function djiCredentials(config) {
    if (!config.mqtt.per_device) {
        return config.mqtt;
    }
    const serial = String(djiCall("platformGetRemoteControllerSN"));
    const response = await fetch("/api/dji/pilot-account", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({serial}),
    });
    const account = await response.json();
    if (!response.ok) {
        throw new Error(typeof account.detail === "string" ? account.detail : `Fehler ${response.status}`);
    }
    djiLog(`Eigenes Konto für Fernsteuerung ${serial} eingerichtet`);
    return account;
}

// Wird von Pilot aufgerufen, auch schon vor dem Ende des Verbindungsaufbaus.
window.openBosDjiConnect = value => {
    djiLog(`Rückmeldung von Pilot: ${JSON.stringify(value)}`);
    if (value === true || value === "true") {
        djiConnected();
    }
};

// Den Zustand selbst erfragen, statt der ersten Rückmeldung zu glauben.
function djiCheck(attempt, last) {
    if (attempt !== djiLink.attempt || djiLink.connected) {
        return;
    }
    let state = false;
    try {
        state = djiCall("thingGetConnectState");
    } catch (error) {
        djiLog(error.message);
    }
    djiLog(`Zustand laut Pilot: ${JSON.stringify(state)}`);
    if (state === true || state === "true") {
        djiConnected();
    } else if (last) {
        if (djiLink.index + 1 < djiLink.addresses.length) {
            djiLink.index += 1;
            djiOpenLink().catch(error => djiShow(error.message, true));
        } else {
            djiShow("Noch keine Verbindung zum Server. Bitte das Verbindungsprotokoll an die Administration geben.", true);
        }
    }
}

async function djiConfig() {
    const response = await fetch("/api/dji/pilot-config", {cache: "no-store", credentials: "same-origin"});
    if (response.status === 401) {
        djiForm.hidden = false;
        djiShow("Bitte mit dem eigenen Konto anmelden.");
        return null;
    }
    const config = await response.json();
    if (!response.ok) {
        throw new Error(config.detail || `Fehler ${response.status}`);
    }
    djiForm.hidden = true;
    return config;
}

async function djiOpenLink() {
    const config = await djiConfig();
    if (!config) {
        return;
    }
    const account = await djiCredentials(config);
    if (account.unit_name) {
        // Name der Wehr statt des Kontonamens in der Cloud-Anzeige von Pilot 2.
        djiCall("platformSetInformation", config.platform_name, account.unit_name, "Open BOS Drohnen");
    }
    djiLink.live = false;
    djiLink.map = false;
    // Immer entladen: Pilot 2 behält das Modul auch über Seitenaufrufe hinweg
    // und übernähme sonst das neue Passwort nicht. Ist keins geladen, reicht
    // ein Eintrag im Protokoll.
    try {
        window.djiBridge.platformUnloadComponent("thing");
    } catch (error) {
        djiLog(`Vorheriges Verbindungsmodul: ${error.message}`);
    }
    const attempt = ++djiLink.attempt;
    const host = djiLink.addresses[djiLink.index];
    djiLink.connected = false;
    djiStatus.classList.remove("is-error");
    djiShow(`Verbindung zu ${host} wird aufgebaut …`);
    djiCall("platformLoadComponent", "thing", JSON.stringify({
        host,
        username: account.username,
        password: account.password,
        connectCallback: "openBosDjiConnect",
    }));
    djiRetry.hidden = false;
    DJI_CHECK_MS.forEach((delay, index) => window.setTimeout(
        () => djiCheck(attempt, index === DJI_CHECK_MS.length - 1), delay));
}

async function djiConnect() {
    djiRetry.hidden = true;
    const config = await djiConfig();
    if (!config) {
        return;
    }
    if (!window.djiBridge) {
        djiShow("Diese Seite bitte in DJI Pilot 2 unter „Cloud-Dienste“ öffnen.", true);
        return;
    }
    djiCall("platformVerifyLicense", config.app_id, config.app_key, config.license);
    djiCall("platformSetWorkspaceId", config.workspace_id);
    djiCall("platformSetInformation", config.platform_name, config.workspace_name, "Open BOS Drohnen");
    djiLink.addresses = config.mqtt.hosts;
    djiLink.index = Math.max(0, djiLink.addresses.indexOf(djiRemember()));
    await djiOpenLink();
}

function djiStart() {
    djiConnect().catch(error => {
        djiShow(error.message, true);
        djiRetry.hidden = false;
    });
}

djiForm.addEventListener("submit", async event => {
    event.preventDefault();
    try {
        const response = await fetch("/auth/login", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                username: document.getElementById("dji-username").value,
                password: document.getElementById("dji-password").value,
            }),
        });
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(typeof payload.detail === "string" ? payload.detail : "Anmeldung fehlgeschlagen.");
        }
        document.getElementById("dji-password").value = "";
        djiStart();
    } catch (error) {
        djiShow(error.message, true);
    }
});

djiRetry.addEventListener("click", () => {
    djiStart();
});

djiStart();

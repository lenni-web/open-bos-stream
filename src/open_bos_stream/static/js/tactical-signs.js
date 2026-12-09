"use strict";

// ==========================================================
// Taktische Zeichen (angelehnt an DV 102, vereinfacht)
// ==========================================================
// Eigene, vereinfachte Zeichnungen nach dem Aufbau der DV 102: Grundzeichen
// (Form), Fachsymbol (Inhalt), Farbe der Organisation und Größenzeichen.
// Maßgeblich bleibt die Vorschrift. Die Schlüssel stehen auch in
// incidents/marks.py (TACTICAL_SIGNS); dort kommt die Bezeichnung her.

const TACTICAL_COLORS = {
    feuerwehr: {fill: "#d7141a", ink: "#ffffff"},
    thw: {fill: "#003399", ink: "#ffffff"},
    rettung: {fill: "#ffffff", ink: "#d7141a"},
    polizei: {fill: "#1b7a3a", ink: "#ffffff"},
    gefahr: {fill: "#ffffff", ink: "#d7141a"},
    person: {fill: "#ffffff", ink: "#111111"},
    stelle: {fill: "#ffffff", ink: "#d7141a"},
};

const TACTICAL_GROUPS = [
    ["Führung und Einheiten", ["einsatzleitung", "drohnentrupp", "trupp", "gruppe", "zug", "fahrzeug",
        "thw", "rettungsdienst", "polizei"]],
    ["Stellen und Räume", ["startplatz", "bereitstellungsraum", "sammelplatz", "hubschrauber", "wasser",
        "absperrung"]],
    ["Gefahren und Schäden", ["gefahr", "gefahr_strom", "gefahr_gas", "gefahr_einsturz", "gefahr_wasser",
        "brand"]],
    ["Personen", ["person_vermisst", "person_gefunden", "person_verletzt"]],
];

function tacticalText(text, color, y = 24, size = 11) {
    return `<text x="20" y="${y}" text-anchor="middle" font-family="Arial, sans-serif" font-weight="700"
        font-size="${size}" fill="${color}">${text}</text>`;
}

// Größenzeichen über dem Grundzeichen: Punkte bzw. Striche.
function tacticalSize(kind, color) {
    const dots = {trupp: 1, gruppe: 3}[kind];
    if (dots) {
        const start = 20 - (dots - 1) * 3;
        return Array.from({length: dots}, (_, index) =>
            `<circle cx="${start + index * 6}" cy="4" r="2" fill="${color}"/>`).join("");
    }
    if (kind === "zug") {
        return `<line x1="20" y1="1" x2="20" y2="7" stroke="${color}" stroke-width="2"/>`;
    }
    return "";
}

// Grundzeichen „taktische Einheit“: Rechteck im Querformat.
function tacticalUnit(colors, inner, size = "") {
    return `${tacticalSize(size, "#111111")}
        <rect x="3" y="9" width="34" height="24" fill="${colors.fill}" stroke="#111111" stroke-width="1.5"/>
        ${inner}`;
}

const TACTICAL_SIGN_DRAW = {
    // Führungsstelle: Einheit mit Fahne
    einsatzleitung: () => `
        <line x1="4" y1="33" x2="4" y2="2" stroke="#111111" stroke-width="1.5"/>
        <path d="M4 2 L16 5 L4 8 Z" fill="${TACTICAL_COLORS.feuerwehr.fill}" stroke="#111111" stroke-width="1"/>
        <rect x="4" y="12" width="33" height="21" fill="#ffd200" stroke="#111111" stroke-width="1.5"/>
        ${tacticalText("EL", "#111111", 27, 11)}`,
    drohnentrupp: () => tacticalUnit(TACTICAL_COLORS.feuerwehr, `
        <g stroke="#ffffff" stroke-width="1.6" fill="none">
            <line x1="13" y1="16" x2="27" y2="26"/><line x1="27" y1="16" x2="13" y2="26"/>
            <circle cx="13" cy="16" r="3"/><circle cx="27" cy="16" r="3"/>
            <circle cx="13" cy="26" r="3"/><circle cx="27" cy="26" r="3"/>
        </g>`, "trupp"),
    trupp: () => tacticalUnit(TACTICAL_COLORS.feuerwehr, tacticalText("Tr", "#ffffff", 26), "trupp"),
    gruppe: () => tacticalUnit(TACTICAL_COLORS.feuerwehr, tacticalText("Gr", "#ffffff", 26), "gruppe"),
    zug: () => tacticalUnit(TACTICAL_COLORS.feuerwehr, tacticalText("Zug", "#ffffff", 26), "zug"),
    // Fahrzeug: Rechteck mit Rädern
    fahrzeug: () => `
        <rect x="3" y="8" width="34" height="20" fill="${TACTICAL_COLORS.feuerwehr.fill}" stroke="#111111" stroke-width="1.5"/>
        <circle cx="11" cy="32" r="4" fill="#ffffff" stroke="#111111" stroke-width="1.5"/>
        <circle cx="29" cy="32" r="4" fill="#ffffff" stroke="#111111" stroke-width="1.5"/>
        ${tacticalText("FW", "#ffffff", 22)}`,
    thw: () => tacticalUnit(TACTICAL_COLORS.thw, tacticalText("THW", "#ffffff", 25, 10)),
    rettungsdienst: () => tacticalUnit(TACTICAL_COLORS.rettung, tacticalText("RD", TACTICAL_COLORS.rettung.ink, 26)),
    polizei: () => tacticalUnit(TACTICAL_COLORS.polizei, tacticalText("POL", "#ffffff", 25, 10)),
    // Stellen: Kreis
    startplatz: () => `
        <circle cx="20" cy="20" r="16" fill="#ffffff" stroke="${TACTICAL_COLORS.stelle.ink}" stroke-width="2.5"/>
        <g stroke="#111111" stroke-width="1.4" fill="none">
            <line x1="14" y1="16" x2="26" y2="24"/><line x1="26" y1="16" x2="14" y2="24"/>
            <circle cx="14" cy="16" r="2.5"/><circle cx="26" cy="16" r="2.5"/>
            <circle cx="14" cy="24" r="2.5"/><circle cx="26" cy="24" r="2.5"/>
        </g>`,
    bereitstellungsraum: () => `
        <rect x="3" y="7" width="34" height="26" fill="#ffffff" stroke="${TACTICAL_COLORS.stelle.ink}"
            stroke-width="2.5" stroke-dasharray="4 2"/>
        ${tacticalText("B", TACTICAL_COLORS.stelle.ink, 25, 13)}`,
    sammelplatz: () => `
        <circle cx="20" cy="20" r="16" fill="#ffffff" stroke="${TACTICAL_COLORS.stelle.ink}" stroke-width="2.5"/>
        ${tacticalText("S", TACTICAL_COLORS.stelle.ink, 25, 14)}`,
    hubschrauber: () => `
        <circle cx="20" cy="20" r="16" fill="#ffffff" stroke="${TACTICAL_COLORS.stelle.ink}" stroke-width="2.5"/>
        ${tacticalText("H", "#111111", 25, 15)}`,
    wasser: () => `
        <circle cx="20" cy="20" r="16" fill="#1f6fd1" stroke="#111111" stroke-width="1.5"/>
        ${tacticalText("W", "#ffffff", 25, 14)}`,
    absperrung: () => `
        <rect x="2" y="15" width="36" height="10" fill="#ffffff" stroke="${TACTICAL_COLORS.stelle.ink}" stroke-width="1.5"/>
        <path d="M6 15 L11 25 M14 15 L19 25 M22 15 L27 25 M30 15 L35 25"
            stroke="${TACTICAL_COLORS.stelle.ink}" stroke-width="3"/>`,
    // Gefahren: Dreieck
    gefahr: () => tacticalHazard(tacticalText("!", "#111111", 30, 16)),
    gefahr_strom: () => tacticalHazard(
        '<path d="M22 14 L15 26 L20 26 L17 34 L26 21 L21 21 Z" fill="#111111"/>'),
    gefahr_gas: () => tacticalHazard(tacticalText("Gas", "#111111", 30, 9)),
    gefahr_einsturz: () => tacticalHazard(
        '<path d="M13 32 L16 22 L20 26 L24 18 L27 32 Z" fill="#111111"/>'),
    gefahr_wasser: () => tacticalHazard(
        '<path d="M11 27 q3 -3 6 0 t6 0 t6 0 M11 31 q3 -3 6 0 t6 0 t6 0" stroke="#1f6fd1" stroke-width="2" fill="none"/>'),
    brand: () => `
        <rect x="3" y="3" width="34" height="34" rx="4" fill="#ffffff" stroke="${TACTICAL_COLORS.gefahr.ink}" stroke-width="2.5"/>
        <path d="M20 8 C26 15 29 20 27 26 C25 32 15 32 13 26 C11 20 16 18 17 13 C19 17 20 18 20 8 Z"
            fill="${TACTICAL_COLORS.gefahr.ink}"/>`,
    // Personen
    person_vermisst: () => tacticalPerson("#111111", tacticalText("?", "#d7141a", 37, 12)),
    person_gefunden: () => tacticalPerson("#17845b",
        '<path d="M27 32 L30 35 L36 28" stroke="#17845b" stroke-width="3" fill="none"/>'),
    person_verletzt: () => tacticalPerson("#111111",
        '<path d="M29 25 h4 v4 h4 v4 h-4 v4 h-4 v-4 h-4 v-4 h4 Z" fill="#d7141a" stroke="#ffffff" stroke-width="0.8"/>'),
};

function tacticalHazard(inner) {
    return `<path d="M20 3 L38 35 L2 35 Z" fill="#ffffff" stroke="${TACTICAL_COLORS.gefahr.ink}" stroke-width="2.5"
        stroke-linejoin="round"/>${inner}`;
}

function tacticalPerson(color, extra) {
    return `<circle cx="20" cy="20" r="17" fill="#ffffff" stroke="${color}" stroke-width="2"/>
        <circle cx="20" cy="12" r="4" fill="${color}"/>
        <path d="M12 30 C12 21 28 21 28 30 Z" fill="${color}"/>${extra}`;
}

// Zeichen als SVG-Text; unbekannte Schlüssel als neutrales Zeichen.
function tacticalSignSVG(key, size = 36) {
    const draw = TACTICAL_SIGN_DRAW[key] ?? (() => tacticalHazard(tacticalText("?", "#111111", 30, 14)));
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="${size}" height="${size}"
        aria-hidden="true" focusable="false">${draw()}</svg>`;
}

function tacticalSignKeys() {
    return TACTICAL_GROUPS.flatMap(([, keys]) => keys);
}

// ==========================================================
// Systemseite: Verlauf von CPU und Arbeitsspeicher (letzte Stunde)
// ==========================================================

const LOAD_CHART_WIDTH = 240;
const LOAD_CHART_HEIGHT = 48;
const LOAD_CHART_REFRESH_MS = 10000;
// Gleiche Schwellen wie die Auslastungswarnung (system/load.py).
const LOAD_CHART_LIMITS = {
    cpu: { warning: 80, critical: 93 },
    ram: { warning: 85, critical: 93 },
};

let loadChartTimer = null;

function loadChartLevel(key, value) {
    const limits = LOAD_CHART_LIMITS[key];
    if (!limits || !Number.isFinite(value)) {
        return "ok";
    }
    if (value >= limits.critical) {
        return "critical";
    }
    return value >= limits.warning ? "warning" : "ok";
}

function loadChartPaths(points, start, window, maxGap) {
    // Lücken (z. B. Neustart) unterbrechen die Linie statt sie zu überbrücken.
    const segments = [];
    let current = [];
    let previousAt = null;
    points.forEach(([at, value]) => {
        if (previousAt !== null && at - previousAt > maxGap && current.length) {
            segments.push(current);
            current = [];
        }
        const x = Math.max(0, Math.min(1, (at - start) / window)) * LOAD_CHART_WIDTH;
        const clamped = Math.max(0, Math.min(100, value));
        const y = LOAD_CHART_HEIGHT - (clamped / 100) * (LOAD_CHART_HEIGHT - 2) - 1;
        current.push([x.toFixed(1), y.toFixed(1)]);
        previousAt = at;
    });
    if (current.length) {
        segments.push(current);
    }
    const line = segments
        .map(segment => segment.map(([x, y], index) => `${index ? "L" : "M"}${x} ${y}`).join(" "))
        .join(" ");
    const area = segments
        .filter(segment => segment.length > 1)
        .map(segment => {
            const first = segment[0][0];
            const last = segment[segment.length - 1][0];
            const body = segment.map(([x, y]) => `L${x} ${y}`).join(" ");
            return `M${first} ${LOAD_CHART_HEIGHT} ${body} L${last} ${LOAD_CHART_HEIGHT} Z`;
        })
        .join(" ");
    return { line, area };
}

function renderLoadChart(figure, history, column) {
    const key = figure.dataset.loadChart;
    const points = history.samples.map(sample => [sample[0], sample[column]]);
    const start = history.now - history.window;
    const { line, area } = loadChartPaths(
        points,
        start,
        history.window,
        history.interval * 3,
    );
    figure.querySelector(".load-chart-line").setAttribute("d", line);
    figure.querySelector(".load-chart-area").setAttribute("d", area);

    const values = points.map(point => point[1]);
    const peak = values.length ? Math.max(...values) : null;
    const latest = values.length ? values[values.length - 1] : null;
    figure.dataset.level = loadChartLevel(key, latest);
    const peakLabel = figure.querySelector("[data-load-chart-peak]");
    if (peakLabel) {
        peakLabel.textContent = peak === null
            ? "Noch keine Werte"
            : "Spitze " + String(Math.round(peak)) + " %";
    }
}

async function refreshLoadCharts() {
    const figures = document.querySelectorAll("[data-load-chart]");
    if (!figures.length) {
        return;
    }
    try {
        const history = await api.loadHistory();
        figures.forEach(figure => {
            const column = figure.dataset.loadChart === "ram" ? 2 : 1;
            renderLoadChart(figure, history, column);
        });
    } catch (err) {
        console.error("Auslastungsverlauf:", err);
    }
}

function systemPageVisible() {
    const page = document.getElementById("page-system");
    return Boolean(page && page.classList.contains("active") && !document.hidden);
}

function updateLoadChartTimer() {
    if (systemPageVisible()) {
        if (loadChartTimer === null) {
            refreshLoadCharts();
            loadChartTimer = window.setInterval(refreshLoadCharts, LOAD_CHART_REFRESH_MS);
        }
    } else if (loadChartTimer !== null) {
        window.clearInterval(loadChartTimer);
        loadChartTimer = null;
    }
}

document.addEventListener("visibilitychange", updateLoadChartTimer);
document.addEventListener("DOMContentLoaded", () => {
    const page = document.getElementById("page-system");
    if (!page) {
        return;
    }
    // Seitenwechsel setzen die Klasse „active“; darauf reagieren.
    new MutationObserver(updateLoadChartTimer).observe(page, {
        attributes: true,
        attributeFilter: ["class"],
    });
    updateLoadChartTimer();
});

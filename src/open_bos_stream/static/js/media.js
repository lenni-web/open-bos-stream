let activeMediaEntry = null;
let activeMediaName = null;

function formatFileSize(bytes) {

    if (bytes < 1024) {

        return bytes + " B";

    }

    if (bytes < 1024 * 1024) {

        return (bytes / 1024).toFixed(1) + " kB";

    }

    if (bytes < 1024 * 1024 * 1024) {

        return (bytes / 1024 / 1024).toFixed(1) + " MB";

    }

    return (bytes / 1024 / 1024 / 1024).toFixed(1) + " GB";

}

// Das Datum steht in der Gruppenüberschrift, in der Zeile reicht die Uhrzeit.
function formatMediaTime(timestamp) {

    return new Date(timestamp * 1000).toLocaleTimeString(
        "de-DE",
        {
            hour: "2-digit",
            minute: "2-digit",
        }
    );

}

function setActiveMediaEntry(entry) {

    if (activeMediaEntry) {

        activeMediaEntry.classList.remove(
            "library-entry-active"
        );

    }

    activeMediaEntry = entry;

    if (activeMediaEntry) {

        activeMediaEntry.classList.add(
            "library-entry-active"
        );

        activeMediaName =
            activeMediaEntry.dataset.filename ??
            null;

    }

}

// Knöpfe tragen Aktion und Dateinamen als data-Attribute; ein gemeinsamer
// Klick-Handler (bindMediaActions) führt sie aus. Dateinamen landen damit
// nie in onclick-Code und werden in HTML immer maskiert.
function createMediaButton(icon, title, action, file) {

    return `
        <button
            class="library-button"
            type="button"
            title="${escapeHTML(title)}"
            data-media-action="${escapeHTML(action)}"
            data-media-name="${escapeHTML(file.name)}"
            data-media-type="${escapeHTML(file.type)}">

            ${icon}

        </button>
    `;

}

const MEDIA_ACTIONS = {
    play: (name, type, button) => {
        setActiveMediaEntry(button.closest(".library-entry"));
        playRecording(name);
    },
    show: (name, type, button) => {
        setActiveMediaEntry(button.closest(".library-entry"));
        showSnapshot(name);
    },
    download: (name, type) => (type === "recording" ? downloadRecording(name) : downloadSnapshot(name)),
    delete: (name, type) => (type === "recording" ? deleteRecording(name) : deleteSnapshot(name)),
    protect: (name, type, button) => toggleMediaProtection(type, name, button.dataset.mediaProtect === "true"),
};

function bindMediaActions(container) {
    if (!container || container.dataset.mediaActionsBound) {
        return;
    }
    container.dataset.mediaActionsBound = "true";
    container.addEventListener("click", event => {
        const button = event.target.closest("[data-media-action]");
        if (!button || !container.contains(button)) {
            return;
        }
        event.stopPropagation();
        const action = MEDIA_ACTIONS[button.dataset.mediaAction];
        if (action) {
            action(button.dataset.mediaName, button.dataset.mediaType, button);
        }
    });
}

function mediaGroup(timestamp) {

    const date = new Date(timestamp * 1000);

    const today = new Date();

    const yesterday = new Date();

    yesterday.setDate(today.getDate() - 1);

    if (date.toDateString() === today.toDateString()) {

        return "Heute";

    }

    if (date.toDateString() === yesterday.toDateString()) {

        return "Gestern";

    }

    return date.toLocaleDateString("de-DE");

}

function mediaProtectedBadge(file) {

    return file.protected
        ? '<span class="media-protected-badge" title="Wird nicht automatisch gelöscht">🔒 Behalten</span>'
        : "";

}

function mediaTitle(file) {

    const type = file.type === "recording"
        ? '<span class="media-recording" role="img" aria-label="Aufnahme">🎬</span>'
        : '<span class="media-snapshot" role="img" aria-label="Snapshot">📸</span>';

    return `
        ${type}
        <span class="library-time">${formatMediaTime(file.modified)}</span>
        <span class="library-source">${escapeHTML(file.source_name || "Ohne Drohne")}</span>
    `;

}

function renderMediaLibrary(containerId, files, actions) {

    const container =
        document.getElementById(containerId);

    if (!container) {
        return;
    }

    if (files.length === 0) {

        container.innerHTML = `
            <div class="library-entry">
                Keine passenden Aufnahmen gefunden.
            </div>
        `;

        return;

    }

    container.innerHTML = "";
    bindMediaActions(container);

    let currentGroup = "";

    files.forEach(file => {

        const group =
            mediaGroup(file.modified);

        if (group !== currentGroup) {

            currentGroup = group;

            const heading =
                document.createElement("div");

            heading.className =
                "library-group";

            heading.textContent =
                group;

            container.appendChild(heading);

        }

        const row =
            document.createElement("div");

        row.addEventListener("click", () => {

            setActiveMediaEntry(row);

        });

        row.className =
            "library-entry";
        row.dataset.filename = file.name;

        if (file.name === activeMediaName) {
            row.classList.add(
                "library-entry-active"
            );
            activeMediaEntry = row;
        }

        row.innerHTML = `
            <div class="library-row">

                <div class="library-meta" title="${escapeHTML(file.name)}">

                    <div class="library-title">
                        ${mediaTitle(file)}
                    </div>

                    <div class="library-info">
                        ${file.type === "recording" ? "Aufnahme" : "Snapshot"}
                        · ${formatFileSize(file.size)}
                        ${mediaProtectedBadge(file)}
                    </div>

                </div>

                <div class="library-actions">

                    ${actions(file, row)}

                </div>

            </div>
        `;

        container.appendChild(row);

    });

}

function showVideo(title, src) {

    const video =
        document.getElementById("media-video");

    const image =
        document.getElementById("media-image");

    const placeholder =
        document.getElementById("media-placeholder");

    const heading =
        document.getElementById("media-title");

    if (!video) {
        return;
    }

    heading.textContent = title;

    if (image) {
        image.style.display = "none";
    }

    if (placeholder) {
        placeholder.style.display = "flex";
        placeholder.innerHTML = `
            <span class="empty-state-icon" aria-hidden="true">…</span>
            <strong>Video wird geladen</strong>
        `;
    }

    video.style.display = "none";
    video.setAttribute(
        "aria-label",
        title
    );

    video.dataset.originalSrc = src;
    video.dataset.compatibilityAttempted = "false";
    video.src = src;

    video.load();

    video.play().catch(error => {

        if (["AbortError", "NotAllowedError"].includes(error.name)) {
            return;
        }

        console.error(
            "Medienwiedergabe:",
            error
        );

        if (error.name === "NotSupportedError") {
            tryCompatibleMediaPlayback(video);
        }

    });

}

function showMediaPlaybackError(video) {
    video.style.display = "none";
    const placeholder = document.getElementById("media-placeholder");
    if (placeholder) {
        placeholder.style.display = "flex";
        placeholder.innerHTML = `
            <span class="empty-state-icon" aria-hidden="true">!</span>
            <strong>Video kann nicht wiedergegeben werden</strong>
            <span>
                Die Datei ist nicht verfügbar, beschädigt oder konnte nicht
                in ein browserkompatibles Format umgewandelt werden.
            </span>
        `;
    }
}

function tryCompatibleMediaPlayback(video) {
    const original = video.dataset.originalSrc ?? "";
    if (
        !original.startsWith("/recording/play/")
    ) {
        showMediaPlaybackError(video);
        return;
    }
    if (video.dataset.compatibilityAttempted === "true") {
        // Ein verspätetes Fehler-/Promise-Ereignis der Originalquelle darf
        // den gerade gestarteten Kompatibilitätsstream nicht überdecken.
        if (!video.error) {
            return;
        }
        showMediaPlaybackError(video);
        return;
    }
    video.dataset.compatibilityAttempted = "true";
    video.style.display = "none";
    const placeholder = document.getElementById("media-placeholder");
    if (placeholder) {
        placeholder.style.display = "flex";
        placeholder.innerHTML = `
            <span class="empty-state-icon" aria-hidden="true">…</span>
            <strong>Video wird vorbereitet</strong>
            <span>
                Die browserkompatible Wiedergabedatei wird geladen. Kurz nach
                langen Aufnahmen kann dies einen Moment dauern.
            </span>
        `;
    }
    const filename = original.slice("/recording/play/".length);
    video.src = `/recording/play-compatible/${filename}`;
    video.load();
    video.play().catch(error => {
        if (!["AbortError", "NotAllowedError"].includes(error.name)) {
            console.error("Kompatible Medienwiedergabe:", error);
        }
    });
}

function bindMediaVideoErrors() {
    const video = document.getElementById("media-video");
    if (!video || video.dataset.errorBound) {
        return;
    }
    video.dataset.errorBound = "true";
    video.addEventListener("error", () => tryCompatibleMediaPlayback(video));
    // Manche Browser spielen bei H.265 nur den Ton und melden keinen Fehler.
    video.addEventListener("loadedmetadata", () => {
        const src = video.getAttribute("src") ?? "";
        if (src.startsWith("/recording/play/") && video.videoWidth === 0) {
            tryCompatibleMediaPlayback(video);
        }
    });
    video.addEventListener("canplay", () => {
        video.style.display = "block";
        const placeholder = document.getElementById("media-placeholder");
        if (placeholder) {
            placeholder.style.display = "none";
        }
    });
}

function showImage(title, src) {

    const video =
        document.getElementById("media-video");

    const image =
        document.getElementById("media-image");

    const placeholder =
        document.getElementById("media-placeholder");

    const heading =
        document.getElementById("media-title");

    if (!image) {
        return;
    }

    if (video) {

        video.pause();

        video.removeAttribute("src");

        video.load();

        video.style.display = "none";

    }

    heading.textContent = title;

    image.src = src;
    image.alt = title;

    image.style.display = "block";

    if (placeholder) {
        placeholder.style.display = "none";
    }

}

function resetMediaPlaceholder() {
    const placeholder =
        document.getElementById(
            "media-placeholder"
        );

    if (!placeholder) {
        return;
    }

    placeholder.innerHTML = `
        <span class="empty-state-icon" aria-hidden="true">▧</span>
        <strong>Keine Vorschau geöffnet</strong>
        <span>
            Wähle links eine Aufnahme oder einen Snapshot aus.
        </span>
    `;
    placeholder.style.display = "flex";
}

function stopMediaPreview() {
    const video =
        document.getElementById(
            "media-video"
        );
    const image =
        document.getElementById(
            "media-image"
        );
    const heading =
        document.getElementById(
            "media-title"
        );

    if (video) {
        video.pause();
        video.removeAttribute("src");
        video.load();
        video.style.display = "none";
    }

    if (image) {
        image.removeAttribute("src");
        image.alt = "";
        image.style.display = "none";
    }

    if (heading) {
        heading.textContent =
            "Medium auswählen";
    }

    activeMediaName = null;
    setActiveMediaEntry(null);
    resetMediaPlaceholder();
}

function bindMediaPreviewErrors() {
    const image =
        document.getElementById(
            "media-image"
        );

    if (!image || image.dataset.errorBound) {
        return;
    }

    image.dataset.errorBound = "true";
    image.addEventListener(
        "error",
        () => {
            image.style.display = "none";

            const placeholder =
                document.getElementById(
                    "media-placeholder"
                );

            if (placeholder) {
                placeholder.style.display = "flex";
                placeholder.innerHTML = `
                    <span class="empty-state-icon" aria-hidden="true">!</span>
                    <strong>Bild kann nicht geladen werden</strong>
                    <span>
                        Die Datei ist nicht mehr verfügbar oder beschädigt.
                    </span>
                `;
            }
        }
    );
}

bindMediaPreviewErrors();
bindMediaVideoErrors();

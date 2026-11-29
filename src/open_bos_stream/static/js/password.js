// ==========================================================
// Passwort anfordern oder über den Link aus der E-Mail setzen
// ==========================================================

(() => {
    const byId = id => document.getElementById(id);
    const requestForm = byId("password-request-form");
    const setForm = byId("password-set-form");

    function status(text, isError = false) {
        const element = byId("password-status");
        element.textContent = text;
        element.classList.toggle("is-error", isError);
    }

    async function post(url, body) {
        const response = await fetch(url, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(body),
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(typeof payload.detail === "string"
                ? payload.detail
                : "Das hat nicht geklappt. Bitte die Eingaben prüfen.");
        }
        return payload;
    }

    async function submit(form, action) {
        const button = form.querySelector("button");
        button.disabled = true;
        status("");
        try {
            await action();
        } catch (error) {
            status(error.message, true);
        } finally {
            button.disabled = false;
        }
    }

    // Das Token aus der Adresse nehmen, damit es nicht im Verlauf bleibt.
    const token = new URLSearchParams(location.hash.slice(1)).get("token");
    if (token) {
        history.replaceState(null, "", location.pathname);
    }

    async function openLink() {
        requestForm.hidden = true;
        byId("password-title").textContent = "Passwort festlegen";
        byId("password-description").textContent = "Link wird geprüft …";
        try {
            const link = await post("/auth/password/check", {token});
            byId("password-title").textContent = link.purpose === "invite"
                ? "Willkommen"
                : "Neues Passwort";
            byId("password-description").textContent =
                "Lege das Passwort für dein Konto fest.";
            byId("password-username").value = link.username;
            setForm.hidden = false;
            byId("password-new").focus();
        } catch (error) {
            byId("password-description").textContent =
                "Fordere unter „Passwort vergessen“ einen neuen Link an.";
            status(error.message, true);
        }
    }

    requestForm.addEventListener("submit", event => {
        event.preventDefault();
        submit(requestForm, async () => {
            const result = await post("/auth/password/forgot", {
                username: byId("password-identifier").value,
            });
            requestForm.hidden = true;
            status(result.message);
        });
    });

    setForm.addEventListener("submit", event => {
        event.preventDefault();
        submit(setForm, async () => {
            const password = byId("password-new").value;
            if (password !== byId("password-repeat").value) {
                throw new Error("Die Passwörter stimmen nicht überein.");
            }
            await post("/auth/password/set", {token, password});
            setForm.hidden = true;
            byId("password-description").textContent =
                "Du kannst dich jetzt mit dem neuen Passwort anmelden.";
            status("Passwort gespeichert.");
        });
    });

    if (token) {
        openLink();
    }
})();

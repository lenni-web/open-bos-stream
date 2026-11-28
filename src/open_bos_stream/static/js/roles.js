// ==========================================================
// Rollenverwaltung (nur Superadmin): je Rolle eine Stufe pro
// Modul und einzelne Häkchen. Die Regeln liegen auf dem Server.
// ==========================================================

const roleAdmin = {
    data: null,
    // Schlüssel der geöffneten Rolle, "new" für eine neue.
    open: null,
    // Vorbelegung beim Kopieren.
    draft: null,
};

function roleElement() {
    return document.getElementById("role-management");
}

function roleStatus(message, kind = "") {
    const element = document.getElementById("role-status");
    if (element) {
        element.textContent = message;
        element.dataset.state = kind;
    }
}

async function loadRoles() {
    if (!roleElement()) {
        return;
    }
    try {
        roleAdmin.data = await api.get("/api/org/roles");
        renderRoles();
    } catch (error) {
        roleStatus(`Rollen konnten nicht geladen werden: ${error.message}`, "error");
    }
}

// Kurzfassung der Rechte für die Liste.
function roleSummary(role) {
    const parts = roleAdmin.data.modules
        .filter(module => role.permissions[module.key])
        .map(module => {
            const level = module.levels.find(item => item.level === role.permissions[module.key]);
            return `${module.label}: ${level?.label ?? "?"}`;
        });
    for (const flag of roleAdmin.data.flags) {
        if (role.permissions[flag.key]) {
            parts.push(flag.label);
        }
    }
    return parts.join(" · ") || "keine Rechte";
}

function roleModuleField(module, value) {
    // „Kein Zugriff“ und die Stufen, die es in diesem Modul gibt.
    const current = module.levels.find(item => item.level === value);
    return `
        <label class="form-field">
            <span>${escapeHTML(module.label)}</span>
            <select class="bos-input" data-module="${escapeHTML(module.key)}"
                onchange="describeRoleLevel(this)">
                <option value="0" data-hint="">Kein Zugriff</option>
                ${module.levels.map(item => `
                    <option value="${item.level}" data-hint="${escapeHTML(item.hint)}"
                        ${item.level === value ? "selected" : ""}>${escapeHTML(item.label)}</option>`).join("")}
            </select>
            <small>${escapeHTML(current?.hint ?? "")}</small>
        </label>`;
}

// Jede Stufe enthält die darunter; angezeigt wird, was dazukommt.
function describeRoleLevel(select) {
    select.parentElement.querySelector("small").textContent =
        select.selectedOptions[0]?.dataset.hint ?? "";
}

function renderRoleForm(role) {
    const kinds = Object.entries(roleAdmin.data.organization_kinds).map(([value, label]) => `
        <option value="${value}" ${value === role.organization_kind ? "selected" : ""}>
            nur ${escapeHTML(label)}</option>`).join("");
    const key = role.key ?? "";
    return `
        <form class="role-form" data-role-key="${escapeHTML(key)}" onsubmit="saveRole(event)">
            <div class="form-grid">
                <label class="form-field">
                    <span>Name</span>
                    <input class="bos-input" name="name" required minlength="2" maxlength="60"
                        value="${escapeHTML(role.name ?? "")}">
                </label>
                <label class="form-field">
                    <span>Vergebbar in</span>
                    <select class="bos-input" name="organization_kind">
                        <option value="">allen Organisationen</option>
                        ${kinds}
                    </select>
                </label>
                ${roleAdmin.data.modules.map(module =>
                    roleModuleField(module, role.permissions[module.key] ?? 0)).join("")}
            </div>
            ${roleAdmin.data.flags.map(flag => `
                <label class="switch-row">
                    <input type="checkbox" data-flag="${escapeHTML(flag.key)}"
                        ${role.permissions[flag.key] ? "checked" : ""}>
                    <span><strong>${escapeHTML(flag.label)}</strong><small>${escapeHTML(flag.hint)}</small></span>
                </label>`).join("")}
            <div class="settings-inline-actions">
                <button class="bos-button bos-button-small bos-button-green" type="submit">
                    ${key ? "Rolle speichern" : "Rolle anlegen"}
                </button>
                ${key ? `
                <button class="bos-button bos-button-small" type="button"
                    onclick="copyRole('${escapeHTML(key)}')">Als Vorlage kopieren</button>` : ""}
                ${key && !role.builtin ? `
                <button class="bos-button bos-button-small app-logout" type="button"
                    onclick="deleteRole('${escapeHTML(key)}')">Rolle löschen</button>` : ""}
                <button class="bos-button bos-button-small" type="button"
                    onclick="toggleRole(null)">Abbrechen</button>
            </div>
        </form>`;
}

function renderRoles() {
    const element = roleElement();
    if (!element || !roleAdmin.data) {
        return;
    }
    element.innerHTML = `
        <ul class="role-list">
            ${roleAdmin.data.roles.map(role => `
                <li>
                    <button class="role-row" type="button" aria-expanded="${roleAdmin.open === role.key}"
                        onclick="toggleRole('${escapeHTML(role.key)}')">
                        <strong>${escapeHTML(role.name)}</strong>
                        <small>${role.accounts} Konto(en)${role.builtin ? " · mitgeliefert" : ""}</small>
                        <span>${escapeHTML(roleSummary(role))}</span>
                    </button>
                    ${roleAdmin.open === role.key ? renderRoleForm(role) : ""}
                </li>`).join("")}
        </ul>
        ${roleAdmin.open === "new"
            ? renderRoleForm(roleAdmin.draft ?? {permissions: {}})
            : `<button class="bos-button bos-button-small" type="button"
                onclick="toggleRole('new')">＋ Neue Rolle</button>`}`;
}

function toggleRole(key) {
    roleAdmin.open = roleAdmin.open === key ? null : key;
    roleAdmin.draft = null;
    roleStatus("");
    renderRoles();
}

function copyRole(key) {
    const source = roleAdmin.data.roles.find(role => role.key === key);
    roleAdmin.open = "new";
    roleAdmin.draft = {
        name: `${source.name} (Kopie)`,
        organization_kind: source.organization_kind,
        permissions: {...source.permissions},
    };
    renderRoles();
    roleElement().querySelector('.role-form [name="name"]')?.focus();
}

function rolePayload(form) {
    const permissions = {};
    for (const select of form.querySelectorAll("[data-module]")) {
        if (Number(select.value)) {
            permissions[select.dataset.module] = Number(select.value);
        }
    }
    for (const input of form.querySelectorAll("[data-flag]")) {
        if (input.checked) {
            permissions[input.dataset.flag] = 1;
        }
    }
    return {
        name: form.elements.name.value.trim(),
        organization_kind: form.elements.organization_kind.value || null,
        permissions,
    };
}

async function roleAction(action, message) {
    try {
        roleAdmin.data = await action();
        roleAdmin.open = null;
        roleAdmin.draft = null;
        renderRoles();
        roleStatus(message, "ok");
        // Benutzerliste und Auswahlfelder mit den neuen Rollen füllen.
        orgState.meta = null;
        await loadOrganizationManagement();
    } catch (error) {
        roleStatus(error.message, "error");
    }
}

function saveRole(event) {
    event.preventDefault();
    const form = event.target;
    const key = form.dataset.roleKey;
    const payload = rolePayload(form);
    roleAction(
        () => key ? api.patch(`/api/org/roles/${key}`, payload) : api.post("/api/org/roles", payload),
        "Rolle gespeichert. Die Rechte gelten sofort."
    );
}

function deleteRole(key) {
    const role = roleAdmin.data.roles.find(item => item.key === key);
    if (!window.confirm(`Rolle „${role.name}“ endgültig löschen?`)) {
        return;
    }
    roleAction(() => api.delete(`/api/org/roles/${key}`), "Rolle gelöscht.");
}

document.addEventListener("DOMContentLoaded", loadRoles);

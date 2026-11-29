// ==========================================================
// Superadmins: Ansicht eines Kontos oder einer Rolle simulieren.
// Die Sperre für Änderungen liegt auf dem Server.
// ==========================================================

let simulationTargets = null;

async function stopSimulation() {
    await fetch("/auth/simulation", {method: "DELETE"});
    window.location.reload();
}

async function startSimulation(payload) {
    const message = document.getElementById("simulation-message");
    try {
        await api.request("/auth/simulation", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload),
        });
    } catch (error) {
        message.textContent = error.message;
        return;
    }
    window.location.assign("/");
}

function fillSimulationSelect(select, entries) {
    select.replaceChildren(...entries.map(([value, label]) => new Option(label, value)));
}

function fillSimulationOrganizations(form) {
    const role = simulationTargets.roles.find(item => item.key === form.role.value);
    fillSimulationSelect(form.organization_id, simulationTargets.organizations
        .filter(item => !role?.kind || item.kind === role.kind)
        .map(item => [item.id, item.name]));
}

async function loadSimulationTargets() {
    const userForm = document.getElementById("simulation-user-form");
    const roleForm = document.getElementById("simulation-role-form");
    simulationTargets = await api.request("/auth/simulation");
    fillSimulationSelect(userForm.user_id, simulationTargets.users
        .map(item => [item.id, `${item.display_name} (${item.username})`]));
    fillSimulationSelect(roleForm.role, simulationTargets.roles.map(item => [item.key, item.name]));
    fillSimulationOrganizations(roleForm);
}

document.addEventListener("DOMContentLoaded", () => {
    const banner = document.getElementById("simulation-banner");
    if (banner) {
        // Nach Ablauf neu laden, damit die Seite wieder die eigene ist.
        const left = Number(banner.dataset.until) * 1000 - Date.now();
        window.setTimeout(() => window.location.reload(), Math.max(left, 0) + 2000);
    }

    const userForm = document.getElementById("simulation-user-form");
    if (!userForm) {
        return;
    }
    const roleForm = document.getElementById("simulation-role-form");
    userForm.addEventListener("submit", event => {
        event.preventDefault();
        startSimulation({user_id: Number(userForm.user_id.value)});
    });
    roleForm.addEventListener("submit", event => {
        event.preventDefault();
        startSimulation({
            role: roleForm.role.value,
            organization_id: Number(roleForm.organization_id.value),
        });
    });
    roleForm.role.addEventListener("change", () => fillSimulationOrganizations(roleForm));
    // Beim Öffnen der Seite laden, damit neue Konten und Rollen dabei sind.
    document.getElementById("nav-users")?.addEventListener("click", loadSimulationTargets);
    loadSimulationTargets().catch(error => {
        document.getElementById("simulation-message").textContent = error.message;
    });
});

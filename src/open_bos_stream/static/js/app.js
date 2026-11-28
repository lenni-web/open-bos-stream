window.addEventListener("load", async () => {

    // Die Uhr darf nicht von Netzwerk-, Stream- oder Hardwareabfragen
    // abhängen. Sie startet deshalb vor allen asynchronen Initialisierungen.
    updateClock();

    setInterval(
        updateClock,
        1000
    );

    // ------------------------------------------------------
    // UI-Zustand wiederherstellen
    // ------------------------------------------------------

    restorePage();
    restoreCards();

    // ------------------------------------------------------
    // Initiale Aktualisierung
    // ------------------------------------------------------

    await refreshDashboard();

    const can = window.currentPermissions ?? {};
    if (can.drones >= 3) {
        await refreshConfig();
    }
    if (can.organization >= 3 || can.users) {
        await loadOrganizationManagement();
    }
    if (can.media) {
        refreshMediaLibrary();
    }
    if (window.currentUser?.role === "superadmin") {
        if (window.installationProfile === "local") {
            await loadDisplayConfig();
            await loadWebAccessConfig();
        }
    }

    // ------------------------------------------------------
    // Regelmäßige Aktualisierung
    // ------------------------------------------------------

    setInterval(
        refreshDashboard,
        2000
    );

    setInterval(
        () => {
            if (
                document
                    .getElementById("page-media")
                    ?.classList.contains("active")
            ) {
                refreshMediaLibrary();
            }
        },
        2000
    );

    if (
        window.currentUser?.role === "superadmin" &&
        window.installationProfile === "local"
    ) {
        setInterval(refreshDisplayStatus, 3000);
        setInterval(refreshWebAccessStatus, 3000);
    }

});

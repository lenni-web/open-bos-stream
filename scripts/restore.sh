#!/bin/bash

# Spielt eine Sicherung ein. Vorher wird der jetzige Stand gesichert.
#
#   ./scripts/restore.sh /var/backups/open-bos/open-bos-….tar.gz
#   ./scripts/restore.sh KOPIE.tar.gz.gpg       Kopie von NAS oder Nextcloud
#   ./scripts/restore.sh ARCHIV --with-system   auch /etc/open-bos-stream
#                                               (Domain, Firewall-Wahl)

set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"

ARCHIVE="${1:-}"
SYSTEM_OPTION="${2:-}"
[ -n "${ARCHIVE}" ] || fail "Verwendung: $0 ARCHIV [--with-system]"
[ -z "${SYSTEM_OPTION}" ] || [ "${SYSTEM_OPTION}" = "--with-system" ] ||
    fail "Unbekannte Option: ${SYSTEM_OPTION}"
sudo test -f "${ARCHIVE}" || fail "Sicherung nicht gefunden: ${ARCHIVE}"

BACKUP=(sudo python3 "${SCRIPT_DIR}/open-bos-backup.py")

# Kopien von einem externen Ziel sind verschlüsselt (.gpg).
if [[ "${ARCHIVE}" == *.gpg ]]; then
    UNSEALED_DIR="$(sudo mktemp -d)"
    trap 'sudo rm -rf "${UNSEALED_DIR}"' EXIT
    "${BACKUP[@]}" decrypt "${ARCHIVE}" "${UNSEALED_DIR}/sicherung.tar.gz"
    ARCHIVE="${UNSEALED_DIR}/sicherung.tar.gz"
fi

"${BACKUP[@]}" check "${ARCHIVE}"
echo
echo "Der jetzige Stand wird ersetzt: Konten, Einsätze, Einstellungen, Dokumente."
read -r -p "Zum Fortfahren „einspielen“ eingeben: " answer
[ "${answer}" = "einspielen" ] || fail "Abgebrochen."

sudo systemctl stop "${SERVICE_NAME}" open-bos-streamer.service 2>/dev/null || true
trap 'sudo systemctl start "${SERVICE_NAME}"; [ -z "${UNSEALED_DIR:-}" ] || sudo rm -rf "${UNSEALED_DIR}"' EXIT
"${BACKUP[@]}" create --kind pre-restore
"${BACKUP[@]}" restore "${ARCHIVE}" ${SYSTEM_OPTION:+"${SYSTEM_OPTION}"}
sudo systemctl start "${SERVICE_NAME}"
trap - EXIT
[ -z "${UNSEALED_DIR:-}" ] || sudo rm -rf "${UNSEALED_DIR}"

"${SCRIPT_DIR}/verify-installation.sh" || true
echo
echo "Wiederherstellung abgeschlossen."
if [ -f /etc/mosquitto/conf.d/open-bos.conf ] || sudo test -f "${TARGET_DIR}/config/dji.yaml"; then
    echo "DJI-Anbindung: bitte ./scripts/configure-dji.sh ausführen."
fi
echo "Aufnahmen liegen, falls gesichert, unter /var/backups/open-bos/media."

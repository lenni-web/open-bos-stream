#!/bin/bash

set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"

SKIP_GIT=false
SKIP_BACKUP=false
PROFILE_OVERRIDE=""
SERVER_ARGS=()
MEDIAMTX_MODE="auto"
MEDIAMTX_VERSION=""
MEDIAMTX_ARCHIVE=""
SERVICE_USER_OVERRIDE=""
SERVICE_GROUP_OVERRIDE=""

while [ "$#" -gt 0 ]; do
    case "$1" in
        --skip-git) SKIP_GIT=true; shift ;;
        --skip-backup) SKIP_BACKUP=true; shift ;;
        --profile)
            PROFILE_OVERRIDE="${2:-}"
            shift 2
            ;;
        --domain|--webrtc|--firewall|--alias-domain|--remove-alias-domain)
            SERVER_ARGS+=("$1" "${2:-}")
            shift 2
            ;;
        --https|--no-https|--clear-alias-domains)
            SERVER_ARGS+=("$1")
            shift
            ;;
        --install-mediamtx)
            MEDIAMTX_MODE="install"
            shift
            ;;
        --no-install-mediamtx)
            MEDIAMTX_MODE="external"
            shift
            ;;
        --mediamtx-version)
            MEDIAMTX_VERSION="${2:-}"
            shift 2
            ;;
        --mediamtx-archive)
            MEDIAMTX_ARCHIVE="${2:-}"
            shift 2
            ;;
        --service-user)
            SERVICE_USER_OVERRIDE="${2:-}"
            shift 2
            ;;
        --service-group)
            SERVICE_GROUP_OVERRIDE="${2:-}"
            shift 2
            ;;
        *)
            echo "Verwendung: $0 [--skip-git] [--skip-backup] [--profile local|server] [--service-user USER] [--service-group GRUPPE] [MediaMTX-Optionen] [Serveroptionen]" >&2
            exit 2
            ;;
    esac
done
if [ -n "${SERVICE_USER_OVERRIDE}" ]; then
    export OPEN_BOS_SERVICE_USER="${SERVICE_USER_OVERRIDE}"
fi
if [ -n "${SERVICE_GROUP_OVERRIDE}" ]; then
    export OPEN_BOS_SERVICE_GROUP="${SERVICE_GROUP_OVERRIDE}"
fi
validate_service_identity \
    "${OPEN_BOS_SERVICE_USER:-${SERVICE_USER}}" \
    "${OPEN_BOS_SERVICE_GROUP:-${SERVICE_GROUP}}"
if [ -n "${PROFILE_OVERRIDE}" ]; then
    validate_installation_profile "${PROFILE_OVERRIDE}"
    export OPEN_BOS_PROFILE="${PROFILE_OVERRIDE}"
    sudo install -d -m 0755 "${PROFILE_DIR}"
    printf '%s\n' "${PROFILE_OVERRIDE}" |
        sudo tee "${PROFILE_FILE}" >/dev/null
    sudo chmod 0644 "${PROFILE_FILE}"
fi

echo
echo "========================================"
echo " Open BOS Stream Update"
echo "========================================"
echo

if [ "${SKIP_GIT}" = true ]; then

    echo "[1/10] Git-Aktualisierung übersprungen."

elif git -C "${PROJECT_DIR}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then

    echo "[1/10] Aktualisiere Git-Repository ..."

    if [ "$(id -u)" -eq 0 ]; then
        PROJECT_OWNER="$(
            stat -c "%U" "${PROJECT_DIR}"
        )"

        if [ "${PROJECT_OWNER}" = "root" ]; then
            echo "Repository gehört root; Git wird als root ausgeführt."
            git -C "${PROJECT_DIR}" pull --ff-only
        else
            echo "Git wird als Repository-Besitzer ${PROJECT_OWNER} ausgeführt."
            sudo -u "${PROJECT_OWNER}" \
                -H \
                git -C "${PROJECT_DIR}" pull --ff-only
        fi
    else
        git -C "${PROJECT_DIR}" pull --ff-only
    fi

else

    echo "Git-Repository nicht erkannt."
    echo "Überspringe 'git pull'."

fi

echo
echo "[2/10] Systemabhängigkeiten ..."
"${SCRIPT_DIR}/install-dependencies.sh"

echo
echo "[3/10] Dienstbenutzer ..."
"${SCRIPT_DIR}/ensure-service-user.sh"

echo
echo "[4/10] MediaMTX ..."
MEDIAMTX_ARGS=(--mode "${MEDIAMTX_MODE}" --non-interactive)
if [ -n "${MEDIAMTX_VERSION}" ]; then
    MEDIAMTX_ARGS+=(--version "${MEDIAMTX_VERSION}")
fi
if [ -n "${MEDIAMTX_ARCHIVE}" ]; then
    MEDIAMTX_ARGS+=(--archive "${MEDIAMTX_ARCHIVE}")
fi
"${SCRIPT_DIR}/install-mediamtx.sh" "${MEDIAMTX_ARGS[@]}"

echo
echo "Datensicherung vor der Aktualisierung ..."
if [ "${SKIP_BACKUP}" = true ]; then
    echo "Übersprungen (--skip-backup)."
elif sudo test -f "${TARGET_DIR}/config/open-bos.db"; then
    # Ohne Sicherung wird nicht aktualisiert: Updates ändern die Datenbank.
    sudo python3 "${SCRIPT_DIR}/open-bos-backup.py" create --kind update ||
        fail "Die Sicherung ist fehlgeschlagen; es wurde nichts verändert. Trotzdem aktualisieren: --skip-backup"
else
    echo "Noch keine Datenbank vorhanden."
fi

echo
echo "[5/10] Deployment ..."
"${SCRIPT_DIR}/deploy.sh"

echo
echo "[6/10] Deployment-Information ..."
"${SCRIPT_DIR}/write-deployment-info.sh"

echo
echo "[7/10] Laufzeitumgebung ..."
"${SCRIPT_DIR}/initialize-runtime.sh"

echo
echo "[8/10] Service aktualisieren ..."
"${SCRIPT_DIR}/install-service.sh"

echo
echo "[9/10] Serverzugriff aktualisieren ..."
if [ "$(installation_profile)" = "server" ]; then
    "${SCRIPT_DIR}/configure-server-access.sh" \
        --non-interactive \
        "${SERVER_ARGS[@]}"
else
    echo "Lokales Profil: Serverzugriff übersprungen."
fi

echo
echo "[10/10] Installation prüfen ..."
"${SCRIPT_DIR}/verify-installation.sh"

echo
echo "========================================"
echo " Update erfolgreich abgeschlossen"
echo "========================================"

print_setup_code

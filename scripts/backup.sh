#!/bin/bash

# Sicherung von Datenbank, Konfiguration und Dokumenten nach
# /var/backups/open-bos (ohne Anhalten der Anwendung).
#
#   ./scripts/backup.sh                 jetzt sichern
#   ./scripts/backup.sh --with-media    dazu Aufnahmen und Snapshots
#   ./scripts/backup.sh --list          vorhandene Sicherungen

set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"

case "${1:-}" in
    "") sudo python3 "${SCRIPT_DIR}/open-bos-backup.py" create ;;
    --with-media) sudo python3 "${SCRIPT_DIR}/open-bos-backup.py" create --with-media ;;
    --list) sudo python3 "${SCRIPT_DIR}/open-bos-backup.py" list ;;
    *) fail "Verwendung: $0 [--with-media | --list]" ;;
esac

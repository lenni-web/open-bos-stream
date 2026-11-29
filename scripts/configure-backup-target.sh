#!/bin/bash

# Externe Ziele der Datensicherung: NAS, Nextcloud, zweiter Rechner, Festplatte.
#
#   ./scripts/configure-backup-target.sh               Ziel hinzufügen
#   ./scripts/configure-backup-target.sh --list        eingerichtete Ziele
#   ./scripts/configure-backup-target.sh --test        Verbindungen prüfen
#   ./scripts/configure-backup-target.sh --remove NAME Ziel entfernen

set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"

TARGETS=(sudo python3 "${SCRIPT_DIR}/open-bos-backup.py" targets)

case "${1:-}" in
    "") "${TARGETS[@]}" add ;;
    --list) "${TARGETS[@]}" list ;;
    --test) "${TARGETS[@]}" test ;;
    --remove) "${TARGETS[@]}" remove "${2:?Verwendung: $0 --remove NAME}" ;;
    *) fail "Verwendung: $0 [--list | --test | --remove NAME]" ;;
esac

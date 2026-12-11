#!/bin/bash

# Entrypoint script for Luma
# Starts the ADB server when Pair is configured, then gunicorn.

echo "================================================"
echo "Luma - Starting"
echo "================================================"

# Set HOME for ADB (LUMA_ADB_HOME keeps the ADB key in the data folder)
export HOME="${LUMA_ADB_HOME:-/app/home}"
mkdir -p "$HOME/.android"

# Explicit disable: never start ADB (dev compose). The compose file sets LUMA_ADB_HOME and
# LUMA_ADB_COMMANDS so Pair/Connect can run.
_ADB_OFF=$(echo "${LUMA_DISABLE_ADB:-}" | tr '[:upper:]' '[:lower:]')
if [ "$_ADB_OFF" = "1" ] || [ "$_ADB_OFF" = "true" ] || [ "$_ADB_OFF" = "yes" ] || [ "$_ADB_OFF" = "on" ]; then
    echo "LUMA_DISABLE_ADB is set: skipping ADB server and device connections."
    echo "================================================"
    exec gunicorn -c gunicorn.conf.py app.main:app
fi

# Start the ADB server when Pair is configured. Luma never connects to a TV at boot: the owner taps Pair.
if [ -n "${LUMA_ADB_COMMANDS:-}" ] || [ -n "${LUMA_ADB_HOME:-}" ]; then
    adb kill-server 2>/dev/null
    timeout 5 adb start-server 2>/dev/null
    echo "ADB server ready (LUMA_ADB_HOME/COMMANDS). Pair/Connect via UI; no boot auto-connect."
fi

echo "================================================"
echo "Starting Luma application..."
echo "================================================"

exec gunicorn -c gunicorn.conf.py app.main:app

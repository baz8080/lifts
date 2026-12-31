#!/bin/sh
#
# Installed as /usr/local/bin/lift by install-native.sh.
#
# Runs the collector as its service user with the right data directory and
# environment, so day-to-day commands are just:
#
#   sudo lift stats
#   sudo lift check
#   sudo lift test-alert
#   sudo lift rebuild

set -eu

PREFIX="/opt/lift-status"
DATA_DIR="/var/lib/lift-status"
ENV_FILE="/etc/lift-status.env"
SERVICE_USER="lift-status"

# Readable only by root, which is why these commands need sudo.
if [ -r "$ENV_FILE" ]; then
    # shellcheck source=/dev/null # the env file is on the Pi, not in the repo
    . "$ENV_FILE"
fi

if [ "$(id -u)" -ne 0 ]; then
    echo "lift: run with sudo (needs to read $ENV_FILE and write as $SERVICE_USER)" >&2
    exit 1
fi

# Exported empty, it would warn on every run; the other names read empty as unset.
[ -n "${LIFT_STATUS_GRACE_MISSES:-}" ] || unset LIFT_STATUS_GRACE_MISSES

# In the environment, not as arguments: sudo logs its whole command line to
# the auth log, which the adm group can read, and ps shows it to everyone.
export LIFT_STATUS_DATA_DIR="$DATA_DIR" LIFT_STATUS_ALERT_WEBHOOK LIFT_STATUS_API_KEY \
    LIFT_STATUS_GRACE_MISSES
exec sudo \
    --preserve-env=LIFT_STATUS_DATA_DIR,LIFT_STATUS_ALERT_WEBHOOK,LIFT_STATUS_API_KEY,LIFT_STATUS_GRACE_MISSES \
    -u "$SERVICE_USER" \
    sh -c 'cd "$1" && shift && exec python3 -m lift_status "$@"' _ "$PREFIX" "$@"

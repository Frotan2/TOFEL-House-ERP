#!/bin/sh
# TOEFL House ERP — simple operator entry point for a verified Ubuntu checkout.
# Does not install OS packages, obtain keys, delete data, or activate production.
set -eu
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PATH
usage() {
    cat <<'EOF'
TOEFL House ERP — Local installation and diagnostics
Run on a prepared, trusted Ubuntu 24.04 LTS server.

  sudo ./setup.sh wizard
  sudo ./setup.sh doctor
  sudo ./setup.sh verify /opt/toefl-house-release
  sudo ./setup.sh install-trial /opt/toefl-house-release
  sudo ./setup.sh status
  sudo ./setup.sh diagnose
  sudo ./setup.sh resources

The install-trial action accepts ONLY synthetic data and independently
owner-signed qualified release files. Docker, Git, gpgv, registered owner
trust and exact pinned runtime images must already be present.
Existing or partial installations are preserved. No real-data activation.
See docs/LINUX-OWNER-INSTALL.md for preparation.
EOF
}
if [ "$#" -eq 0 ] || [ "${1:-}" = "--help" ]; then
    usage
    exit 0
fi
case "$1" in
    wizard|doctor|status|diagnose|resources)
        [ "$#" -eq 1 ] || { usage >&2; exit 2; }
        ;;
    verify|install-trial)
        [ "$#" -eq 2 ] || { usage >&2; exit 2; }
        case "$2" in /*) ;; *) echo "Use an absolute release directory." >&2; exit 2;; esac
        ;;
    *) usage >&2; exit 2;;
esac
[ "$(/usr/bin/id -u)" -eq 0 ] || {
    echo "Use authorized root administration. No automatic escalation." >&2
    exit 1
}
ROOT="$(CDPATH='' cd -- "$(/usr/bin/dirname -- "$0")" && pwd -P)"
run_python() {
    exec /usr/bin/env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
        HOME=/root LANG=C.UTF-8 /usr/bin/python3 -E -s "$@"
}
case "$1" in
    wizard) run_python "$ROOT/tools/deployment/linux_install.py" wizard;;
    doctor) run_python "$ROOT/tools/deployment/linux_install.py" doctor-local;;
    verify) run_python "$ROOT/tools/deployment/linux_install.py" verify-local "--release=$2";;
    install-trial) run_python "$ROOT/tools/deployment/linux_install.py" install-local "--release=$2" --synthetic-only;;
    diagnose) run_python "$ROOT/tools/deployment/linux_install.py" diagnose;;
    status) run_python "$ROOT/tools/deployment/linux_install.py" status;;
    resources) run_python "$ROOT/tools/deployment/linux_host.py" resources;;
esac

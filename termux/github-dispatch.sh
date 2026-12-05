#!/data/data/com.termux/files/usr/bin/bash
# Collects Adda247 data on this phone and starts the GitHub workflow with it.
# Options are passed on: --dry-run, --resend

set -u

set -a
source "$HOME/.config/news-ca/github.env"
set +a

command -v termux-wake-lock >/dev/null && termux-wake-lock

echo "===== $(date '+%Y-%m-%d %H:%M:%S') ====="
exec python "$HOME/scripts/adda_collect.py" "$@"

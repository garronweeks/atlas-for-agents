set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if python3 -IB -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    python3 -IB "${here:?}/atlas.py" start --interactive || printf '\nAtlas stopped. Check the message above.\n'
else
    printf 'Install Python 3.11 or newer from python.org, then open this launcher again.\n'
fi
if [[ -t 0 ]]; then
    printf 'Press Enter to close. '
    read -r answer || true
fi

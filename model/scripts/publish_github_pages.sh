#!/usr/bin/env bash
# Refresh the GitHub Pages data for russthebus417/sports-projections-model.
# Usage:
#   publish_github_pages.sh              # rebuild dashboard, sync, commit, push if data changed
#   publish_github_pages.sh --skip-build # sync existing dashboard output without rebuilding
set -euo pipefail

MODEL_ROOT="/workspace/sports-model"
APP_ROOT="/workspace/sports-projections-model"
SRC_DASH="${MODEL_ROOT}/output/dashboard/dashboard.json"
SRC_BT="${MODEL_ROOT}/output/backtest_v25_report.json"
SKIP_BUILD=0

for arg in "$@"; do
  case "$arg" in
    --skip-build) SKIP_BUILD=1 ;;
    -h|--help)
      echo "Usage: $0 [--skip-build]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

if [[ "$SKIP_BUILD" -eq 0 ]]; then
  python3 "${MODEL_ROOT}/run.py" dashboard --sports nfl,nba,nhl,mlb
fi

if [[ ! -f "$SRC_DASH" ]]; then
  echo "Missing dashboard JSON: $SRC_DASH" >&2
  exit 1
fi
if [[ ! -d "$APP_ROOT/.git" ]]; then
  echo "App repo is not initialized at $APP_ROOT" >&2
  exit 1
fi

mkdir -p "${APP_ROOT}/data"

python3 - "$SRC_DASH" "$SRC_BT" "$APP_ROOT" <<'PY'
import json, re, sys
from pathlib import Path

src_dash, src_bt, app_root = sys.argv[1:4]
app = Path(app_root)

PATH_RE = re.compile(r"(?:/workspace|/home/box|/Users/)[^\s\"']*")

def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    if isinstance(obj, str) and PATH_RE.search(obj):
        return PATH_RE.sub("[local path removed]", obj)
    return obj

def write_clean(src, dest):
    data = json.loads(Path(src).read_text())
    cleaned = scrub(data)
    text = json.dumps(cleaned, indent=2, ensure_ascii=False) + "\n"
    dest = Path(dest)
    dest.write_text(text)

write_clean(src_dash, app / "data" / "dashboard.json")
if Path(src_bt).exists():
    write_clean(src_bt, app / "data" / "backtest_v25_report.json")
print("synced dashboard data")
PY

cd "$APP_ROOT"

# Refuse to publish secrets, databases, or private host paths.
if git ls-files | grep -Ei '\.(sqlite|sqlite3|db|pem|key|env)$' >/dev/null; then
  echo "Refusing to publish: tracked secret or database file" >&2
  exit 1
fi
if grep -RInE --exclude-dir=.git --exclude-dir=.check '/workspace/|/home/box/|gho_[A-Za-z0-9]|ghp_[A-Za-z0-9]|BEGIN (RSA |OPENSSH )?PRIVATE KEY' . >/dev/null; then
  echo "Refusing to publish: secret or private path found" >&2
  grep -RInE --exclude-dir=.git --exclude-dir=.check '/workspace/|/home/box/|gho_[A-Za-z0-9]|ghp_[A-Za-z0-9]|BEGIN (RSA |OPENSSH )?PRIVATE KEY' . >&2 || true
  exit 1
fi

git add data/dashboard.json
if [[ -f data/backtest_v25_report.json ]]; then
  git add data/backtest_v25_report.json
fi

if git diff --cached --quiet -- data/dashboard.json data/backtest_v25_report.json; then
  echo "No data changes; nothing to commit."
  exit 0
fi

git commit -m "Update published dashboard data"
git push origin main
echo "Published updated dashboard data."

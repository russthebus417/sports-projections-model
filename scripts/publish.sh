#!/usr/bin/env bash
# The safe way to put changes live: bash scripts/publish.sh "What changed"
# Merges the latest main, gives every site file one new version, runs all the tests, then pushes. It stops, and nothing goes live, if anything is wrong.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"; msg="${1:?Say what changed}"
site="index.html manifest.json"
clean() { [ -z "$(git ls-files -u)" ] && ! git grep -qE '^(<<<<<<< |>>>>>>> )' || { echo "STOP: unfinished merge"; exit 1; }; }
clean; git add -A; git diff --cached --quiet || git commit -qm "$msg"
for try in 1 2 3; do
  git fetch -q origin +refs/heads/main:refs/remotes/origin/main
  if ! git merge -q origin/main -m "Merge main" >/dev/null 2>&1; then
    # Both sides changing the version tag is not a real conflict. Anything else in these files is left for a person.
    for f in $(git diff --name-only --diff-filter=U); do
      case " $site " in *" $f "*) if [ "$(git show ":2:$f" | sed -E 's/\?v=[a-z0-9-]+//g')" = "$(git show ":3:$f" | sed -E 's/\?v=[a-z0-9-]+//g')" ]; then git checkout -q --ours "$f"; git add "$f"; fi;; esac
    done
    left="$(git diff --name-only --diff-filter=U)"
    if [ -n "$left" ]; then echo "STOP: these files need merging by hand, nothing was published:"; echo "$left"; exit 1; fi
    git commit -qm "Merge main"
  fi
  if ! git diff --quiet origin/main -- '*.js' '*.css' '*.html' manifest.json; then
    sed -i -E "s/\?v=[a-z0-9-]+/?v=r$(date -u +%m%d%H%M%S)/g" $site; git add $site; git diff --cached --quiet || git commit -qm "New site version"
  fi
  clean
  for t in tests/*.test.js; do node "$t" >/tmp/publish.log 2>&1 || { echo "STOP: $t failed"; tail -25 /tmp/publish.log; exit 1; }; done
  grep -oE 'python -m (unittest )?tests\.[a-z0-9_]+' .github/workflows/free-projections.yml | sed 's/^python/python3/' | while read -r cmd; do
    ( cd model; SPORTS_MODEL_OFFLINE=1 PYTHONPATH=. $cmd </dev/null >/tmp/publish.log 2>&1 ) || { echo "STOP: $cmd failed"; tail -25 /tmp/publish.log; exit 1; }; done
  ( cd model; rm -rf output storage/cache )
  if git push -q origin HEAD:main 2>/dev/null; then echo "PUBLISHED $(git log --oneline -1)"; exit 0; fi
  echo "Someone else published first. Trying again with their changes."
done
echo "STOP: main keeps changing. Nothing was published."; exit 1

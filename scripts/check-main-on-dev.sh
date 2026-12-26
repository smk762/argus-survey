#!/usr/bin/env bash
# main carries nothing dev lacks: every commit main has and dev doesn't must carry a tree some dev commit has.
# That holds for a fast-forward to a dev commit (nothing to check) and for a release PR's merge commit (its tree is
# the dev commit's). It is checked for every such commit, not only the tip: one push can hold an off-dev commit
# under a tip whose tree matches dev, and that commit would stay in main's history.
#
#   scripts/check-main-on-dev.sh [<main ref> [<dev ref>]]     defaults: HEAD origin/dev
set -euo pipefail
main=${1:-HEAD}
dev=${2:-origin/dev}
trees=$(git log --format=%T "$dev" | sort -u)
commits=$(git rev-list "$main" --not "$dev")
bad=0
for commit in $commits; do
  tree=$(git rev-parse "$commit^{tree}")
  if ! grep -qx "$tree" <<<"$trees"; then
    short=$(git rev-parse --short "$commit")
    echo "::error::main has content dev lacks in $short: git diff $dev $short"
    bad=1
  fi
done
[ "$bad" = 0 ] || exit 1
echo "main carries nothing dev lacks ($(wc -w <<<"$commits") commit(s) of its own, each with a tree dev has)."

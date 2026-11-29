#!/usr/bin/env bash
# Compare this fork with upstream django-oscar. Read-only: it adds the
# `upstream` remote if missing and fetches it, but never merges anything.
# Usage: compare.sh [local-branch] [upstream-branch]
set -euo pipefail

BRANCH="${1:-master}"
UP_BRANCH="${2:-master}"
UP_URL="https://github.com/django-oscar/django-oscar.git"

cd "$(git rev-parse --show-toplevel)"

section() { printf '\n===== %s =====\n' "$1"; }

if ! git remote get-url upstream >/dev/null 2>&1; then
    git remote add upstream "$UP_URL"
    echo "remote 'upstream' added -> $UP_URL"
fi
git fetch --quiet upstream "$UP_BRANCH" --tags

UP="upstream/$UP_BRANCH"
MB=$(git merge-base "$BRANCH" "$UP")

section "Fork point"
git log -1 --format='%h %ad %s' --date=short "$MB"
echo "version at fork point: $(git show "$MB:src/oscar/__init__.py" | grep -m1 '^VERSION')"
echo "upstream version:      $(git show "$UP:src/oscar/__init__.py" | grep -m1 '^VERSION')"
echo "upstream commits not in $BRANCH: $(git rev-list --count "$MB..$UP")"
echo "$BRANCH commits not in upstream: $(git rev-list --count "$MB..$BRANCH")"

if [ "$(git rev-list --count "$MB..$UP")" = 0 ]; then
    section "Result"
    echo "Up to date: upstream has nothing new."
    exit 0
fi

section "Upstream commits"
git log --no-merges --format='%h %ad %an | %s' --date=short "$MB..$UP"

section "Files changed upstream"
git diff --stat=120 "$MB" "$UP" | tail -n 60

section "New or changed migrations upstream"
migs=$(git diff --name-status "$MB" "$UP" -- 'src/oscar/apps/*/migrations/*.py' 'src/oscar/apps/*/*/migrations/*.py')
echo "${migs:-(none)}"

section "Release notes changed upstream (look for 'Backwards incompatible')"
git diff "$MB" "$UP" -- docs/source/releases/ | grep '^+' | grep -v '^+++' || echo "(none)"

section "Settings changed upstream (src/oscar/defaults.py)"
git diff "$MB" "$UP" -- src/oscar/defaults.py | grep '^[+-]' | grep -v '^[+-][+-]' || echo "(none)"

section "Files modified on both sides"
BOTH=$(comm -12 <(git diff --name-only "$MB" "$BRANCH" | sort) <(git diff --name-only "$MB" "$UP" | sort))
echo "${BOTH:-(none)}"

section "Merge simulation"
if git merge-tree --write-tree --name-only "$BRANCH" "$UP" >/tmp/.upstream-merge-tree.$$ 2>&1; then
    echo "No conflicts."
else
    echo "CONFLICTS:"
    sed -n '2,/^$/p' /tmp/.upstream-merge-tree.$$
fi
rm -f /tmp/.upstream-merge-tree.$$

section "Upstream changes touching what the khafa sandbox overrides"
# forked apps: sandbox/apps/<app> whose name is also an Oscar app
for app in sandbox/apps/*/; do
    name=$(basename "$app")
    case "$name" in _*) continue ;; esac
    if [ -d "src/oscar/apps/$name" ]; then
        changed=$(git diff --name-only "$MB" "$UP" -- "src/oscar/apps/$name")
        echo "forked app '$name': ${changed:-no upstream change}"
    fi
done
# overridden templates: sandbox/templates/oscar/... vs src/oscar/templates/oscar/...
while IFS= read -r tpl; do
    rel=${tpl#sandbox/templates/}
    if git diff --quiet "$MB" "$UP" -- "src/oscar/templates/$rel"; then
        echo "template $rel: no upstream change"
    else
        echo "template $rel: CHANGED upstream, compare with the override"
    fi
done < <(find sandbox/templates -type f 2>/dev/null)
# settings used by the sandbox that upstream removed from defaults.py
removed=$(git diff "$MB" "$UP" -- src/oscar/defaults.py | grep -oE '^-(OSCAR_[A-Z0-9_]+)' | tr -d '-' || true)
for s in $removed; do
    if git show "$UP:src/oscar/defaults.py" | grep -q "^$s\b"; then continue; fi
    hits=$(grep -rln "$s" sandbox --include='*.py' 2>/dev/null || true)
    echo "setting $s removed upstream; used in sandbox: ${hits:-no}"
done
# oscarapi and the API overrides depend on these oscar modules
api_deps=$(git diff --name-only "$MB" "$UP" -- \
    src/oscar/apps/basket src/oscar/apps/checkout src/oscar/apps/order \
    src/oscar/apps/partner src/oscar/apps/catalogue src/oscar/apps/customer \
    src/oscar/apps/search src/oscar/apps/offer src/oscar/apps/voucher)
echo "core apps used by the API / Stripe checkout: ${api_deps:-no upstream change}"

section "Other upstream branches updated since the fork point"
since=$(git log -1 --format=%cs "$MB")
git for-each-ref --sort=-committerdate \
    --format='%(committerdate:short) %(refname:short) | %(subject)' refs/remotes/upstream \
    | awk -v d="$since" -v up="$UP" '$1 >= d && $2 != "upstream" && $2 != up' | head -n 20 \
    | grep . || echo "(none)"

#!/usr/bin/env bash
# release.sh: publish a release from its release PR.
#
# Usage:
#   tools/release.sh [--admin] PR VERSION
#   tools/release.sh -h | --help
#
#   PR         number of the release PR
#   VERSION    version it releases, X.Y.Z (a leading v is accepted)
#   --admin    skip the required review when merging (gh pr merge --admin);
#              needed to merge your own PR without an approval
#
# Example:
#   tools/release.sh --admin 196 0.16.3
#
# Before running: open a PR against master that bumps `version` in
# pyproject.toml, updates uv.lock and dates the CHANGELOG.md section. See
# "Releasing" in README.md.
#
# What it does, in order:
#   1. checks that the PR targets master, sets VERSION in pyproject.toml and
#      uv.lock, and has a dated CHANGELOG.md section for it
#   2. waits for the PR's checks, then merges it
#   3. fetches the merge commit
#   4. tags it vVERSION (annotated) and pushes the tag
#   5. waits for release.yml to build and publish the release
#   6. checks that the release is immutable and has its files
#   7. moves the `stable` branch, which users install from, to the release
#      (skipped if GitHub's latest release is a different one)
#
# This cannot be undone: once published, a release's tag and files are fixed,
# and a mistake needs a new version.
#
# If it stops partway, fix the cause and run the same command again. Finished
# steps are skipped, and `stable` moves only after everything else succeeded.
#
# Needs: uv, gh (the active login is used), git push access to origin, and a
# signing key if tag.gpgsign is on. On a terminal it offers to retry a git step
# that fails, e.g. after a missed passphrase or security key prompt. Runs from
# any checkout or worktree and never changes the working tree or the
# checked-out branch.
#
# Exit status: 0 released, 1 stopped with an error, 2 missing or extra arguments.

set -euo pipefail

REPO=AriESQ/gh-safe-repo
STEPS=7

# The comment at the top of this file is the help text.
help() { sed -n '2,/^$/s/^# \{0,1\}//p' "$0"; }
usage() { echo "usage: tools/release.sh [--admin] PR VERSION (-h for details)" >&2; exit 2; }
step() { printf '%s [%s/%s] %s\n' "$(date +%H:%M:%S)" "$1" "$STEPS" "$2" >&2; }
note() { printf '  %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# Run a git command that may prompt for credentials or a signature. On a
# terminal, offer to retry; without one, fail straight away.
with_retry() {
    until "$@"; do
        [ -t 0 ] || return 1
        printf '  That failed. Press Enter to retry, Ctrl-C to stop: ' >&2
        read -r || return 1
    done
}

# The object a ref points to on GitHub (the tag object for an annotated tag);
# empty if the ref does not exist. $1 is e.g. tags/v1.2.3 or heads/stable.
remote_ref() {
    gh api "repos/$REPO/git/matching-refs/$1" \
        --jq ".[] | select(.ref == \"refs/$1\") | .object.sha"
}

pr_field() { gh pr view "$PR" --repo "$REPO" --json "$1" --jq ".$2"; }

case ${1:-} in -h | --help) help; exit 0 ;; esac
admin=""
if [ "${1:-}" = "--admin" ]; then
    admin=1
    shift
fi
[ $# -eq 2 ] || usage
PR=$1
VERSION=${2#v}
TAG=v$VERSION
[[ $PR =~ ^[0-9]+$ ]] || die "PR must be a number, got '$PR'"
[[ $VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "VERSION must be X.Y.Z, got '$VERSION'"

cd "$(dirname "$0")/.."
[[ $(git remote get-url origin) =~ [:/]$REPO(\.git)?/?$ ]] || die "origin is not $REPO"

step 1 "Checking PR #$PR"
state=$(pr_field state state)
base=$(pr_field baseRefName baseRefName)
head=$(pr_field headRefOid headRefOid)
[ "$base" = master ] || die "PR #$PR merges into $base, not master"
case $state in
    OPEN | MERGED) ;;
    *) die "PR #$PR is $state" ;;
esac
# Before the merge: once the tag is pushed, a mistake in these files costs a
# version number.
pr_file() {
    gh api -H "Accept: application/vnd.github.raw+json" "repos/$REPO/contents/$1?ref=$head"
}
pyproject=$(pr_file pyproject.toml)
uv_lock=$(pr_file uv.lock)
changelog=$(pr_file CHANGELOG.md)
grep -qxF "version = \"$VERSION\"" <<<"$pyproject" || die "PR #$PR does not set version $VERSION"
# The same checks release.yml runs. --no-project: do not create a .venv.
uv run --no-project tools/release_notes.py "$TAG" \
    --pyproject <(printf '%s\n' "$pyproject") \
    --uv-lock <(printf '%s\n' "$uv_lock") \
    --changelog <(printf '%s\n' "$changelog") >/dev/null \
    || die "PR #$PR is not ready to release"

if [ "$state" = MERGED ]; then
    step 2 "PR #$PR is already merged"
else
    step 2 "Waiting for checks, then merging PR #$PR"
    # Checks take a moment to register; an empty list is not a pass.
    checks=0
    for _ in $(seq 24); do
        checks=$(pr_field statusCheckRollup 'statusCheckRollup | length')
        [ "$checks" -gt 0 ] && break
        sleep 5
    done
    [ "$checks" -gt 0 ] || die "no checks started on PR #$PR after 2 minutes"
    gh pr checks "$PR" --repo "$REPO" --watch --interval 15 >/dev/null \
        || die "checks failed on PR #$PR"
    gh pr merge "$PR" --repo "$REPO" --merge --match-head-commit "$head" ${admin:+--admin} \
        || die "could not merge PR #$PR (approve it, or pass --admin to skip the review)"
    [ "$(pr_field state state)" = MERGED ] || die "PR #$PR did not merge; nothing was tagged"
fi
sha=$(pr_field mergeCommit mergeCommit.oid)
note "merge commit $sha"

step 3 "Getting the merge commit"
if ! git cat-file -e "$sha^{commit}" 2>/dev/null; then
    with_retry git fetch -q origin master || die "fetch failed"
fi
pyproject=$(git show "$sha:pyproject.toml")
grep -qxF "version = \"$VERSION\"" <<<"$pyproject" \
    || die "$sha does not have version $VERSION"

step 4 "Tagging $TAG"
remote_tag=$(remote_ref "tags/$TAG")
if [ -n "$remote_tag" ] && ! git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
    with_retry git fetch -q origin "refs/tags/$TAG:refs/tags/$TAG" || die "could not fetch $TAG"
fi
if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
    [ "$(git rev-parse "$TAG^{commit}")" = "$sha" ] || die "tag $TAG exists on another commit"
    [ "$(git cat-file -t "$TAG")" = tag ] || die "tag $TAG exists but is not annotated"
    note "already tagged"
else
    with_retry git tag -a "$TAG" "$sha" -m "$TAG" || die "could not create the tag"
fi
local_tag=$(git rev-parse "refs/tags/$TAG")
if [ -z "$remote_tag" ]; then
    with_retry git push origin "refs/tags/$TAG" || die "could not push the tag"
elif [ "$remote_tag" != "$local_tag" ]; then
    die "$TAG on GitHub is not the same tag as the local one"
else
    note "already pushed"
fi

step 5 "Waiting for release.yml"
run=""
for _ in $(seq 24); do
    run=$(gh run list --repo "$REPO" --workflow release.yml --branch "$TAG" --limit 1 \
        --json databaseId --jq '.[0].databaseId // empty')
    [ -n "$run" ] && break
    sleep 5
done
[ -n "$run" ] || die "no release.yml run for $TAG after 2 minutes"
note "https://github.com/$REPO/actions/runs/$run"
gh run watch "$run" --repo "$REPO" --interval 15 --exit-status >/dev/null \
    || die "release.yml failed: gh run view $run --repo $REPO --log-failed"

step 6 "Checking the published release"
read -r immutable assets < <(gh api "repos/$REPO/releases/tags/$TAG" \
    --jq '"\(.immutable) \(.assets | length)"') || die "could not read release $TAG"
[ "$immutable" = true ] || die "release $TAG is not immutable"
[ "$assets" -ge 2 ] || die "release $TAG has $assets files, expected at least 2"

# Last, so a release that failed any step above never reaches users.
step 7 "Moving stable to $TAG"
latest=$(gh api "repos/$REPO/releases/latest" --jq .tag_name)
if [ "$latest" != "$TAG" ]; then
    note "skipped: the latest release is $latest"
elif [ "$(remote_ref heads/stable)" = "$sha" ]; then
    note "already there"
else
    # Never forced: a rejection means $TAG does not build on the release that
    # stable points to.
    with_retry git push origin "$sha:refs/heads/stable" \
        || die "$TAG is published, but stable did not move; run this again"
fi

echo "Released $TAG: https://github.com/$REPO/releases/tag/$TAG"

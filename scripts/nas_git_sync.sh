#!/bin/sh
set -eu

repo=${1:?Usage: nas_git_sync.sh /path/to/tidewatch-checkout}
upstream=https://github.com/jyc-work/tidewatch.git
export GIT_TERMINAL_PROMPT=0

git_at_repo() {
    git -C "$repo" "$@"
}

fail() {
    printf '%s %s\n' "$(date '+%F %T %z')" "$*" >&2
    exit 1
}

git_dir=$(git_at_repo rev-parse --absolute-git-dir)
exec 9>"$git_dir/tidewatch-github-sync.lock"
flock -n -E 75 9 || {
    [ "$?" -eq 75 ] && exit 0
    fail 'Could not acquire the Tidewatch sync lock.'
}

[ "$(git_at_repo remote get-url origin)" = "$upstream" ] || fail 'Unexpected Git origin.'
[ "$(git_at_repo symbolic-ref --quiet HEAD)" = refs/heads/main ] || fail 'The checkout must be on main.'

git_at_repo fetch --quiet --no-tags origin refs/heads/main
current=$(git_at_repo rev-parse HEAD)
incoming=$(git_at_repo rev-parse FETCH_HEAD)
[ "$current" != "$incoming" ] || exit 0

git_at_repo merge-base --is-ancestor "$current" "$incoming" || fail 'GitHub main cannot be applied by fast-forward.'
changes=$(git_at_repo status --porcelain --untracked-files=normal)
[ -z "$changes" ] || fail 'The NAS checkout has local changes. Update skipped.'

git_at_repo merge --quiet --ff-only "$incoming"
printf '%s Tidewatch updated %s -> %s\n' "$(date '+%F %T %z')" "$current" "$incoming"

#!/usr/bin/env bash
# Optional public dependency bootstrap. Export regular git blobs only.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ $# == 0 || ( $# == 1 && "$1" == "--all" ) ]] || exit 2
stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
python scripts/v31/get_sources.py pins "$@" > "$stage/pins"
while read -r uid url pin tree; do
    repo="$stage/$uid.git"
    git init --quiet --bare "$repo"
    git -C "$repo" fetch --quiet --depth=1 --no-tags "$url" "$pin"
    test "$(git -C "$repo" rev-parse FETCH_HEAD)" = "$pin"
    test "$(git -C "$repo" rev-parse 'FETCH_HEAD^{tree}')" = "$tree"
    git -C "$repo" ls-tree -rz FETCH_HEAD > "$stage/objects"
    while IFS= read -r -d '' entry; do
        item="${entry%%$'\t'*}"
        path="${entry#*$'\t'}"
        read -r mode kind oid <<< "$item"
        [[ "$mode" == "100644" || "$mode" == "100755" ]] || continue
        [[ "$kind" == "blob" && "$path" != /* && "/$path/" != *"/../"* ]] || exit 2
        case "${path,,}" in *.py|license*|copying*|*/license*|*/copying*) ;; *) continue ;; esac
        mkdir -p -- "$stage/$uid/$(dirname -- "$path")"
        git -C "$repo" cat-file blob "$oid" > "$stage/$uid/$path"
    done < "$stage/objects"
done < "$stage/pins"
python scripts/v31/get_sources.py install "$stage" "$@"

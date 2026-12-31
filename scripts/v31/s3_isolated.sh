#!/usr/bin/env bash
# Keep the source and dependencies read-only. Supply only synthetic local names.
set -euo pipefail
umask 077
uid=$1
kind=$2
src=$3
deps=$4
out=$5
probe=$6
runtime=$(python -ISB -c 'import sys; assert sys.version_info[:2]==(3,12); print(sys.base_prefix)')
[[ "$runtime" != / && -x "$runtime/bin/python3" ]] || exit 2
mkdir "$out"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
printf 'root:x:0:0:root:/tmp:/bin/sh\nlocal:x:%s:%s:local:/tmp:/bin/sh\nnobody:x:65534:65534:nobody:/tmp:/bin/sh\n' "$(id -u)" "$(id -g)" > "$tmp/passwd"
printf 'root:x:0:\nlocal:x:%s:\nnogroup:x:65534:\n' "$(id -g)" > "$tmp/group"
printf '127.0.0.1 localhost %s\n::1 localhost ip6-localhost\n' "$(hostname)" > "$tmp/hosts"
printf 'hosts: files\npasswd: files\ngroup: files\n' > "$tmp/nsswitch.conf"
mkdir "$tmp/alternatives"
for cmd in identify convert magick; do
    path="/etc/alternatives/$cmd"
    if [[ -L "$path" ]]; then ln -s "$(readlink "$path")" "$tmp/alternatives/$cmd"; fi
done
timeout -k 10s 10800s bwrap --unshare-all --die-with-parent --new-session \
    --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib --ro-bind /lib64 /lib64 \
    --proc /proc --dev /dev --tmpfs /tmp --clearenv --ro-bind "$tmp" /etc \
    --setenv PATH /runtime/bin:/usr/bin:/bin --setenv HOME /tmp --setenv TZ UTC \
    --setenv LC_ALL C.UTF-8 --setenv PYTHONHASHSEED 0 --setenv GIT_CONFIG_NOSYSTEM 1 \
    --setenv PIP_NO_INDEX 1 --setenv PIP_DISABLE_PIP_VERSION_CHECK 1 \
    --setenv USER local --setenv LOGNAME local --setenv AWS_EC2_METADATA_DISABLED true \
    --ro-bind "$runtime" /runtime --ro-bind "$deps" /deps \
    --ro-bind "$(dirname "$probe")/runtime_types.py" /support/runtime_types.py \
    --ro-bind "$(dirname "$probe")/../../pythonstan/clients_and_eval/runtime_identity.py" /support/runtime_identity.py \
    --ro-bind "$src" /source --ro-bind "$probe" /probe.py \
    --bind "$out" /out --chdir /tmp /bin/bash --noprofile --norc -eu -c '
        cp -R /source /tmp/subject
        cd /tmp/subject
        export PYTHONPATH=/deps:/tmp/subject
        export OMP_NUM_THREADS=1 MAGICK_THREAD_LIMIT=1
        exec /runtime/bin/python3 -uPSB /probe.py "$1" "$2"
    ' capture "$uid" "$kind"
test -f "$out/observations.json" && test ! -L "$out/observations.json"

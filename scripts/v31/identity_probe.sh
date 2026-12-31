#!/usr/bin/env bash
set -eu
umask 077
uid=$1
[[ "$uid" == 46 ]] || exit 2
kind=$2
src=$3
deps=$4
out=$5
probe=$6
runtime=$(python -ISB -c 'import sys; assert sys.version_info[:2]==(3,12); print(sys.base_prefix)')
[[ "$runtime" != / && -x "$runtime/bin/python3" ]] || exit 2
mkdir "$out"
timeout -k 10s 1800s bwrap --unshare-all --die-with-parent --new-session \
    --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib --ro-bind /lib64 /lib64 \
    --proc /proc --dev /dev --tmpfs /tmp --clearenv \
    --setenv PATH /runtime/bin:/usr/bin:/bin --setenv HOME /tmp --setenv TZ UTC \
    --setenv LC_ALL C.UTF-8 --setenv PYTHONHASHSEED 0 --setenv GIT_CONFIG_NOSYSTEM 1 \
    --ro-bind "$runtime" /runtime --ro-bind "$deps" /deps \
    --ro-bind "$(dirname "$probe")/runtime_types.py" /support/runtime_types.py \
    --ro-bind "$(dirname "$probe")/class_evidence.py" /support/class_evidence.py \
    --ro-bind "$src" /source --ro-bind "$probe" /probe.py \
    --bind "$out" /out --chdir /tmp /bin/bash --noprofile --norc -eu -c '
        cp -R /source /tmp/subject
        cd /tmp/subject
        if [[ "$1" == 46 ]]; then
            # The upstream suite inspects its branch. This copy disappears on exit.
            git init --quiet --initial-branch=local-replication
            git -c user.name=Reproduction -c user.email=test@example.invalid \
                commit -q --allow-empty -m "Temporary fixture"
        fi
        exec /runtime/bin/python3 -PSB /probe.py "$1" "$2"
    ' capture "$uid" "$kind"
test -f "$out/observations.json" && test ! -L "$out/observations.json"

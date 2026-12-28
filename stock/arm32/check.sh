#!/bin/sh
# User-space reader and minimal boot compatibility report. No privileged operations.
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
umask 077
base=/mnt/us
out="$base/InkLab-AO5-$$"
mkdir "$out" || exit 1
exec >"$out/report.txt" 2>&1
echo 'InkLab stock test 1'
uname -rm
echo 'Kernel configuration'
if [ -r /proc/config.gz ] && command -v zcat >/dev/null 2>&1; then
    zcat /proc/config.gz | grep -E '^(# )?CONFIG_(KEXEC|KEXEC_FILE|KEXEC_CORE|ARM_LPAE|IKCONFIG_PROC)(=| is not set)' || echo 'No matching config'
else
    echo 'Build config unavailable'
fi
for item in /sys/kernel/kexec_loaded /sys/class/watchdog/watchdog0/timeout /sys/block/mmcblk0/size /sys/block/mmcblk0/queue/logical_block_size; do
    if [ -r "$item" ]; then
        printf '%s ' "$item"
        cat "$item"
    else
        echo "$item unavailable"
    fi
done
for dir in /sys/block/mmcblk0/mmcblk0p*; do
    [ -r "$dir/start" ] && [ -r "$dir/size" ] || continue
    printf 'partition %s %s %s\n' "${dir##*/}" "$(cat "$dir/start")" "$(cat "$dir/size")"
done
echo 'Reader'
if [ -x /usr/sbin/eips ]; then
    "$base/inklab-stock" --show 1 "$out/page.png"
else
    "$base/inklab-stock" --png 1 "$out/page.png"
fi
echo "Reader exit $?"
echo 'END InkLab'

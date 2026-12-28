#!/bin/sh
# Stock Linux telemetry while opening and closing Quick Settings.
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
umask 077
cd /mnt/us || exit 1
set -C
exec >Zero-PW7-73bf-report.txt 2>&1 || exit 1
echo "Zero PW7 quick v1"
uname -rm
stamp() {
    read -r seconds rest </proc/uptime
    printf '%s %s\n' "$1" "$seconds"
}
sample() {
    stamp "$1"
    grep -E '^(MemTotal|MemAvailable|MemFree|Cached|SwapFree):' /proc/meminfo
    for dir in /sys/class/power_supply/bd71827_bat; do
        [ -d "$dir" ] || continue
        for key in current_now voltage_now; do
            if [ -r "$dir/$key" ]; then
                read -r value <"$dir/$key"
                printf '%s/%s %s\n' "${dir##*/}" "$key" "$value"
            fi
        done
    done
    grep -Ei 'epdc|eink|epd|hwtcon|disp_rdma' /proc/interrupts
}
for field in name virtual_size bits_per_pixel; do
    if [ -r /sys/class/graphics/fb0/"$field" ]; then
        printf '%s ' "$field"
        cat /sys/class/graphics/fb0/"$field"
    fi
done
ticks() {
    read -r now rest </proc/uptime
    cs=$(( ${now%.*} * 100 + 1${now#*.} - 100 ))
}
ticks
stop=$((cs + 800))
i=0
while [ "$i" -lt 81 ] && [ "$cs" -lt "$stop" ]; do
    sample tick
    i=$((i+1))
    if command -v usleep >/dev/null 2>&1; then
        usleep 100000 || sleep 1
    else
        sleep 0.1 2>/dev/null || sleep 1
    fi
    ticks
done
stamp end
echo 'END Zero'

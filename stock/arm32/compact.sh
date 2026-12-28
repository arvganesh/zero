#!/bin/sh
# Optional stock Linux backup for the captured AO5 geometry only. No installation.
# Only an existing authorized reader may open the device. No permission changes.
# The four files contain private data. Shared storage exposes them to MTP clients.
PATH=/usr/bin:/bin:/usr/sbin:/sbin
LC_ALL=C
export PATH LC_ALL
umask 077
set -euC
if [ "$#" != 1 ]; then exit 2; fi
case "$1" in
    --check|--export) action=$1 ;;
    *) exit 2 ;;
esac
disk=/dev/mmcblk0
sys=/sys/block/mmcblk0
model=/sys/firmware/devicetree/base/model
mounts=/proc/mounts
shared=/mnt/us

stop() { printf 'Stopped because %s\n' "$1" >&2; exit 1; }
for tool in cat dd wc sha256sum tr df awk stat mktemp; do
    command -v "$tool" >/dev/null || stop 'missing stock utility'
done
[ "$(tr -d '\000' < "$model")" = 'MT8113 Bellatrix device for AO5' ] || stop 'wrong board'
[ -b "$disk" ] && [ ! -L "$disk" ] && [ "$(stat -c '%t:%T' "$disk")" = fc:0 ] ||
    stop 'wrong block device'
[ -r "$disk" ] || stop 'current user cannot read disk'
[ "$(cat "$sys/dev")" = '252:0' ] &&
    [ "$(cat "$sys/queue/logical_block_size")" = 512 ] &&
    [ "$(cat "$sys/size")" = 30777344 ] || stop 'wrong disk geometry'
partition() {
    p=$sys/mmcblk0p$1
    [ "$(cat "$p/dev")" = "252:$1" ] &&
        [ "$(cat "$p/start")" = "$2" ] &&
        [ "$(cat "$p/size")" = "$3" ] &&
        awk -v name="$4" '/^PARTNAME=/ { n++; if ($0 == "PARTNAME="name) ok++ }
            END { exit !(ok==1 && n==1) }' "$p/uevent" || stop 'partition mismatch'
}
partition 1 2048 26624 kernel
partition 2 28672 16384 wfm
partition 3 45056 2048 reserved0
partition 4 47104 2048 reserved1
partition 5 49152 1048576 persist
partition 6 1097728 32768 miscdata
partition 7 1130496 2097152 snapshot
partition 8 3227648 2621440 system
partition 9 5849088 1048576 cache
partition 10 6897664 23879647 userdata
[ -d "$shared" ] && [ ! -L "$shared" ] && [ -w "$shared" ] || stop 'shared storage unavailable'
awk -v dst="$shared" '$2 == dst { n++; if ($1=="fsp" && $3=="fuse.fsp" && $4 ~ /^rw,/) ok++ }
    END { exit !(ok==1 && n==1) }' "$mounts" || stop 'unexpected shared mount'
df -Pk "$shared" | awk 'NR==2 && $4 ~ /^[0-9]+$/ && $4 >= 32768 { ok=1 }
    END { exit !(ok && NR==2) }' || stop 'shared storage space unavailable'
if [ "$action" = --check ]; then
    printf 'AO5 metadata checks passed. No partition bytes read.\n'
    exit 0
fi

# No caller-supplied paths, no overwrites, no writes to the disk node.
# Capture failure leaves an incomplete folder without a valid receipt set.
out=$(mktemp -d "$shared/Zero-AO5-XXXXXX") || stop 'cannot create fresh folder'
cd "$out" || stop 'cannot enter fresh folder'
printf 'Collecting in %s\n' "${out##*/}"
raw() { dd if="$disk" bs="$1" skip="$2" count="$3" 2>/dev/null; }
source_sum() {
    # FD 3 goes directly to the command substitution, independent of the
    # pipe. Even a dd error after delivering the last byte breaks equality.
    { raw "$@" || printf 'failed\n' >&3; } | sha256sum
}
capture() {
    file=$1
    shift
    raw "$@" >"$file" || stop 'source read failed'
    [ "$(wc -c <"$file")" -eq "$(($1 * $3))" ] || stop 'incomplete region'
    saved=$(sha256sum <"$file") || stop 'file digest unavailable'
    reread=$(source_sum "$@" 3>&1) || stop 'source digest unavailable'
    [ "$saved" = "$reread" ] || stop 'source changed or reread failed'
    hash=${reread%% *}
    [ "${#hash}" -eq 64 ] || stop 'bad digest length'
    case "$hash" in *[!0-9a-f]*) stop 'bad digest' ;; esac
    printf '%s  %s\n' "$hash" "$file"
}

# Use 64 KiB units for the contiguous front regions. The tail is exactly
# 33 sectors at an offset beyond 4 GiB and needs large-file support.
a=$(capture mmcblk0.head.img 65536 0 16) || exit 1
b=$(capture mmcblk0p1.img 65536 16 208) || exit 1
c=$(capture mmcblk0p2.img 65536 224 128) || exit 1
d=$(capture mmcblk0.tail.img 512 30777311 33) || exit 1
printf '%s\n' "$a" "$b" "$c" "$d" >SHA256SUMS || stop 'receipt write failed'
printf 'Complete. Verify all five files independently on the Mac.\n'

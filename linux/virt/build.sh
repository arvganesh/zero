#!/usr/bin/env bash
# Build the GPL 5.15.41 kernel for a diskless ARMv7 QEMU virt guest.
set -euo pipefail
cd "$(dirname "$0")/../.."
export LC_ALL=C
work=target/gpl-virt
usage() {
    echo "usage: build.sh [virt|vendor|fixture|bootmgr|bootmgr-target|bootmgr-stock|bootmgr-store]" >&2
    exit 2
}
(( $# <= 1 )) || usage
profile=${1-virt}
case "$profile" in
    virt) output=out ;;
    fixture) output=fixture-out ;;
    vendor) output=vendor-out ;;
    bootmgr) output=bootmgr-out ;;
    bootmgr-target) output=bootmgr-target-out ;;
    bootmgr-stock) output=bootmgr-stock-out ;;
    bootmgr-store) output=bootmgr-store-out ;;
    *) usage ;;
esac
if [[ ! -e "$work/src" ]]; then
    python3 linux/virt/prepare.py "${GPL_ARCHIVE:-target/public-kernel.source}" \
        "${STOCK_CONFIG:-target/pw7-probe/results/InkLab-probe-22812/config.gz}"
fi
cd "$work"
mkdir -p "$output" tmp
export TMPDIR="$PWD/tmp"
# Keep Kbuild paths relative even if the checkout has spaces.
flags=(-C "$output" -f ../src/Makefile abs_srctree=../src abs_objtree=. CURDIR=.
       GENERIC_VDSO_DIR=../src/lib/vdso/ LOCALVERSION= ARCH=arm "-j${JOBS:-10}")
if [[ $(uname -s) == Darwin ]]; then
    export PATH="$PWD/shim:/opt/homebrew/opt/bison/bin:/opt/homebrew/bin:$PATH"
    export CLANG_MODULE_CACHE_PATH="$TMPDIR/modules"
    flags+=(CROSS_COMPILE=arm-none-eabi- LD=/opt/homebrew/bin/arm-none-eabi-ld
        'CC=/usr/bin/clang --target=armv7a-linux-gnueabi -march=armv7-a -marm'
        'CLANG_FLAGS=-fintegrated-as -Wno-unused-command-line-argument --target=armv7a-linux-gnueabi -Werror=unknown-warning-option -Werror=ignored-optimization-argument'
        HOSTCC=/usr/bin/clang 'HOSTCFLAGS=-I../shim -I/opt/homebrew/opt/openssl@3/include'
        HOSTLDFLAGS=-L/opt/homebrew/opt/openssl@3/lib 'KCFLAGS=-g0 -Wno-error' KAFLAGS=-g0)
else
    flags+=("CROSS_COMPILE=${CROSS_COMPILE:-arm-linux-gnueabihf-}")
fi
if [[ $profile == fixture ]]; then
    cp ../../linux/virt/amaro_fixture.c src/drivers/misc/zero_amaro.c
    rule='obj-$(ZERO_AMARO_TEST) += zero_amaro.o'
    grep -Fqx "$rule" src/drivers/misc/Makefile || printf '\n%s\n' "$rule" >> src/drivers/misc/Makefile
    flags+=(ZERO_AMARO_TEST=y)
fi
if [[ $profile == vendor ]]; then
    cp captured.config "$output/.config"
    bash src/scripts/config --file "$output/.config" -e ARCH_VIRT -e SERIAL_AMBA_PL011 \
        -e SERIAL_AMBA_PL011_CONSOLE -d KERNEL_LZO -e KERNEL_GZIP -d WERROR \
        --set-str LOCALVERSION '-zero-vendor'
    targets=(zImage modules)
    required=(MODULES ARCH_MEDIATEK)
else
    python3 ../../linux/virt/wake.py src
    cp ../../linux/virt/virt.config "$output/.config"
    if [[ $profile == fixture ]]; then
        bash src/scripts/config --file "$output/.config" -e NET -d NETDEVICES -d INET
    fi
    targets=(zImage)
    required=(SUSPEND NO_HZ_IDLE HIGH_RES_TIMERS CPU_IDLE RTC_DRV_PL031 DRM_VIRTIO_GPU DRM_FBDEV_EMULATION FRAMEBUFFER_CONSOLE VIRTIO_INPUT VIRTIO_MMIO INPUT_EVDEV)
    if [[ $profile == bootmgr-store || $profile == bootmgr-stock ]]; then
        bash src/scripts/config --file "$output/.config" -e RD_XZ
        required+=(RD_XZ)
    fi
    if [[ $profile == bootmgr ]]; then
        bash src/scripts/config --file "$output/.config" -e KEXEC -e VIRTIO_BLK \
            --set-str LOCALVERSION '-zero-bootmgr'
        required+=(KEXEC VIRTIO_BLK)
    elif [[ $profile == bootmgr-target ]]; then
        bash src/scripts/config --file "$output/.config" -e VIRTIO_BLK \
            --set-str LOCALVERSION '-zero-target'
        required+=(VIRTIO_BLK)
    elif [[ $profile == bootmgr-stock ]]; then
        bash src/scripts/config --file "$output/.config" -e VIRTIO_BLK \
            --set-str LOCALVERSION '-zero-stock'
        required+=(VIRTIO_BLK)
    elif [[ $profile == bootmgr-store ]]; then
        bash src/scripts/config --file "$output/.config" -e KEXEC -e VIRTIO_BLK \
            -e BLK_DEV_LOOP -e EXT4_FS --set-str LOCALVERSION '-zero-store'
        required+=(KEXEC VIRTIO_BLK BLK_DEV_LOOP EXT4_FS)
    fi
fi
make "${flags[@]}" olddefconfig
python3 src/scripts/diffconfig captured.config "$output/.config" > "$output/config.delta"
for option in ARCH_VIRT SERIAL_AMBA_PL011_CONSOLE AEABI VFP BLK_DEV_INITRD RD_GZIP \
              DEVTMPFS PROC_FS SYSFS TMPFS BINFMT_SCRIPT BINFMT_ELF "${required[@]}"; do
    grep -qx "CONFIG_$option=y" "$output/.config" || { echo "Missing $option" >&2; exit 1; }
done
make "${flags[@]}" "${targets[@]}"

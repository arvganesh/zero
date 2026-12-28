# PW7 kernel parity investigation

Amaro/AO5 · 5.20.3.0.2 build 5005950001 (ticket identification) · Linux 5.15.41-lab126

**Decision.** Keep the manager and full-OS acceptance tests separate. Both archived kernels contain executable symbols for all three enabled features dropped by normalization. No evidence here establishes that AO5 probes all three.

* **A — p1 manager handing off to the stock kernel.** Low direct dependency risk. The proposed initramfs needs MMC, loop, ext4, tmpfs and kexec. It runs no stock battery or dock jobs. After handoff the stock kernel supplies its own drivers. Still verify storage, handoff and power stability independently. This assumes a short manager session without dock-dependent power or charging policy.
* **B — stock userspace staying on the rebuilt kernel.** Hold for interface checks and an independently verified fallback. Battery identity, cycle accounting and dock events are at risk. Loss of percentage or charging is possible if the underlying power driver or its dependencies differ. The evidence does not establish that removing BATTERY_INFO alone disables charging. Startup waits for battery and touch events. No direct dock startup gate was found.

## What was compared

Read-only local analysis. No builds, hardware operations or execution of archived programs. See [reproduction notes](kernel-repro.md) lines 15–23 and 37–43 for archive identities and compiler context. The public source bundle is for **5.20.3.0.1 build 4996000002**. Exact-build source and toolchain availability remain vendor questions.

The ticket reports 12 diffconfig lines and a previous full Kconfig search. I did not rerun normalization. Three enabled options disappear, four disabled options disappear, three compiler/assembler/linker metadata fields change and two hidden CC_CAN_LINK probes appear. The latter five warrant toolchain tracking separately from driver coverage. Embedded config lines 2723, 2726–27 confirm BATTERY_INFO and both POGO_PIN_DOCK versions enabled. Lines 2301, 2912 and 3395–96 disable TOUCHSCREEN_GOODIX_BRL, THERMAL_UNSUPPORT_THROTTLE_CONTROL, LEDS_AW997x3 and LEDS_AMZN_BL.

Both 7,801,896-byte zImages yielded **20,351,356-byte flat ARM Images** via LZO. No stock ELF vmlinux or section table was recovered. Verified SHA-256 prefixes follow, with full hashes in the reproduction notes.

| Archive | zImage | Image | Embedded config (157,792 bytes) |
|---|---|---|---|
| dev, current reference | 71260c63882d | 602383217aad | f38dbf183d6e |
| stock, older OTA | 359297381697 | 32f5c355c3b2 | f38dbf183d6e |

Each Image yielded 42,669 kallsyms names in identical order (newline-joined SHA-256 `5e9dbb2a53758e2fca498272fcef2dbfff29b0faf0848f58af06f3b04d41b7b9`). This does not establish identical instructions. Counts below are per Image, case-insensitive substring matches, including repeats. Categories overlap.

| Pattern | Printable runs | Symbol names | Evidence |
|---|---:|---:|---|
| battery_info | 14 | 13 | battery_info_probe, read_nvmem_battery_info, write_nvmem_battery_info |
| pogo | 113 | 27 | pogo_dock_v1_probe, pogo_dock_v2_probe, both corresponding driver_init functions |
| dock | 58 | 14 | Includes unrelated dell_dock_mixer_init |
| charger | 55 | 14 | bd71827_charger_get_property, charger_hal_init |
| gauge | 6 | 2 | bd71827_sysfs_show_gauge and set_gauge |
| backlight | 51 | 26 | fp996x_backlight_init, consistent with BACKLIGHT_FP996x=y |
| thermal | 663 | 232 | gadc_thermal_probe, mtkthermal_init |
| goodix, aw997, amzn_bl or throttle_control | 0 | 0 | No positive evidence for the four disabled options |

The dev Image names `drivers/power/supply/battery_info.c` and `drivers/power/supply/pogo/pogo_v2/pogo_dock_v2.c`. Look for `amazon,pogo-dock`, `amazon,pogo-dock-v2`, `pogo,id-gpios` and `pogo,fault-gpios` in archived board descriptions. A diagnostic mentions defaulting cycle count to zero when battery_info_psy is missing. Another mentions POGO notifier registration failure. These are possible paths, not observed errors. Neither image yielded __initcall names. KALLSYMS_ALL is off (config lines 227–29). Driver init functions alone cannot prove initcall order, successful binding or module availability.

## Archived userspace

Paths below are relative to `/private/tmp/inklab-rootfs-dump/etc/etc`. The dump has 512 regular files and no loose .ko (including compressed suffixes), .dtb, .dtbo, .dts or .dtsi files found. Treat it as partial. No runtime log establishes the actual probe sequence.

* **Battery gate.** `upstart/battery.conf:4–15` waits for display_ready and mounted_userstore, runs the helper and then emits battery_ready. `upstart/system_setup.conf:1` requires that event and loaded_touch among others. `upstart/system_monitor.conf:1` watches failed battery jobs. At `upstart/battery:27–31,55–75,89–100,107–145` the helper derives directories from KDB. A missing battery directory normally skips with success. With valid readings below 4% or at most 3460 mV it can wait while charging or request poweroff. Missing individual files in an existing directory can instead cause numeric test errors. Neither automatic success nor inevitable failure follows.
* **Interface mismatch to resolve first.** The zlib stream at byte 96 of `kdb.src.sqsh` contains `/sys/class/power_supply/` paths for `battery_info/{authentic,serial_number}`, `bd71827_bat/{capacity,voltage_now,current_now,battery_cycle,charging}` and `bd71827_ac/online`. It also contains `/sys/devices/platform/pogo-dock-v2/pogo_accessory` and `/sys/class/thermal/thermal_zone0/temp`. The helper reads battery_capacity, battery_voltage and connected under derived directories. Those first two literal names had zero printable matches in either Image. Resolve actual key mappings, aliases and units before relying on this helper. Raw stream strings do not map keys to active board values.
* **Other consumers.** `upstart/powerd.conf:4–15` starts powerd after lab126 and battstressd with respawn. `upstart/ota-update.conf:48–76` checks charge for updates. `udev/rules.d/60-powerdtest.rules:1–2` names max77696-battery for testing. It does not identify the AO5 gauge. No direct pogo or dock event dependency surfaced in the inspected jobs or rules.
* **Touch and lighting.** `upstart/touch.conf:7–10` emits loaded_touch only on helper success. `upstart/touch:6–18,46–58,95–110` branches by board and detection, including goodix_core, gt9xx_ts, focaltech_tp and Parade paths. Config includes modular Parade, FTS and ILI211X. A successful helper alone cannot establish working input. `upstart/langpicker.conf:27` checks frontlight capability. No specific dependency on the disabled LED or thermal options was found.

## Public source comparison

I streamed the nested Linux archive using Python tarfile and searched the power, LED, thermal, touchscreen, ARM DTS and related header trees, then checked selected function names across drivers. No battery_info_probe, battery_info_psy or matching pogo driver surfaced in the power tree. Pogoplug board names are unrelated. A differently named implementation remains possible. There are concrete partial matches under `drivers/`.

* `power/supply/bd71827-power.c:3240` references the gauge handlers. `power/supply/charger-hal.c:135,154` defines and registers charger_hal_init. These are useful comparison points for basic power support.
* `video/backlight/fp996x_bl.c:610` defines fp996x_backlight_init. No equivalence to AW997x3 or AMZN_BL is established. Generic thermal functionality likewise says nothing about the dropped throttle option.
* `input/touchscreen/Kconfig:388` has TOUCHSCREEN_GOODIX. More specifically, `input/touchscreen/GT9895/Makefile:3–10` builds gt9895.o as a module with goodix_brl objects. Thus BRL source exists despite the missing menu symbol. Inclusion in the product build and AO5 use remain open.

## Reproduce the observations

Run from InkLab. This is the in-memory scan used above, with offsets specific to these two hashes. The LZO stream starts at 17544. I located the token table via the NUL-separated decimal digits and ascending 256-entry little-endian token index at 0xd970b8. The marker checks validate every 256th name boundary. Do not reuse these offsets on rebuilds.

```sh
python3 - <<'PY'
import gzip,hashlib,re,struct,subprocess,pathlib
for k in ('dev','stock'):
 z=pathlib.Path('/tmp/inklab-fit/kernel-'+k+'.bin').read_bytes()
 p=17544+38
 while int.from_bytes(z[p:p+4],'big'): p+=12+int.from_bytes(z[p+4:p+8],'big')
 a=subprocess.check_output(['lzop','-dc'],input=z[17544:p+4])
 c=gzip.decompress(a.split(b'IKCFG_ST')[1].split(b'IKCFG_ED')[0])
 for x in (z,a,c):print(k,len(x),hashlib.sha256(x).hexdigest())
 ss=re.findall(rb'[ -~]{4,}',a)
 for pat in [b'battery_info',b'pogo',b'dock',b'charger',b'gauge',b'goodix|aw997|amzn_bl|throttle_control|battery_capacity|battery_voltage',b'backlight',b'thermal']:
  h=[s for s in ss if re.search(pat,s,re.I)]
  print(pat,len(h),h[:2])
 u=lambda i:struct.unpack_from('<I',a,i)[0]
 tokens=a[0xd96d6c:0xd970b8].split(b'\0')
 pos=0xd167d0
 names=[]
 for j in range(u(pos-4)):
  if j%256==0: assert pos-0xd167d0==u(0xd96ad0+j//256*4)
  n=a[pos]
  names.append(b''.join(tokens[t] for t in a[pos+1:pos+1+n])[1:])
  pos+=1+n
 print(hex(pos),len(names),hashlib.sha256(b'\n'.join(names)).hexdigest())
 for pat in [b'battery_info',b'pogo',b'dock',b'charger',b'gauge',b'goodix|aw997|amzn_bl|throttle_control',b'backlight',b'thermal',b'__initcall']:
  h=[s for s in names if re.search(pat,s,re.I)]
  print(pat,len(h),[s for s in h if re.search(b'init|probe|bd718',s)][:12])
PY
```

I also used `strings -a /tmp/inklab-fit/kernel-image.bin`, find, rg and numbered script listings. The following focused checks include the KDB data stream (the original scan tried zlib headers throughout the file).

```sh
r=/private/tmp/inklab-rootfs-dump
find "$r" -type f | wc -l
find "$r" -type f | grep -Ei '\.ko(\.|$)|\.dtbo?$|\.dtsi?$' || test "$?" -eq 1
rg -in 'battery_ready|loaded_touch|pogo|dock|goodix|frontlight|thermal|battery' "$r/etc/etc/upstart" "$r/etc/etc/udev"
cat -n "$r/etc/etc/upstart/battery"
python3 - <<'PY'
import pathlib,re,zlib
d=pathlib.Path('/private/tmp/inklab-rootfs-dump/etc/etc/kdb.src.sqsh').read_bytes()
print(*re.findall(rb'/sys/[ -~]+',zlib.decompress(d[96:])),sep='\n')
PY
```

For a narrower repeat of the source search use the same nested archive without extracting files to disk.

```sh
python3 - <<'PY'
import tarfile
bundle='target/source-bundles/Kindle_src_5.20.3.0.1_4996000002.tar.gz'
terms=b'battery_info_probe battery_info_psy pogo_dock pogo_notifier amazon,pogo bd71827_sysfs_show_gauge charger_hal_init fp996x_backlight_init goodix_brl'.split()
with tarfile.open(bundle,'r|gz') as outer:
    for m in outer:
        if m.name != 'gplrelease/linux-5.15.tar.gz': continue
        with tarfile.open(fileobj=outer.extractfile(m),mode='r|gz') as inner:
            for f in inner:
                if not f.isfile() or not f.name.startswith(('drivers/power/supply/', 'drivers/video/backlight/', 'drivers/input/touchscreen/')): continue
                for i,line in enumerate(inner.extractfile(f),1):
                    if any(t in line for t in terms): print(f.name,i,line.strip())
        break
PY
```

## Priorities and acceptance evidence

1. **P0 · OS integration owner.** Obtain the complete matching offline rootfs, module inventory, board description and archived startup logs. Resolve KDB keys to values and check whether the helper actually sees its expected filenames and units. Identify enabled compatible nodes and consumers of battery identity, dock events and charging state. Require a trace from driver to node to job for battery_ready and loaded_touch. With a complete archive and SquashFS tools, use the read-only checks below.
2. **P0 · Kernel owner.** In separate future build directories follow kernel-repro.md lines 176–180 for baseline and A. Save normalized configs, build logs, unstripped ELF, System.map, modules and Image for each. Explain all y/m changes including KEXEC_CORE. Compare the two builds with each other and the dev names and printable strings above. Check power callbacks, initcall membership, module vermagic and symbol versions. Compare ELF text/data sizes between builds. Stock section sizes and exact initcall placement need a matching map or ELF. Raw byte or size differences alone cannot isolate driver changes.
3. **P1 · Astra/vendor liaison.** Request build 5005950001 source, patches, compiler revision, Kconfig and Makefile wiring, board selection, module list and map. Ask which AO5 variants bind each dock, who exports battery_info and whether cycle accounting, charging limits or powerd require it. Confirm whether GT9895 ships separately.
4. **P1 · Validation owner, separately authorized only.** Prefer archived observations. If later permitted, compare a read-only stock /proc/config.gz hash, /proc/modules, bound drivers, power_supply attribute names, thermal zones and startup logs. Before any full-OS trial require a known working stock fallback and independently verified recovery procedure. Stop on absent or implausible power/temperature readings, lost charge detection, stalled events, daemon respawns or unusable input. Check dock events separately where applicable. No trial, reboot or device write is part of this investigation.

Future offline commands assume ROOT points to a complete extracted rootfs and BASE and A to the two ARM build output directories. Use the build toolchain's CROSS_COMPILE prefix.

```sh
unsquashfs -ll "$ROOT/etc/kdb.src.sqsh" | grep -Ei 'charger|pogo|battery'
find "$ROOT" -type f | grep -Ei '\.ko(\.|$)|\.dtbo?$|modules\.(dep|alias)'
rg -in 'battery_ready|loaded_touch|batinfo|pogo|bd71827|powerd' "$ROOT/var/log"
diff -u "$BASE/.config" "$A/.config"
for out in "$BASE" "$A"; do
  "${CROSS_COMPILE}size" -A "$out/vmlinux" | grep -E 'text|data|init'
  "${CROSS_COMPILE}nm" -n "$out/vmlinux" | grep -Ei '__initcall|battery_info|bd71827|pogo|charger_hal'
  strings -a "$out/arch/arm/boot/Image" | grep -Ei 'batinfo|battery_info|pogo|bd71827'
done
```

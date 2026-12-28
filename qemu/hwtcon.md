# AO5 display in the ARM32 emulator

Run `python3 amaro.py check` from Zero. The guest validates its live
device tree before enabling the MMU. The [guest driver](../src/bin/hwtcon.rs)
and [QEMU device](hw/display/amaro-hwtcon.c) implement a narrow direct-MMIO
path for this sample reader. Both were developed from the same observations.
A successful test demonstrates agreement between them. A physical panel
requires further work.

The [diskless grayscale comparison](../docs/cross-display.md) also checks the full native interface against a second emulator with MDP writeback, including page and bookmark taps, sleep and wake.

## Optional simulated front light

The [interactive reader](../docs/front-light.md) opts in with `amaro-hwtcon.frontlight-offset=0x400100` or `0x6400100` for the relocated guest. The offset is relative to the simulated RAM base. Other locations are rejected. Without the property, the display keeps its original grayscale behavior.

The model samples an aligned little-endian 32-bit word at refresh completion. Bits 31–16 hold `0x5a4c`, bits 15–8 hold warmth and bits 7–0 hold brightness. Levels above 24 or an unknown tag give the unlit result. The next word is a separate reader preference, invisible to the display. Its upper 12 bits hold `0x5a4`. Four five-bit fields from low to high hold light brightness, light warmth, dark brightness and dark warmth. The [Mac monitor](frontlight.py) reads this word without injecting input.

The illustrative white points are RGB (160, 160, 160) in ambient light, (255, 255, 255) at full cool brightness and (255, 224, 183) at full warm brightness. Interpolation changes only the visible RGB surface. Y4 ink remains unchanged. No FP9967 register behavior is modeled.

## Evidence

The live tree names two HWTCON windows at 0x14000000 and 0x15000000,
each 64 KiB. Only the first is modeled. Its epd child reports a monochrome
1272 × 1696 panel with dual_mode = 1. The pipeline reservation starts at
0x44600000 and spans 16 MiB on this unit. See the [live map](ao5-live.csv).

The register interpretation comes from the local MediaTek Linux source
under `drivers/misc/mediatek/hwtcon_v2/`. The following locations describe
the reference sequence.

| Source | Evidence used |
|---|---|
| hal/hwtcon_reg.h | Register offsets and block layout |
| hwtcon_fb.c, lines 1622–1637 and hal/hwtcon_wf_lut_config.h | Waveform area and working buffer offsets |
| hal/hwtcon_pipeline_config.c, lines 362–415, 536–747 and 1060–1100 | RDMA, WDMA, rectangle, pitch and pipeline trigger |
| hwtcon_driver.c, lines 257–348 and IRQ handlers around 931, 999 and 1075 | Dual passes and completion sources |
| hal/hwtcon_wf_lut_config.c, lines 637–645, 919–962 and 1474–1502 | LUT slots, paired coordinates and activation |
| hal/hwtcon_dpi_config.c and hal/hwtcon_tcon_config.c | Output enable and global timing controls |

## What is exercised

1. SVC 4 accepts a bounded frame ticket from the reader. The kernel maps
   the MMIO pages and 0x41000000–0x413fffff scratch area into the panel service. Packed
   monochrome expands into one luminance byte per pixel. Grayscale copies the selected frame into the same
   [non-cacheable staging area](../docs/dma.md) before submission. QEMU requires the source span to fit in one
   accessible bank.
2. Each job uses two working buffer addresses. The first is 0x44d00000,
   7 MiB into the reservation. The second follows 1272 × 1696 × 2 bytes
   later. QEMU validates the addresses and captures the two images privately.
   The guest cannot access the reserved memory as ordinary RAM.
3. The driver submits LUT IDs 2 and 3. For each pass it waits on the kernel
   interrupt broker, clears WDMA status and acknowledges the event. The second LUT region starts one panel height below the first.
   The sample uses slots 2/3 for full updates and 10/11 for partial updates.
4. Activating the shadow registers and enabling output schedules a virtual
   timer. At completion, the model expands the upper nibble of each luminance
   byte to 0–255 in steps of 17 inside the rectangle. The display task waits
   for both completion events and checks their status registers.

| Event | DT SPI | GIC INTID | Status offset |
|---|---:|---:|---|
| Working buffer ready | 172 | 204 | 0xa004 |
| Frame complete | 184 | 216 | 0x4008 |
| LUT release | 183 | 215 | 0x4d58 |

The [device test](tests/qtest/inklab-epd-test.c) exercises invalid DMA,
bounds, an incomplete pair, the timer boundary, status clearing, quantized
pixels, source changes after capture and unchanged neighboring pixels.
The [reader test](test_arm32.py) also covers boot failures, page turns,
both pixel formats and shutdown.

The [refresh failure trials](../docs/panel-recovery.md) mask virtual interrupts and remove completion flags. The driver waits at most two seconds for the first scan event and 200 ms for the other. A missed signal requires exact latched status. Ambiguous status stops the reader before the next checkpoint.

## Bellatrix4 comparison

The [second emulator test](native-entry.md#cross-checking-the-reader-on-bellatrix4)
uses the other HWTCON window at 0x15000000. The optional `bellatrix-mdp`
build maps only the mutex, RDMA and WROT pages for the panel service. Its
frame transfer takes 1272 × 1696 Y8 pixels from the frame pool and writes
them into a separate DMA-only surface at 0x41400000. The guest rejects
reservations overlapping the extra 4 MiB window. Stock Linux uses part
of this memory. Never run this build over the installed kernel.

The shared [Sangria and Amaro model](https://github.com/katadelos/qemu/blob/8e2b371ddf45231f499e320dff6cc53e16847952/hw/display/mt8113_hwtcon.c#L274-L306)
expects consecutive plane addresses one panel's worth of bytes apart.
The original Zero model expects twice that distance. Set dual mode
before submitting either plane so the first update is committed as a pair.
With MDP alone, the first frame stayed white and the next seven matched.
With both changes, all eight matched. The comparison uses synchronous
virtual writeback and identity DMA. Real panel power, timing, waveforms,
cache maintenance and IOMMU programming are outside this test.

## Limits

The model defaults to identity DMA. The [translated mode](../docs/iova.md) checks a fixed input window and two work addresses. Both modes assume coherent RAM, clocks and panel power.
It consumes identical images for both passes and omits actual working
buffer packing, waveform data, temperature compensation and optical effects.
The stock IOMMU, command queue, image processing, remaining interrupts
and second HWTCON window are absent. The 100 µs default is a test parameter.
Overriding `-global amaro-hwtcon.refresh-ns=...` changes the virtual timer.
The benchmark label assumes the default. No physical refresh times were
measured. The driver is for this QEMU machine only.

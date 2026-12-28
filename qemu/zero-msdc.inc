/* SPDX-License-Identifier: GPL-2.0-or-later */
/* A trace-only observer for the generated AO5 disk's immutable p8. */
#define ZERO_P8_START 1652555776ULL
#define ZERO_P8_END   2994733056ULL

static void zero_p8_begin(MTKMSDCState *s, unsigned cmd, uint32_t arg)
{
    uint64_t pos = (uint64_t)arg * 512;
    s->zero_p8_offset = 0;
    if ((cmd == 17 || cmd == 18) && pos >= ZERO_P8_START && pos < ZERO_P8_END) {
        s->zero_p8_offset = pos;
        qemu_log("zero_p8 cmd %u %" PRIu64 " %u\n",
                 cmd, pos, s->transfer_remaining);
    }
}

static void zero_p8_check(MTKMSDCState *s, hwaddr addr, unsigned len,
                          const uint8_t *data)
{
    uint64_t pos = s->zero_p8_offset;

    if (!pos) {
        return;
    }
    s->zero_p8_offset += len;
    /* Restrict readback to the board's DRAM window. On the legacy board
     * its first page includes a 32-bit-only display register bank. */
    if (s->transfer_write || len > (1U << 20) || pos + len > ZERO_P8_END ||
        addr < 0x40000000ULL || addr >= 0x80000000ULL ||
        len > 0x80000000ULL - addr) {
        qemu_log("zero_p8 invalid\n");
        return;
    }
    g_autofree uint8_t *sample = g_malloc(len);
    MemTxResult tx = dma_memory_read(&address_space_memory, addr, sample,
                                     len, MEMTXATTRS_UNSPECIFIED);
    bool ok = tx == MEMTX_OK && !memcmp(data, sample, len);
    g_autofree char *hex = g_compute_checksum_for_data(G_CHECKSUM_SHA256, data, len);

    qemu_log("zero_p8 dma %" PRIu64 " %" PRIu64 " %u %u %s\n",
             pos, (uint64_t)addr, len, (unsigned)ok, hex);
}

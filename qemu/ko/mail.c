// Only for the disposable AArch64 Linux service in the amaro32 simulator.
// The shared 4 MiB window is outside both kernels' normal memory allocators.
typedef unsigned int u32;
extern int open(const char *, int, ...);
extern int close(int);
extern void *mmap(void *, unsigned long, int, int, int, long);
extern void *memcpy(void *, const void *, unsigned long);
static u32 *words;
static u32 load(int i) { return __atomic_load_n(words + i, __ATOMIC_ACQUIRE); }
static void store(int i, u32 x) { __atomic_store_n(words + i, x, __ATOMIC_RELEASE); }

int connect_room(u32 initial_focus) {
    int fd = open("/dev/mem", 2);
    if (fd < 0) return -1;
    int virt = open("/proc/device-tree/reserved-memory/zero@46000000/no-map", 0);
    words = mmap(0, 4 << 20, 3, 1, fd, virt >= 0 ? 0x46000000 : 0x50000000);
    if (virt >= 0) close(virt);
    close(fd);
    if (words == (void *)-1) return -2;
    if (!load(0)) store(30, initial_focus);
    store(0, 1);
    return 0;
}
u32 sleeping(void) { return load(49); }
u32 focus(void) { return load(30); }
u32 request(void) { return load(1); }
void begin_book(u32 id) {
    store(3, load(4));
    store(2, 0);
    store(7, 0);
    store(11, 0);
    store(32, 0);
    for (int i = 20; i <= 29; i++) store(i, 0);
    store(5, id);
}
// One selection at a time. The native reader acknowledges word 32 after
// copying the term and its location. Never issue unaligned device accesses.
void save_word(const unsigned char *term, u32 len, const unsigned char *xp, u32 n, u32 page) {
    if (load(32) || !len || len > 64 || !page || page > 65535) return;
    if (n > 256 || !xp || *xp != '/') n = 0;
    for (u32 i = 0; i < 64 + n; i += 4) {
        u32 value = 0;
        for (u32 j = i; j < i + 4; j++) {
            u32 byte = j < len ? term[j] : (j >= 64 && j < 64 + n ? xp[j - 64] : 0);
            value |= byte << (8 * (j - i));
        }
        store(320 + i / 4, value);
    }
    store(33, len);
    store(34, n);
    store(32, page);
}
// The command ring publishes the completed vocabulary row before requesting
// a jump. A saved XPointer survives a type size change or margin adjustment.
u32 word_location(u32 slot, char *out) {
    u32 id = load(5);
    out[0] = 0;
    if (!id || id > 32 || slot >= 48) return 0;
    u32 row = 0x280000 / 4 + (id - 1) * 4096 + 4 + slot * 84;
    u32 len = load(row + 3);
    if (len > 256) return 0;
    for (u32 i = 0; i < len; i++)
        out[i] = (char)(load(row + 20 + i / 4) >> ((i % 4) * 8));
    out[len] = 0;
    return load(row);
}
void finish_book(u32 id) {
    store(5, 0);
    u32 expected = id;
    if (__atomic_compare_exchange_n(words+1, &expected, 0, 0, __ATOMIC_SEQ_CST, __ATOMIC_ACQUIRE))
        store(6, id);
}
// Publish completion only after the previous event's changes are visible.
void processed(u32 ready) {
    store(28, ready);
    store(29, load(3));
}
u32 next_touch(void) {
    u32 tail = load(3);
    if (tail == load(4)) return 0;
    u32 event = load(64 + (tail & 63));
    store(3, tail + 1);
    return event;
}
// Words 12..75 would overlap the touch ring. Text lives at words 128
// (reported position) and 256 (requested position) in the control page.
u32 resume_value(u32 i) { return i < 3 ? load(16 + i) : 0; }
void resume_anchor(char *out) {
    u32 len = resume_value(2);
    if (len > 256) len = 0;
    // Device mappings require aligned accesses even for a short final word.
    for (u32 i = 0; i < len; i++)
        out[i] = (char)(load(256 + i / 4) >> ((i % 4) * 8));
    out[len] = 0;
}
void reading_page(u32 n, u32 count, u32 font, const char *xp, u32 len) {
    if (!n || n > count || count > 65535 || font < 12 || font > 255) return;
    if (len > 256 || !xp || xp[0] != '/') len = 0;
    u32 seq = load(11);
    store(11, seq + 1);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    for (u32 i = 0; i < len; i += 4) {
        u32 value = 0;
        for (u32 j = 0; j < 4 && i + j < len; j++)
            value |= (u32)(unsigned char)xp[i + j] << (8 * j);
        store(128 + i / 4, value);
    }
    store(12, len);
    store(10, font);
    store(9, count);
    store(7, n);
    store(11, seq + 2);
}
void present(const void *pixels, int chapter_left, u32 height) {
    if (height != 1600 && height != 1696) return;
    u32 seq = load(2);
    store(2, seq + 1);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    store(8, (u32)chapter_left);
    store(31, height);
    memcpy(words + 1024, pixels, 1272 * height);
    store(2, seq + 2);
}

// Small display state and a separate sequence-locked JSON snapshot. The
// notebook at offset 0x220000 follows even the 1272x1696 framebuffer.
void reading_tools(u32 spacing, u32 margin, u32 weight, u32 face, u32 count, u32 marked) {
    store(20, spacing);
    store(21, margin);
    store(22, weight);
    store(23, face);
    store(24, count);
    store(25, marked);
}
void reading_notes(const unsigned char *data, u32 len) {
    u32 seq = load(26);
    store(26, seq + 1);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    if (len <= 262144) {
        for (u32 i = 0; i < len; i += 4) {
            u32 value = 0;
            for (u32 j = 0; j < 4 && i + j < len; j++)
                value |= (u32)data[i + j] << (8 * j);
            store(0x88000 + i / 4, value);
        }
    }
    store(27, len);
    store(26, seq + 2);
}

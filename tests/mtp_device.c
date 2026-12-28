// Test double. Links directly against mtp_pull.c instead of libmtp.
// Any unexpected protocol operation (including any write) fails to link.
#define _DARWIN_C_SOURCE
#define _GNU_SOURCE
#include <assert.h>
#include <stdbool.h>
#include <libmtp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static LIBMTP_mtpdevice_t device;
static LIBMTP_devicestorage_t store, extra;
static LIBMTP_error_t error;
static int opened, released, root, docs, allocated, reads[7], failed;

static char *parts[] = {NULL, NULL, "mmcblk0.head.img", "mmcblk0p1.img", "mmcblk0p2.img",
                        "mmcblk0.tail.img", "SHA256SUMS"};

static FILE *sample(unsigned id) {
    char path[4096];
    assert(id >= 2 && id <= 6);
    int n = snprintf(path, sizeof path, "%s/%s", getenv("FAKE_BATCH"), parts[id]);
    assert(n > 0 && (size_t)n < sizeof path);
    return fopen(path, "rb");
}

static bool mode(const char *key) { return !strcmp(getenv("SCENARIO"), key); }
void LIBMTP_Init(void) { puts("init"); }
LIBMTP_error_number_t LIBMTP_Detect_Raw_Devices(LIBMTP_raw_device_t **out, int *n) {
    *out = calloc(2, sizeof **out);
    (*out)->device_entry.vendor_id = 0x1949;
    (*out)->device_entry.product_id = mode("other") ? 0x9982 : 0x9981;
    *n = mode("many") ? 2 : 1;
    return LIBMTP_ERROR_NONE;
}
LIBMTP_mtpdevice_t *LIBMTP_Open_Raw_Device_Uncached(LIBMTP_raw_device_t *raw) {
    assert(raw && !opened++);
    puts("open");
    return &device;
}
char *LIBMTP_Get_Friendlyname(LIBMTP_mtpdevice_t *d) {
    assert(d == &device);
    if (mode("identify-error")) failed = 1;
    return strdup(mode("model") ? "Kindle Scribe" : "Kindle Paperwhite");
}
int LIBMTP_Get_Storage(LIBMTP_mtpdevice_t *d, int sort) {
    assert(!sort);
    d->storage = &store;
    store.id = 9;
    if (mode("storage-error")) failed = 1;
    if (mode("two")) store.next = &extra;
    return 0;
}
void LIBMTP_Clear_Errorstack(LIBMTP_mtpdevice_t *d) { (void)d; failed = 0; }
LIBMTP_error_t *LIBMTP_Get_Errorstack(LIBMTP_mtpdevice_t *d) {
    (void)d; return failed ? &error : NULL;
}
static LIBMTP_file_t *entry(int id, char *name, LIBMTP_file_t *next) {
    LIBMTP_file_t *f = calloc(1, sizeof *f);
    ++allocated;
    f->storage_id = mode("foreign") ? 4 : 9;
    f->item_id = id;
    f->filename = name;
    f->filesize = mode("huge") ? 32*1024*1024 : 10007;
    f->filetype = id == 1 ? LIBMTP_FILETYPE_FOLDER : LIBMTP_FILETYPE_UNKNOWN;
    f->next = next;
    return f;
}
LIBMTP_file_t *LIBMTP_Get_Files_And_Folders(LIBMTP_mtpdevice_t *d, uint32_t s, uint32_t p) {
    assert(d == &device && s == 9 && !released);
    if (p == LIBMTP_FILES_AND_FOLDERS_ROOT) {
        assert(!root++);
        if (mode("compact")) return entry(1, "Zero-AO5-ABC123", NULL);
        return entry(1, "documents", entry(2, "report.txt", NULL));
    }
    assert(p == 1 && !docs++);
    if (mode("compact")) {
        LIBMTP_file_t *head = NULL;
        for (unsigned i = 2; i <= 6; ++i) {
            FILE *source = sample(i);
            if (!source) continue;
            assert(fseek(source, 0, SEEK_END) == 0);
            head = entry(i, parts[i], head);
            head->filesize = (uint64_t)ftell(source);
            fclose(source);
        }
        return head;
    }
    if (mode("list")) failed = 1;
    LIBMTP_file_t *dup = mode("duplicate") ? entry(4, "book.EPUB", NULL) : NULL;
    return entry(3, "book.epub", entry(mode("alias") ? 3 : 4, "log.txt", dup));
}
void LIBMTP_destroy_file_t(LIBMTP_file_t *f) { --allocated; free(f); }
int LIBMTP_Get_File_To_Handler(LIBMTP_mtpdevice_t *d, uint32_t id, MTPDataPutFunc put,
                              void *ctx, LIBMTP_progressfunc_t cb, const void *user) {
    assert(d == &device && opened && !released && id >= 2 && id <= (mode("compact") ? 6u : 4u) && !cb && !user);
    int pass = ++reads[id];
    assert(pass <= 2);
    puts("read");
    if (mode("compact")) {
        unsigned char buffer[64003];
        const char *fault = getenv("FAKE_FAULT");
        FILE *source = sample(id);
        assert(source);
        size_t n;
        while ((n = fread(buffer, 1, sizeof buffer, source))) {
            if (fault && id == 6 && pass == 2) {
                if (!strcmp(fault, "drop")) { fclose(source); return -1; }
                if (!strcmp(fault, "short")) --n;
                if (!strcmp(fault, "change")) buffer[n-1] ^= 1;
            }
            uint32_t got;
            if (put(NULL, ctx, n, buffer, &got) || got != n) { fclose(source); return -1; }
        }
        assert(!ferror(source));
        fclose(source);
        return 0;
    }
    unsigned char data[10008];
    memset(data, (int)id, sizeof data);
    uint32_t n = 10007;
    if (id == 3 && pass == 2) {
        if (mode("disconnect")) return -1;
        if (mode("error")) failed = 1;
        if (mode("short")) --n;
        if (mode("long")) ++n;
        if (mode("different")) ++data[10006];
        if (mode("race")) assert(mkdir("batch", 0700) == 0);
    }
    uint32_t got;
    if (pass == 2) return put(NULL, ctx, n, data, &got);
    assert(put(NULL, ctx, 500, data, &got) == 0 && got == 500);
    return put(NULL, ctx, n-500, data+500, &got);
}
void LIBMTP_Release_Device(LIBMTP_mtpdevice_t *d) {
    assert(d == &device && opened && !released++ && !allocated);
    if (mode("compact")) {
        FILE *log = fopen("fake.log", "wx");
        assert(log);
        fprintf(log, "%d %d %d %d %d %d %d %d %d\n", opened, released, root, docs,
                reads[2], reads[3], reads[4], reads[5], reads[6]);
        fclose(log);
    }
    puts("release");
}

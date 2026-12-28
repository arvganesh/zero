// Read selected PW7 shared files twice in one libmtp session. No device writers.
// macOS (renamex_np) or Linux (renameat2). See docs/PW7-MTP-for-DeepSeek.md.
#define _DARWIN_C_SOURCE
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <libmtp.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

// Match usb_status.py's local clock. Only use fixed labels and batch indices.
// No additional USB probes, retries, device identifiers or file paths.
static void trace_stage(const char *stage, int index) {
    const char *flag = getenv("ZERO_MTP_TRACE");
    if (!flag || strcmp(flag, "1")) return;
    struct timespec now;
    struct tm local;
    char stamp[32];
    if (clock_gettime(CLOCK_REALTIME, &now) || !localtime_r(&now.tv_sec, &local) ||
        !strftime(stamp, sizeof stamp, "%Y-%m-%dT%H:%M:%S", &local)) return;
    fprintf(stderr, "%s.%03ld MTP %s", stamp, now.tv_nsec / 1000000L, stage);
    if (index) fprintf(stderr, " %d", index);
    fputc('\n', stderr);
    fflush(stderr);
}

enum { MAX_FILES = 32, MAX_FOLDERS = 64, MAX_TOTAL = 32 * 1024 * 1024 };
struct folder { uint32_t id; LIBMTP_file_t *entries; };
struct session {
    LIBMTP_mtpdevice_t *dev;
    uint32_t store;
    struct folder cache[MAX_FOLDERS];
    unsigned used;
};
struct item {
    const char *name;
    LIBMTP_file_t *entry;
    FILE *file;
};

// Only command-line basenames are used on the Mac. Never take a local
// filename or a path component from device metadata.
static bool valid(const char *name) {
    if (!*name || *name == '.' || strlen(name) > 255 || strpbrk(name, "/:\\")) return false;
    for (; *name; ++name)
        if ((unsigned char)*name < 32 || *name == 127) return false;
    return true;
}

static bool prepare(struct item *items, int count, int dir, char **paths) {
    for (int i = 0; i < count; ++i) {
        const char *path = paths[i];
        if (!*path || strlen(path) >= 1024) return false;
        char copy[1024];
        strcpy(copy, path);
        char *rest = copy;
        while (rest)
            if (!valid(strsep(&rest, "/"))) return false;
        const char *slash = strrchr(path, '/');
        const char *name = slash ? slash + 1 : path;
        for (int j = 0; j < i; ++j)
            if (!strcasecmp(name, items[j].name)) return false;
        int fd = openat(dir, name, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
        if (fd < 0) return false;
        items[i].name = name;
        items[i].file = fdopen(fd, "w+b");
        if (!items[i].file) { close(fd); return false; }
    }
    return true;
}

static LIBMTP_file_t *listing(struct session *s, uint32_t parent) {
    for (unsigned i = 0; i < s->used; ++i)
        if (s->cache[i].id == parent) return s->cache[i].entries;
    if (s->used == MAX_FOLDERS) return NULL;
    LIBMTP_Clear_Errorstack(s->dev);
    trace_stage("list", (int)s->used + 1);
    LIBMTP_file_t *list = LIBMTP_Get_Files_And_Folders(s->dev, s->store, parent);
    s->cache[s->used++] = (struct folder){parent, list};
    return LIBMTP_Get_Errorstack(s->dev) ? NULL : list;
}

static LIBMTP_file_t *resolve(struct session *s, const char *path) {
    char copy[1024];
    strcpy(copy, path); // checked by prepare()
    char *rest = copy;
    uint32_t parent = LIBMTP_FILES_AND_FOLDERS_ROOT;
    while (rest) {
        const char *name = strsep(&rest, "/");
        LIBMTP_file_t *found = NULL;
        for (LIBMTP_file_t *f = listing(s, parent); f; f = f->next) {
            if (f->filename && !strcasecmp(f->filename, name)) {
                if (found || strcmp(f->filename, name)) return NULL;
                found = f;
            }
        }
        if (!found || found->storage_id != s->store || !found->item_id ||
            found->item_id == LIBMTP_FILES_AND_FOLDERS_ROOT ||
            (found->filetype == LIBMTP_FILETYPE_FOLDER) != (rest != NULL)) return NULL;
        if (!rest) return found;
        parent = found->item_id;
    }
    return NULL;
}

struct stream { FILE *file; uint64_t remaining; bool compare, failed; };

static uint16_t receive(void *params, void *ctx, uint32_t size,
                        unsigned char *data, uint32_t *put) {
    (void)params;
    struct stream *st = ctx;
    *put = 0;
    if (st->failed || size > st->remaining) goto fail;
    if (st->compare) {
        unsigned char buf[8192];
        for (uint32_t pos = 0; pos < size;) {
            size_t n = size - pos;
            if (n > sizeof buf) n = sizeof buf;
            if (fread(buf, 1, n, st->file) != n || memcmp(buf, data + pos, n)) goto fail;
            pos += (uint32_t)n;
        }
    } else if (size && fwrite(data, 1, size, st->file) != size) goto fail;
    st->remaining -= size;
    *put = size;
    return LIBMTP_HANDLER_RETURN_OK;
fail:
    st->failed = true;
    return LIBMTP_HANDLER_RETURN_ERROR;
}

static bool pull(struct session *s, struct item *items, int count, char **paths) {
    trace_stage("identify", 0);
    char *friendly = LIBMTP_Get_Friendlyname(s->dev);
    bool ok = friendly && strstr(friendly, "Kindle Paperwhite");
    free(friendly);
    if (!ok || LIBMTP_Get_Errorstack(s->dev)) return false;
    trace_stage("storage", 0);
    if (LIBMTP_Get_Storage(s->dev, 0) || LIBMTP_Get_Errorstack(s->dev) || !s->dev->storage ||
        s->dev->storage->next || !s->dev->storage->id) return false;
    s->store = s->dev->storage->id;
    uint64_t left = MAX_TOTAL;
    for (int i = 0; i < count; ++i) {
        trace_stage("resolve", i+1);
        LIBMTP_file_t *f = resolve(s, paths[i]);
        if (!f || f->filesize > left) {
            fprintf(stderr, "Cannot uniquely resolve item %d within size limit.\n", i+1);
            return false;
        }
        for (int j = 0; j < i; ++j)
            if (items[j].entry->item_id == f->item_id) return false;
        items[i].entry = f;
        left -= f->filesize;
    }
    for (int i = 0; i < count; ++i) {
        FILE *file = items[i].file;
        LIBMTP_file_t *f = items[i].entry;
        for (int pass = 0; pass < 2; ++pass) {
            struct stream st = {file, f->filesize, pass != 0, false};
            LIBMTP_Clear_Errorstack(s->dev);
            trace_stage(pass ? "verify" : "read", i+1);
            int rc = LIBMTP_Get_File_To_Handler(s->dev, f->item_id, receive, &st, NULL, NULL);
            if (rc || LIBMTP_Get_Errorstack(s->dev) || st.failed || st.remaining || ferror(file)) {
                fprintf(stderr, "Item %d failed on read %d (libmtp %d).\n", i+1, pass+1, rc);
                return false;
            }
            if (!pass) trace_stage("local-sync", i+1);
            if (!pass && (fflush(file) || fsync(fileno(file)) || fseek(file, 0, SEEK_SET)))
                return false;
        }
    }
    return true;
}

static bool run(struct item *items, int count, char **paths) {
    LIBMTP_raw_device_t *raw = NULL;
    struct session s = {0};
    int n = 0;
    trace_stage("detect", 0);
    LIBMTP_Init();
    if (!LIBMTP_Detect_Raw_Devices(&raw, &n) && n == 1 && raw &&
        raw->device_entry.vendor_id == 0x1949 && raw->device_entry.product_id == 0x9981) {
        trace_stage("open", 0);
        s.dev = LIBMTP_Open_Raw_Device_Uncached(raw);
    }
    bool ok = false;
    if (s.dev) {
        ok = pull(&s, items, count, paths);
        trace_stage(ok ? "verified" : "failed", 0);
        for (unsigned i = 0; i < s.used; ++i) {
            LIBMTP_file_t *f = s.cache[i].entries;
            while (f) {
                LIBMTP_file_t *next = f->next;
                f->next = NULL;
                LIBMTP_destroy_file_t(f);
                f = next;
            }
        }
        trace_stage("release", 0);
        LIBMTP_Release_Device(s.dev);
        trace_stage("released", 0);
    }
    free(raw);
    return ok;
}

int main(int argc, char **argv) {
    if (argc < 4 || argc > MAX_FILES + 3 || strcmp(argv[1], "--pull") || !valid(argv[2])) {
        fprintf(stderr, "Usage: mtp-pull --pull NEW-FOLDER REMOTE-PATH [REMOTE-PATH ...]\n");
        return 2;
    }
    struct stat sb;
    if (!lstat(argv[2], &sb) || errno != ENOENT) {
        fprintf(stderr, "Choose an unused destination name in this directory.\n");
        return 2;
    }
    umask(077);
    char tmp[] = ".pw7-partial-XXXXXX";
    if (!mkdtemp(tmp)) return 1;
    int dir = open(tmp, O_DIRECTORY | O_RDONLY | O_NOFOLLOW);
    struct item items[MAX_FILES] = {0};
    int count = argc - 3;
    bool ok = dir >= 0 && prepare(items, count, dir, argv+3) && run(items, count, argv+3);
    for (int i = 0; i < count; ++i)
        if (items[i].file && fclose(items[i].file)) ok = false;
#ifdef __APPLE__
    if (ok && renamex_np(tmp, argv[2], RENAME_EXCL)) ok = false;
#else
    if (ok && renameat2(AT_FDCWD, tmp, AT_FDCWD, argv[2], RENAME_NOREPLACE)) ok = false;
#endif
    if (!ok) {
        for (int i = 0; i < count; ++i)
            if (items[i].name) unlinkat(dir, items[i].name, 0);
        if (rmdir(tmp)) perror("Incomplete batch cleanup");
        fprintf(stderr, "Batch stopped. No output published.\n");
    }
    if (dir >= 0) close(dir);
    trace_stage(ok ? "published" : "stopped", 0);
    if (ok) printf("Verified %d file(s) with two reads in one session.\n", count);
    return ok ? 0 : 1;
}

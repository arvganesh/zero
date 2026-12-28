# DeepSeek handoff · Kindle Paperwhite 7 MTP on macOS

**Use one libmtp process and one open device handle for the whole batch.** The Mac shell ran a local file-transfer program. We had no SSH, ADB, serial console or USB keepalive. MTP exposed the shared files under `/mnt/us`. It did not provide a shell or raw disk access.

The owner has a 2026 Paperwhite 7 (Amaro/AO5), reported firmware 5.20.3.0.2, Véra, Apple Silicon macOS, Homebrew libmtp 1.1.23 and OpenMTP. Device tests are paused. This handoff is for planning and offline development. Wait for the owner to resume physical tests before connecting to the reader.

The [compact backup example](compact-backup.md) shows a five-file download with one connection, two reads per file and an independent receipt check. The simulated framework user lacked permission to create the source backup. No device test is pending.

## Short prompt for DeepSeek

> Work offline until I resume device tests. Use `stock/mtp_pull.c` as the single-session download example. Prepare the entire batch first. Use one uncached libmtp handle to resolve paths, transfer and verify, then release it once. Avoid a separate probe. For disconnects, correlate `ZERO_MTP_TRACE=1` with `python3 usb_status.py --watch`. Distinguish the last successful read from the release and local publication steps. After reconnecting, discover object IDs again and verify existing results before considering a retry. MTP only transfers shared files. Keep private data local.

## What the MTP root means

An upload to shared storage cannot be assumed to create an ext4 root entry. The [5.20.3 firmware configuration](user-store.md#why-an-mtp-upload-is-insufficient) binds a subdirectory named `edata` to `/mnt/base-us`. FUSE then presents `/mnt/us`. The owner reports 5.20.3.0.2, so the archived configuration is a comparison. Zero's simulated loader rejects the older feature set before opening a file. Dragging a kernel file into the transfer window supplies no verified boot path.

## Why the next command may fail

The Kindle sometimes went back to charging after a single operation. We also saw a rejected MTP rename. We did not record a USB protocol trace proving the cause. The [saved Linux log](usb-device.md) contains 20 USB gadget resets and seven returns to device mode. The counts cover that saved session. They cannot identify which host command caused a given reset. Zero’s [private emulator transfer](usb-books.md) uses USB Ethernet and does not implement stock MTP.

The installed library's supported-device table returned `0x18008106` for USB `1949:9981`. Its generic product label was “Kindle Scribe 32GB” even though the device itself reported Kindle Paperwhite. That ID is shared. The [libmtp 1.1.23 table](https://github.com/libmtp/libmtp/blob/v1.1.23/src/music-players.h#L3654-L3655) assigns [flags including FORCE_RESET_ON_CLOSE](https://github.com/libmtp/libmtp/blob/v1.1.23/src/device-flags.h#L314-L320). The [close routine](https://github.com/libmtp/libmtp/blob/v1.1.23/src/libusb1-glue.c#L1977-L1986) calls `libusb_reset_device` when that flag is set.

That makes a reset on exit a likely explanation for **command A succeeds, command B cannot find the Kindle**. It does not establish why an active transfer might stall. Batching avoids intermediate closes. The final close can still reset USB.

## When physical transfers resume

1. Wake the Kindle, connect a data cable and choose USB file transfer. Quit OpenMTP and other MTP clients before using libmtp. Only connect the intended MTP device.
2. From the `inklab` project directory, use `python3 usb_status.py --watch` in another terminal if needed. This samples the Mac's USB registry every half second without opening MTP. Stop with Control-C. A changed registry entry suggests re-enumeration. A visible interface alone does not prove the MTP session is usable.
3. Skip a separate `mtp-detect` or `mtp-files` preflight. Put discovery, listing, transfer and verification in the same process. Prepare the local files before opening the session.
4. If the Kindle returns to charging, stop using the old handle. Reconnect in file-transfer mode and resolve all storage and object IDs afresh. Check whether an interrupted upload actually arrived before retrying. Never replay a mutation blindly.

### Download by path in one session

The [Mac download helper](../stock/mtp_pull.c) resolves paths, downloads and verifies the whole batch with one open handle. Its only device operations are discovery, identification, directory listings and file reads. Closing libmtp can still trigger a reset. The helper has been compiled against Homebrew libmtp and tested with a [fake device](../tests/mtp_device.c). Physical validation is pending.

To build and run the [offline tests](../tests/test_mtp_pull.py) from the Zero project directory, use the commands below. The tests link the fake device directly, so they cannot contact USB.

```sh
mkdir -p target
cc -std=c11 -O2 -Wall -Wextra -Werror stock/mtp_pull.c -o target/mtp-pull $(pkg-config --cflags --libs libmtp)
python3 tests/test_mtp_pull.py -v
```

**Only after the owner resumes physical tests**, use exact shared-storage paths with forward slashes and no leading slash. The example assumes those two files already exist. Replace their names with the files you intend to retrieve. Choose a trusted private local working directory outside the project and cloud sync. The first argument after `--pull` is a new folder name inside that directory.

```sh
# Start in the Zero project directory.
tool="$PWD/target/mtp-pull"
work="$(mktemp -d "$HOME/PW7-local.XXXXXX")" &&
  (cd "$work" && "$tool" --pull batch report.txt documents/notes.txt) &&
  printf 'Verified files in %s/batch\n' "$work"
```

* Connect only the intended Paperwhite. The helper checks the USB ID, friendly name and single storage. Those checks cannot distinguish two Paperwhites with the same labels.
* Choose 1–32 files totaling at most 32 MiB and up to 64 directory listings including root. Folder components and filenames must be non-hidden. Use unique basenames, since the output folder is flat. The helper refuses ambiguous matches, duplicate object IDs and existing destinations.
* After resolving all paths, it reads each file twice. The two streams must match in length and contents. This verifies repeatable reads. A source checksum would provide an independent check. Keep the source files unchanged throughout the transfer.
* A failed or interrupted read stops the batch with no automatic retry. A successful run publishes the whole private folder at once. An abrupt process kill can leave a hidden `.pw7-partial-*` directory. Treat it as incomplete. Reconnect and resolve paths again. No download grants permission to delete the originals.

### Finding when a connection drops

To enable the optional trace when transfers resume, put `ZERO_MTP_TRACE=1` directly before `"$tool"` in the example above. Run the USB registry watcher in another terminal. Both use the Mac’s local clock with millisecond timestamps. The watcher samples twice per second, so a brief reset can escape detection.

The helper prints stage names and batch indices to standard error. It omits paths, serial numbers, object IDs and file contents from its trace. Other software, including libmtp itself, may print identifying information. Review logs before sharing them. Tracing adds no device operations.

| Last event or sequence | Interpretation |
| --- | --- |
| `detect` or `open` followed by `stopped` | No usable session opened. Check the transfer screen, number of attached devices and ownership by other clients. |
| `list 2` | The second uncached directory listing began. A cached lookup needs no new USB request. |
| `verify 2` then `failed` | The second file did not pass its repeat read. Check the error line and the registry timeline. A mismatch can occur without a disconnect. |
| `verified` → `release` → `released` → `published` | All files matched before closing. The new local directory is available even if the Kindle re-enumerated during close. |
| `release` without `released` | The last recorded call entered libmtp cleanup. Wait for completion before starting another client. A truncated log alone cannot prove a reset. |
| `verified` then `stopped` | Check local file close or destination conflicts. The helper did not publish the batch. |

### Two downloads with known object IDs

The following is an example only. Replace 123 and 456 with current MTP object IDs and choose unused local destinations. The comma between source and destination is required. Avoid commas in the paths. Inspect both results because the tool returns the last operation's status. See the [argument splitter](https://github.com/libmtp/libmtp/blob/v1.1.23/examples/connect.c#L35-L46) and [single-session command loop](https://github.com/libmtp/libmtp/blob/v1.1.23/examples/connect.c#L103-L155).

```sh
mtp-connect --getfile '123,first.txt' --getfile '456,second.txt'
```

For discovery followed by transfer, use the C approach below. A shell script that runs several separate `mtp-*` programs still creates separate sessions.

## Writing a custom libmtp client

The previous session-specific programs are references only. Several modes delete and replace files. Do not run them as generic sync tools. The bundled download helper uses `LIBMTP_Get_File_To_Handler` to compare the second stream. The table below also covers earlier clients that used file descriptors or uploaded files.

| Stage | Exact operation |
| --- | --- |
| Open once | Call `LIBMTP_Init()`, then `LIBMTP_Detect_Raw_Devices(&raw, &n)`. Check success, exactly one device and the expected vendor/product IDs. Open `LIBMTP_Open_Raw_Device_Uncached(&raw[0])` once. |
| Identify | Check `LIBMTP_Get_Friendlyname(dev)` for Kindle Paperwhite. Call `LIBMTP_Get_Storage(dev, 0)`, require exactly one storage, and retain `dev->storage->id`. Stop on ambiguity. |
| Find folders | Clear the error stack, then call `LIBMTP_Get_Files_And_Folders(dev, store, LIBMTP_FILES_AND_FOLDERS_ROOT)`. Inspect the error stack to distinguish an empty listing from failure. Find a unique folder named `documents` and list its `item_id` for children. |
| Download | Use the selected object's `item_id` with `LIBMTP_Get_File_To_File_Descriptor` into a new private temporary file. Check the return code and expected byte count before publishing to an unused local path. |
| Upload a new file | Reject duplicate or conflicting names. Allocate `LIBMTP_new_file_t()`. Set `filename` to a heap-owned basename, `filesize` to the local byte count, `storage_id` to the discovered store, `parent_id` to the folder object ID, and `filetype` appropriately. Our generic files used `LIBMTP_FILETYPE_UNKNOWN`. Call `LIBMTP_Send_File_From_File(dev, local_path, file, NULL, NULL)`. |
| Verify before closing | Obtain the returned `file->item_id`, download it to a separate temporary file using the same handle, and compare length and every byte with the original. Matching existing content can be skipped. Stop on mismatches. |
| Finish | On error capture the operation, return code and `LIBMTP_Dump_Errorstack(dev)` before cleanup. Free lists and metadata. Call `LIBMTP_Release_Device(dev)` once for the open handle on all exit paths. |

**Root ID detail** — on this setup root listing used `LIBMTP_FILES_AND_FOLDERS_ROOT` (`0xffffffff`). Uploading to the shared root used `parent_id = 0`. Uploading into `documents` used the folder's actual object ID. Device paths such as `/mnt/us/documents` are not Mac mount paths.

## Keep transfer and execution separate

For the earlier diagnostic the owner unplugged USB, launched the existing PW7Dump entry on the Kindle, waited for it to finish, then reconnected in file-transfer mode. The next Mac session enumerated the new result folder and fetched the report. An ordinary uploaded shell script did not appear as a runnable book. A successful upload establishes file transfer only.

If a transfer drops **mid-command**, record whether it happened during open, listing, upload, readback or release. Compare the timestamp to the registry watcher. If the interface remained visible, check client ownership and the exact libmtp error. If it disappeared, check the Kindle’s transfer screen, cable and direct USB port. Do not infer an idle timeout, failed cable or bad firmware from one symptom. Redact serial numbers, personal filenames and book contents from shared logs.

Local references from the workspace root are `pw7-diagnostics/transfer.c`, `inklab/target/zero-quick/link.c` and `inklab/usb_status.py`. Keep private captures local. This handoff does not require any firmware, boot or partition changes.

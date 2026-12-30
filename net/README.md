# Zero offline Ethernet and Bluetooth

This independent Rust library exercises a read-only HTTP catalog request over IPv4 and TCP. Its own Cargo workspace keeps it out of the microkernel and reader builds. Two independent Ethernet interfaces exchange ARP requests and replies, then IPv4/TCP traffic inside one process. Neither endpoint opens an OS socket. No traffic leaves the process.

The library builds with `#![no_std]` and uses caller-owned buffers, fixed stack storage and a simulated clock. The host example uses `std` for stdin and stdout. It accepts 1 to 512 bytes of UTF-8, serves the supplied catalog in memory and writes the bytes received by the client, preserving whitespace. The transport checks the HTTP status, media type and byte count. JSON and OPDS schema validation belong to the caller.

## Run on the Mac

Run from the Zero root. The initial dependency fetch requires access to crates.io unless the packages are already cached. The cross-build uses the installed Rust target `armv7a-none-eabi`.

```sh
cargo fetch --locked --manifest-path net/Cargo.toml
cargo test --offline --locked --manifest-path net/Cargo.toml
cargo run --offline --locked --manifest-path net/Cargo.toml --example bluetooth
cargo build --offline --locked --manifest-path net/Cargo.toml --release --target armv7a-none-eabi
printf '%s' '{"metadata":{"title":"Zero"},"publications":[]}' |
  cargo run --offline --locked --quiet --manifest-path net/Cargo.toml --example catalog
```

## Try real shelf metadata

After the initial dependency fetch, run `python3 -m qemu.catalog samples` or supply a local Zero library directory. The [adapter](../qemu/catalog.py) makes one small catalog page per EPUB and checks the exact bytes received from the Rust client. It passes only title, author and a relative link. Links are illustrative and cannot fetch books. Pages over 512 bytes are rejected. No profile, notes or book contents enter the transport.

## Driver interfaces

[Ethernet](src/ethernet.rs) provides a smoltcp device with one receive slot and one transmit slot. The transport calls `Port::inject` with an Ethernet frame, polls the interface and drains `Port::take_tx`. A full transmit slot holds up receive processing so the stack can send its reply. Each slot stores up to 1,514 bytes including the Ethernet header, excluding the frame check sequence. The catalog uses synthetic MACs and 192.0.2.1 and 192.0.2.2. Link loss after a partial response leaves the output untouched.

[Bluetooth](src/bluetooth.rs) handles one HCI Read Local Version Information request on a dedicated H4 event stream. A transport would send `READ_VERSION` once and pass each byte to `VersionRequest::poll` with monotonic milliseconds, calling with `None` on idle timer ticks. The absolute deadline applies even while other events arrive. A completed or failed request is terminal. The [example](examples/bluetooth.rs) supplies a synthetic controller reply. No scan, pairing or audio profile is implemented.

## Scope

- `fetch_catalog(out)` retrieves a built-in sample. `transfer_catalog(input, out)` uses the supplied metadata. Both return the received body and the number of packets transmitted. Failures leave the output buffer untouched.
- The client requests only `GET /catalog.json`. The peer returns a single HTTP/1.0 response. Small 96-byte socket buffers force the sample across several TCP windows. The exchange runs for at most 2,000 simulated 5 ms steps.
- Tests cover data crossing multiple windows, multibyte text, maximum size, malformed or truncated responses, insufficient output space and a fully disconnected link.
- The ARM build produces a library. Tests run on the host. Physical radio integration still needs [PW7 transport evidence](../docs/radios.md). Neither a WMT-to-H4 mapping nor a Wi-Fi frame interface is established. The probe has no USB driver, hardware clock integration, TLS, external server, filesystem access, EPUB download or reader UI. Following a catalog link and saving a book remain separate tasks.

This crate pins [smoltcp 0.12.0](https://crates.io/crates/smoltcp/0.12.0) with its default features disabled. It uses the [smoltcp TCP socket API](https://docs.rs/smoltcp/0.12.0/smoltcp/socket/tcp/struct.Socket.html) and enables only `medium-ethernet`, `proto-ipv4` and `socket-tcp`.

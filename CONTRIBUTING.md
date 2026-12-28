# Development and release checklist

The project root for these commands is the **inklab** directory. Its parent contains a different application. Keep the projects separate.

## Local checks

Use Rust 1.90 or newer, Python 3.11+ with OpenSSL, Node with Playwright for the optional browser checks, Chrome and QEMU ARM64. No JavaScript packages are required by the reader itself. For the browser suite, the tested development dependency is Playwright 1.66.1. Install locally if needed with `npm install --no-save --package-lock=false playwright@1.66.1`.

```sh
make check
make web
make browser
make bench
```

The transfer tests open temporary loopback-only listeners. The optional [phone and QR checks](docs/transfer.md) also need local Chrome and, for the QR test, macOS Swift. The tests write only generated publications and throwaway profiles. When changing a guest, compare repeated runs against the archived dataset with the same traces. Record the revision, console logs, tool versions and conditions. The archive test flags guest edits until the evidence is deliberately refreshed.

## Review before sharing

- [ ] Choose a project license and confirm copyright holders and contributor terms. No project-wide license is assigned automatically. The dependency notices cover those packages only.
- [ ] Review [third-party notices](THIRD_PARTY.md) and the [rendering engine options](docs/engines.md). Revisit obligations before incorporating KOReader, CREngine or another library. Those projects are research references only.
- [ ] Verify the package allowlist in package_source.py and inspect every archive entry. Exclude test kernels, native binaries, personal book content, serial numbers, build caches and local credentials. Use the standalone project directory as the future repository root.
- [ ] Document support status and reporting contacts. Read [the security notes](SECURITY.md). Avoid claims about battery life, optical refresh latency or PW7 installation without matching hardware tests.
- [ ] Run an independent build from a clean source archive and compare the generated reader. Check the Windows, Mac and Linux paths before offering cross-platform support.

Nothing in the local build, tests or packager creates a GitHub repository, uploads a book or publishes a release.

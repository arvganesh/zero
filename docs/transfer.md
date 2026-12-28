# Send one book to Zero

The wireless inbox moves one local EPUB or UTF-8 text file to a Mac. The reader and the receiver run independently. The receiving Mac stores the book under **Downloads → Zero Inbox**. Use the reader’s file picker to open it. Files stay there until you remove them.

## Pair two devices

Run these commands from the `inklab` directory with Python 3.11+ and the OpenSSL command-line tool. The receiver uses Python’s standard library, no cloud account or background daemon.

1. On a trusted home network, find the Mac’s Wi-Fi address in System Settings → Wi-Fi → Details → TCP/IP. Replace the example address below with that private IPv4 address.

   ```sh
   python3 transfer.py --lan 192.168.1.42
   ```

   On macOS with Swift developer tools installed, add `--qr` to that command to display a scannable link in your terminal. The optional QR uses Apple Core Image locally. The code contains the pairing secret. Keep it out of screen recordings and shared terminals. A wide terminal with color and block glyph support works best.

   For a same-Mac test, use `python3 transfer.py`. It binds only to 127.0.0.1. The LAN option listens only on the address supplied. It accepts private IPv4 addresses in 10/8, 172.16/12 or 192.168/16. No port forwarding is needed or recommended.

2. The receiving terminal displays a private one-use link and a SHA-256 certificate fingerprint. Keep the terminal open and the link private. Transfer the link intact, including everything after the hash, using a channel you trust. Anyone who has the link and can reach the receiver can submit a book until it expires.

3. **From a second computer**, copy `transfer.py` to that computer, run the following command and paste the link into the hidden prompt. Use this method when possible. The sender checks the fingerprint from the link and validates the HTTPS connection before transmitting credentials or file contents.

   ```sh
   python3 transfer.py --send "/path/to/your book.epub"
   ```

   **From a phone**, open the link in a browser on the same trusted network. Each pairing generates a self-signed certificate. Check the presented certificate’s SHA-256 fingerprint against the Mac terminal before loading the page. Cancel if you cannot verify the full fingerprint or the browser blocks the certificate. Use the computer sender instead. Do not install a root certificate or change global TLS settings. When verified, tap **Choose a file** and **Send to Mac**.

4. The receiver exits after one saved file or five minutes. Ctrl+C cancels a pending session. To send another book, start a new pairing. If the connection breaks, check the destination before resending.

## Boundaries

- This is a personal prototype for trusted networks. Keep it off public Wi-Fi and the public internet. Python documents the limited hardening of its [HTTP server](https://docs.python.org/3/library/http.server.html).
- A fresh [random token](https://docs.python.org/3/library/secrets.html) and TLS identity are generated each run. The browser reads the token from the [URL fragment](https://developer.mozilla.org/en-US/docs/Web/URI/Reference/Fragment), clears it from the current address bar, and uses an authorization header. The receiver disables request logging. Terminal scrollback, clipboard history and link-sharing apps can retain the pairing secret. Protect the link accordingly.
- Browser clients authenticate the server manually. The Python client uses the supplied certificate fingerprint plus [TLS verification](https://docs.python.org/3/library/ssl.html). Neither protects against a substituted link from an untrusted channel.
- The upload route requires the pairing credential, exact origin, host, format and size. It accepts up to **12 MiB** per book. Transfer timeouts and worker limits bound concurrent requests. Malformed requests can still interrupt a session.
- Text must be nonempty UTF-8 without NUL characters. The receiver checks for an EPUB container signature, including the [required first uncompressed mimetype entry](https://www.w3.org/TR/epub-33/). The service never extracts archives, renders markup or automatically opens files. A valid signature does not guarantee a safe book. Import trusted files only.
- The server chooses a fresh filename and writes with owner-only permissions. Its only public page is the upload form. There is no file listing or book download route. This follows selected [OWASP file upload recommendations](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html). There is no malware scanner, disk encryption layer, account infrastructure or Kindle-side firmware installation.
- If the inbox already exists and is shared with other accounts or is a symlink, the receiver refuses to start. Check the directory locally before changing any permissions.

## Reproduce the checks

```sh
python3 -m unittest discover -s tests -p test_transfer.py -v
```

Tests bind only to loopback and use temporary folders. To include a 360-pixel mobile viewport upload in headless Chrome, install Playwright for Node and Chrome locally, then run the same command prefixed with `INKLAB_TRANSFER_BROWSER=1`. The browser test limits trust to the temporary test server's certificate key.

On a Mac with Swift, add `INKLAB_TRANSFER_QR=1` for an independent QR check. It encodes a dummy link, reconstructs the terminal glyphs as pixels and checks that Apple Vision decodes exactly the original link. Both optional checks can run together.

```sh
INKLAB_TRANSFER_QR=1 INKLAB_TRANSFER_BROWSER=1 python3 -m unittest discover -s tests -p test_transfer.py -v
```

The mobile test uses a 360 × 780 Chrome viewport and an isolated trust exception for that test key. A successful test confirms the upload interaction over loopback. It cannot establish whether a particular phone permits certificate verification or whether Wi-Fi client isolation blocks transfers on your network.

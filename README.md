# YuNi Bridge

YuNi Bridge is a two-way file transfer tool for local networks. Run a lightweight Python service on a computer, then connect phones, tablets, and other computers through a browser or the Android app. Connected devices appear automatically in each other's device lists.

## Local network mode

1. Double-click the local launch batch file.
2. Your computer's browser opens `http://127.0.0.1:53317`.
3. Connect your phone to the same Wi-Fi network and open the phone access address shown on the computer.
4. Select a device and files, then send them. The receiving device can download or delete files from its inbox.

Files received by the computer are kept in `received/date/transfer-id/`. Files waiting to be downloaded by mobile devices are kept in `received/.device-inboxes/` and remain available after the service restarts.

If your phone cannot connect, allow Python through the Windows Firewall on private networks and check that Wi-Fi client isolation is disabled.

## Remote mode

1. Double-click the remote launch batch file and wait for the window to show a public `trycloudflare.com` address.
2. Share that address with the other device. A phone can connect over mobile data or any Wi-Fi network.
3. On the first connection, enter the six-digit pairing code shown on the computer page or in the launch window.
4. A successful pairing starts a temporary remote session. The pairing code changes immediately.

The public address uses a temporary Cloudflare Quick Tunnel. It stops working when the remote launch window closes, and a new address is generated at the next launch. Remote sessions and authorization are automatically removed after 10 minutes without activity. Reconnecting requires a new pairing code. Active sessions store only a SHA-256 credential digest, never the plaintext key.

## Android app

The installable APK is included in the package files. On first launch, enter the local or public address shown on the computer. The Android Back button returns to the address settings page, where you can reconnect after the computer's IP address changes.

## Features

- Two-way transfers between computers, phones, and tablets
- Automatic registration, heartbeats, and removal of offline devices on the local network
- Multiple files, relative folder paths, and Unicode filenames
- Live upload progress, failure messages, and checks that the destination device is online
- Persistent inboxes, individual file downloads, and bulk deletion
- Device renaming, mobile layouts, and a Progressive Web App shell
- Android file selection, saved server addresses, and external downloads
- Path cleanup, receiver authentication, and an 8 GB per-transfer upload limit

## Verification

Run these commands from the project directory:

```powershell
python -m unittest discover -s tests -v
node --check js/app.js
python -m py_compile backend/server.py
```

The Android build tools and download caches are stored in `H:\yuni-cache`. The project uses the Android SDK on drive H through `android/local.properties`.

The top Liquid Glass switch takes inspiration from the pure CSS glass layering in [kevinbism/liquid-glass-effect](https://github.com/kevinbism/liquid-glass-effect) (MIT License). The switch itself was rewritten for this project as a two-part liquid slider.

## Author

Czy — Teenage developer · Shiyan, Hubei, China

## License

This project is released under the MIT License. You may develop, modify, or distribute derivative works, provided that the original copyright notice is retained.

## Disclaimer

This project is provided for technical exchange and open-source learning. Do not use it for commercial or private purposes that violate applicable laws, regulations, or public morality.

## Support

If you support the open-source vision of YuNi Bridge and would like to support its future development, donations are welcome through the following channels.

**USDT**

- TRC20: `TBQ7mRU18cEKv1ABwwSbNrgyyBhczAtGks`
- BSC: `0xfa21c5a56231680a0b655c3be9d81242764f7c21`

<img width="1242" height="1686" alt="USDT donation QR code" src="https://github.com/user-attachments/assets/bb9c5653-5a84-44d3-b92e-5e5bea1588fe" />

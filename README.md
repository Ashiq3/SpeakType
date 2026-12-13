<div align="center">

<img src="docs/logo.png" alt="VoiceBeam" width="280">

# VoiceBeam

**Speak on your phone. Typed on your PC.**

Talk on your Android phone, and the words appear in the open window on your
Windows PC — over your own Wi-Fi at home. No cloud. No account. No copying
with the clipboard.

[![CI](https://github.com/Ashiq3/voicebeam/actions/workflows/ci.yml/badge.svg)](https://github.com/Ashiq3/voicebeam/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Ashiq3/voicebeam)](https://github.com/Ashiq3/voicebeam/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

[Easy start](#easy-start-just-3-steps) · [How it works](#how-it-works-in-30-seconds) ·
[Build it yourself](#build-it-yourself) · [Problems?](#problems-and-easy-fixes) ·
[All documents](#all-documents)

</div>

## Screenshots

| Talk screen | Listening | Windows dashboard |
|---|---|---|
| <img src="docs/screenshots/dark-home.png" width="260"> | <img src="docs/screenshots/dark-listening.png" width="260"> | <img src="docs/screenshots/desktop-dark.png" width="420"> |
| <img src="docs/screenshots/light-home.png" width="260"> | <img src="docs/screenshots/dark-settings.png" width="260"> | <img src="docs/screenshots/desktop-light.png" width="420"> |

---

## Easy start (just 3 steps)

You need: a **Windows 10/11 PC**, an **Android 8.0 or newer** phone, and
**both devices on the same Wi-Fi network**.

### Step 1 — Install on the PC

1. Download the latest files from
   [**Releases**](https://github.com/Ashiq3/voicebeam/releases/latest):
   `VoiceBeam.exe` (Windows, from the latest tagged release),
   `app-debug.apk` and `app-release.apk` (Android, from the rolling
   `latest` release), plus `SHA256SUMS.txt`.
2. Run `VoiceBeam.exe` on the PC.
3. The first time, Windows asks to let phone connections through the
   firewall. Click **Yes** and confirm the administrator prompt. This is
   normal — the rule opens only VoiceBeam's port, and only from local-subnet devices.

### Step 2 — Install on the phone

1. Copy `app-debug.apk` (or `app-release.apk`) to your phone and install it.
2. Android may ask you to allow installs for VoiceBeam. Allow it **for
   VoiceBeam only** (Settings → Security → Install unknown apps → VoiceBeam
   → Allow).

### Step 3 — Pair them (connect phone to PC)

1. On the PC, open **Pair phone**. A QR code appears.
2. On the phone, open **VoiceBeam** and scan that QR code. This pairing is
   only between your two devices — there is no account and no server.
3. On the PC, **click inside the text box** where you want words to appear
   (for example, a chat box, document, or browser field).
4. Hold the big talk button on the phone and speak. Let go — the finished
   text is typed for you, with one space after it so your next sentence
   never sticks to the last one.

Done. That is the whole setup.

---

## Why people like it

- **Private.** Your voice recording never goes to the PC. With an offline
  language pack installed on the phone, speech recognition happens fully on
  the phone. Only the finished **text** travels to the PC, protected over
  HTTPS on your home network only.
- **No cloud, no account, no tracking.** The developer runs no server.
  Pairing is just a QR code between your phone and your PC.
- **It types politely.** Words go into the window you clicked. VoiceBeam
  does not steal focus, does not use your clipboard, and refuses to type on
  secure screens (sign-in screen, UAC prompts).
- **Made for daily use.** Hold-to-talk or tap-to-talk, Bengali, Banglish,
  or English output, a live preview on the PC, and easy in-app updates.

## What it can do

**Talking and typing**

- **Hold mode:** hold the button to talk, let go to send.
- **Tap mode:** tap once to start, tap again to send.
- Speech is recognised **on the phone first**. Only if that fails does it
  try once online.
- Output in **Bengali script**, **Banglish** (Bengali written in English
  letters), or **English**. Speech is recognised in Bangla, English, or your
  phone's default language, according to the language setting you pick.
- You see a **live preview** of your words on the PC dashboard while you
  talk. Typing happens **once**, only when the final text is sent — never
  twice, even if a message is retried.
- If Wi-Fi drops, unsent text stays safely in the phone's memory. You can
  retry or throw it away after reconnecting. No history of your words is
  kept.

**Pairing and updates**

- Pairing uses a QR code and a locked connection (the phone checks the
  PC's certificate fingerprint, so a stranger's device cannot pretend to
  be your PC). The session token is stored locked on both devices.
- If your PC gets a new Wi-Fi address (IP), tap **Reconnect** on the phone —
  it usually finds the PC again by itself. No new scan is needed.
- **Updates are in the app:** the Talk screen shows an update card when a
  newer build is available. The PC can serve an APK (`app-debug.apk` or
  `app-release.apk`) placed beside `VoiceBeam.exe`; when the PC has no newer
  build, is unreachable, or you are not paired, the phone falls back to
  GitHub Releases. Tap the card and install. Settings → *Check for app
  update* does the same thing on demand. Older builds are refused, so you
  cannot go backwards by mistake.

**Windows app**

- Screens: **Dashboard**, **Pair phone**, **Settings**, and **Security** —
  in dark and light mode, matching the phone app.
- Live activity feed, a counter of typed messages, and the live preview.
- Optional autostart with Windows, tray notifications, and a typing-delay
  setting for apps that lose fast typing.

---

## How it works in 30 seconds

1. Your phone **listens** and turns your voice into words, on the phone.
2. While you talk, partial words are shown as a **preview** on the PC
   dashboard only. Nothing is typed yet.
3. When you finish (let go / tap again), the phone sends the **final text**
   to the PC, with a message ID so the same text can never be typed twice.
4. The PC **types the text into your clicked window** (plus one space) and
   replies "OK" to the phone.

The PC only accepts connections from your local network, limits message
sizes, and remembers delivered message IDs. The exact technical contract is
in [docs/API.md](docs/API.md), and the design map is in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## You need (requirements)

| | Normal users | Building from source |
|---|---|---|
| **Windows** | Windows 10/11 | Python 3.11 or newer |
| **Android** | Android 8.0+, microphone, camera (for pairing) | JDK 17+, Android SDK platform 36 |

---

## Build it yourself

There are two apps in this repo. They work together, but each is built
separately.

### Windows app (in the `windows/` folder)

First time — run this once from the `windows/` folder:

```batch
setup.bat
```

This creates a private `.venv` folder, installs everything, and launches
the app. After that:

```batch
run.bat
```

Other useful commands (also from `windows/`):

```batch
build-exe.bat                                      :: makes dist\VoiceBeam.exe
.venv\Scripts\python.exe -m pytest tests/ -q       :: runs the tests
```

### Android app (in the `android-app/` folder)

You need **JDK 17+** and **Android SDK platform 36**. From `android-app/`:

```powershell
.\gradlew.bat assembleDebug
```

The finished APK is at `app\build\outputs\apk\debug\app-debug.apk`.

> **Important — signing key:** every build must use the same fixed key that
> is already in this repo (`android-app/app/keystore/speaktype-debug.jks`).
> Do not change it. If the key changes, Android will refuse the update and
> you would have to uninstall the app — which also deletes the pairing.
> Normal rule: install the new APK **over** the old one, never uninstall
> first.

### Icons

All icons (app icon, tray icon, window icon, phone launcher icon, logo)
come from **one drawing**. If you change the artwork, run this from the
repo root, then rebuild:

```batch
windows\.venv\Scripts\python.exe tools\make_icons.py
```

Do not edit the individual icon files by hand.

---

## Updating

- **Phone:** tap the update card on the Talk screen (or Settings → *Check
  for app update*). Install prompt comes from Android itself.
- **Windows:** download the new `VoiceBeam.exe` from
  [Releases](https://github.com/Ashiq3/voicebeam/releases/latest) and run
  it. Your pairing and settings carry over.
- **Renamed from SpeakType (Unreleased):** users updating from SpeakType
  builds reinstall the phone app once (new name, applicationId, and signing
  key) and re-pair by QR code. Windows settings and pairing migrate
  automatically.

How releases and signing work: [RELEASING.md](RELEASING.md).

---

## Problems and easy fixes

| Problem | Easy fix |
|---|---|
| Phone cannot see the PC (red dot) | Both devices must be on the **same Wi-Fi**. On the PC dashboard, allow the “phone connections” firewall banner (or the **Firewall** row in Settings) and confirm the administrator prompt. Then tap **Reconnect** on the phone. |
| PC got a new Wi-Fi address | Tap **Reconnect** on the phone — it usually finds the PC again. Only scan a fresh QR code if you changed the PC port in Settings, or the Security screen shows a different certificate fingerprint (then use **Replace certificate** and pair again). |
| Android blocks the install | Allow installs for VoiceBeam only: Settings → Security → Install unknown apps → VoiceBeam → Allow. If the dialog never appears, open that same settings screen manually. |
| Update fails (“App not installed”) | Install the new APK **over** the old app, with the same shared key (see the signing note above). If you built with a different key, reinstall the shared-key build — or uninstall and re-pair as a last resort. |
| Nothing gets typed | **Click the text field on the PC first** — VoiceBeam only types into the focussed window and never clicks for you. It also refuses secure desktops (sign-in, lock screen, UAC). Apps running as administrator may block typing — run the target app normally instead. |
| Letters go missing in one app | In PC Settings, raise **Typing delay** (0–100 ms) a little. Leave it at 0 for most apps. |
| Recognition sounds wrong | Install the **offline language pack** on the phone (Android Settings → System → Languages → speech-recognition offline packs; wording varies) to keep voice recognition fully on-device. Without a pack, recognition may go online, and the app retries online once. Banglish spelling is phonetic, so it may differ from your spelling. English mode uses `en-US` and transliterates leftover Bengali words — it is not a full translator. |
| Still stuck | On the PC, the **Security** screen opens the data folder (`%LOCALAPPDATA%\VoiceBeam`) — check the certificate, token, and settings files are there. Last resort: **Unpair** on the Security screen and pair again with a fresh QR code (unpairing clears the saved token and message history on the PC). |

Longer guide: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

---

## Project map (which folder does what)

```text
VoiceBeam/
├── windows/          ← Windows tray app (Python)
│   ├── setup.bat     ← first-time setup (creates .venv, installs, launches)
│   ├── run.bat       ← start the app after setup
│   ├── build-exe.bat ← build one standalone VoiceBeam.exe
│   ├── speaktype.py  ← main Windows app
│   ├── gui/          ← screens (Dashboard, Pair, Settings, Security)
│   ├── tests/        ← automatic tests (.venv\Scripts\python.exe -m pytest tests/ -q)
│   └── requirements.txt
├── android-app/      ← Android phone app (Kotlin)
│   ├── gradlew.bat assembleDebug   ← build app-debug.apk
│   └── app/keystore/speaktype-debug.jks  ← fixed signing key — never change
├── docs/             ← architecture, API, privacy, troubleshooting, screenshots
├── tools/            ← make_icons.py (all icons from one drawing)
├── website/          ← project website files
└── .github/          ← automatic test/build checks (CI + releases)
```

---

## All documents

| Document | What is inside |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | How the parts fit together |
| [API](docs/API.md) | The phone↔PC messages (`/v1`), error codes |
| [Privacy](docs/PRIVACY.md) | What leaves each device, what is stored, permissions |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Pairing, firewall, recognition, typing fixes |
| [Changelog](CHANGELOG.md) | What changed in each version |
| [Releasing](RELEASING.md) | Versioning, signing, release checklist |
| [Contributing](CONTRIBUTING.md) | Dev setup and pull-request rules |
| [Security](SECURITY.md) | How to report a security problem privately |

## Contributing

Bug reports, ideas, and pull requests are welcome. Please read
[CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md) first. Keep changes small, add tests
for new behaviour, and **never commit build files** (`dist/`, `build/`,
`*.apk`) or any release keystore.

Found a security problem? Report it privately through
[SECURITY.md](SECURITY.md) — never in a public issue.

## License

[MIT](LICENSE) — use it, fork it, ship it.

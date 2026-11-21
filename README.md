# tvtune: faster, cleaner, tracker-free Philips Android TV

An ADB toolkit for **Philips 4K TVs with the A1 chip running Android TV 11**
(kernel 4.19.116+). It makes the TV feel snappier, swaps the ad-filled home screen
for a clean modern launcher, and removes bloatware and telemetry. It does this
without root and without flashing anything.

> **What this can't do:** Philips locks the bootloader, so the kernel and system image
> can't be replaced. These tweaks change Android settings and remove apps for your user
> only. That's why `restore` can always undo them, and why they survive updates
> (a firmware update may bring a few apps back; just re-run `debloat`).

## The TVTune app (easiest)

A desktop app that controls your TV live over Wi-Fi. No command line needed.

![pages](https://img.shields.io/badge/pages-Connect%20·%20Performance%20·%20Privacy%20·%20Apps%20·%20Home%20screen%20·%20Live%20view-5b8cff)

| Page | What you can do, live |
|---|---|
| **Connect** | Connect by IP (or USB), see model / Android / kernel / free RAM, **one-click optimise** and **undo everything** |
| **Performance** | Animation-speed slider (0×–1.5×), Wi-Fi/Bluetooth background scanning, pre-compile apps, clear caches, free RAM |
| **Privacy** | Tracker-blocking Private DNS (AdGuard, Mullvad, Cloudflare, or your own NextDNS), Google diagnostic-upload switches |
| **Apps & bloat** | Every package on the TV with a category (Tracker / Bloat / Philips / Google…). Search, remove or restore any of them. Core system parts are locked |
| **Home screen** | Install a launcher APK, pick which app is the home screen, turn the stock Google TV home off or on |
| **Live view & remote** | Mirror of the TV screen in the app, a full remote (D-pad, volume, input, power), and typing text on the TV |

### Install
1. Open the **Actions** tab on GitHub › latest **Build TVTune app** run › download
   `TVTune-Windows`, `TVTune-macOS` or `TVTune-Linux`.
   (Pushing a tag like `v1.0.0` also publishes them on the **Releases** page.)
2. **Windows:** run `TVTune.exe`. SmartScreen may warn because the app isn't code-signed: click *More info › Run anyway*.
   **macOS:** unzip, then right-click `TVTune.app` › *Open* the first time (it isn't notarised).
   **Linux:** `chmod +x TVTune && ./TVTune`.
3. If you don't have `adb`, click **Get ADB** in the app. It downloads Google's official platform-tools.

Or run from source with any Python 3.8+: `python3 tvtune_gui.py`
(on Linux you may need `sudo apt install python3-tk`).

The app keeps its settings and a log of removed apps in `~/.tvtune/`.

---

The rest of this page covers the `tvtune.sh` command-line script, which does the same things from a terminal.

## 1. Prepare the TV (once)
1. **Settings > System > About**: press OK on **Android TV OS build** 7 times. Developer mode is now on.
2. **Settings > System > Developer options**: turn on **USB debugging** (and **Network debugging** if it's listed).
3. Find the TV's IP: **Settings > Network & Internet > (your network)**.

## 2. Prepare your computer
* Install [Android platform-tools](https://developer.android.com/tools/releases/platform-tools) (`adb`).
  On macOS: `brew install android-platform-tools`. On Windows, run the script from **Git Bash** or **WSL**.
* For the new home screen, download a clean, open-source launcher APK. Good choices:
  * **FLauncher**: minimal, no ads, no trackers, custom wallpaper and categories (recommended)
  * **Projectivy Launcher**: more polished and animated, available on the Play Store

## 3. Run it
```bash
./tvtune.sh connect 192.168.1.50     # accept the prompt on the TV
./tvtune.sh audit                    # optional: see what's installed
./tvtune.sh all ~/Downloads/flauncher.apk
```
Or step by step:

| Command | What it does |
|---|---|
| `speed` | Halves animation time, stops background Wi-Fi/BT scanning, pre-compiles apps, trims caches |
| `privacy [dns]` | System-wide ad/tracker blocking through Private DNS (default `dns.adguard-dns.com`; pass your own NextDNS ID if you like), and turns off diagnostic uploads |
| `debloat` | Removes the apps in `lists/bloat.txt` + `lists/trackers.txt` |
| `debloat --aggressive` | Also removes `lists/optional.txt` (Netflix, Prime, YouTube, Assistant, Chromecast…) |
| `launcher <apk> [--disable-stock]` | Installs the launcher and sets it as home. `--disable-stock` turns off Google TV Home completely, which also stops its ad rows |
| `restore` | Puts back every removed app and every changed setting |

Add `--dry-run` to any command to print what it would do without touching the TV.

## Making the new home screen look sleek (FLauncher)
* Long-press **Settings (gear) > Wallpaper**: pick a dark gradient or your own image
* **Categories**: make "Watch", "Music" and "Tools" rows, then hide everything else
* Set rows to **Grid** for the main category and **Row** for the rest
* Turn on **clock** and **date** in the settings

## Safety
* The script **never** removes `org.droidtv.*` (Philips tuner, inputs, Ambilight, settings),
  Google Play Services or the stock home. Removing those can stop the TV from booting.
* Removed apps are logged to `.tvtune-removed.txt`, and `restore` reads that log.
* To go back to the stock home screen: run `restore`, then uninstall the launcher you added.
* If anything ever goes badly wrong: **Settings > System > About > Reset** restores everything.

## Settings to change by hand on the TV
* Privacy > Ads: turn on opt out of personalisation, and reset your advertising ID
* Privacy > Usage & diagnostics: off
* Philips Privacy settings: turn off viewing-history / data-sharing consents
* Picture: turn off **motion smoothing** / *Perfect Natural Motion* when gaming, for lower input lag
* Apps > See all apps: force-stop anything you don't use that runs at startup

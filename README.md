# tvtune: faster, cleaner, tracker-free Philips Android TV

An ADB toolkit for **Philips 4K TVs with the A1 chip running Android TV 11**
(kernel 4.19.116+). It makes the TV feel snappier, swaps the ad-filled home screen
for a clean modern launcher, and removes bloatware and telemetry. It does this
without root and without flashing anything.

> **What this can't do:** Philips locks the bootloader, so the kernel and system image
> can't be replaced. These tweaks change Android settings and remove apps for your user
> only. That's why `restore` can always undo them, and why they survive updates
> (a firmware update may bring a few apps back; just re-run `debloat`).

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

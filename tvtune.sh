#!/usr/bin/env bash
# tvtune.sh - speed up, de-bloat and de-track a Philips Android TV 11 (4K, A1 SoC)
# over ADB. Nothing here roots, flashes or touches the kernel; every change is
# reversible with `./tvtune.sh restore`.
#
# Usage: ./tvtune.sh <command> [options]
#   connect <tv-ip>          Pair with the TV over network ADB
#   audit                    List installed packages (vendor + Google) for review
#   speed                    Faster animations, background dexopt, fewer scans
#   privacy [dns-host]       Tracker-blocking Private DNS (default: AdGuard)
#   debloat [--aggressive]   Remove bloat + telemetry packages for user 0
#   launcher <apk> [--disable-stock]
#                            Install a clean launcher and make it the home screen
#   all <apk>                speed + privacy + debloat + launcher
#   restore                  Undo everything this script changed
#
# Global option: --dry-run   Print adb commands instead of running them.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE="$HERE/.tvtune-removed.txt"     # packages we removed, for restore
STOCK_HOME="com.google.android.tvlauncher"
DRY=0
ARGS=()
for a in "$@"; do
  if [[ $a == --dry-run ]]; then DRY=1; else ARGS+=("$a"); fi
done
set -- "${ARGS[@]+"${ARGS[@]}"}"

c_ok=$'\e[32m'; c_warn=$'\e[33m'; c_err=$'\e[31m'; c_off=$'\e[0m'
say()  { printf '%s==>%s %s\n' "$c_ok" "$c_off" "$*"; }
warn() { printf '%s!!%s  %s\n' "$c_warn" "$c_off" "$*"; }
die()  { printf '%sxx%s  %s\n' "$c_err" "$c_off" "$*" >&2; exit 1; }

adb_() {
  if (( DRY )); then echo "adb $*"; return 0; fi
  adb "$@"
}
sh_() { adb_ shell "$@"; }

need_adb() {
  (( DRY )) && return 0
  command -v adb >/dev/null || die "adb not found. Install Android platform-tools first."
  adb get-state >/dev/null 2>&1 || die "No TV connected. Run: ./tvtune.sh connect <tv-ip>"
  local ver; ver="$(adb shell getprop ro.build.version.release | tr -d '\r')"
  [[ $ver == 11* ]] || warn "TV reports Android $ver; this was written for Android TV 11."
}

installed() {
  (( DRY )) && return 0
  adb shell pm list packages "$1" 2>/dev/null | tr -d '\r' | grep -qx "package:$1"
}

read_list() { sed -e 's/#.*//' -e 's/[[:space:]]//g' -e '/^$/d' "$1"; }

# ---------------------------------------------------------------- commands

cmd_connect() {
  local ip="${1:-}"; [[ -n $ip ]] || die "Usage: ./tvtune.sh connect <tv-ip>"
  say "Connecting to $ip:5555 - accept the 'Allow USB debugging' prompt on the TV."
  adb_ connect "$ip:5555"
  (( DRY )) || adb wait-for-device
  sh_ getprop ro.product.model
}

cmd_audit() {
  need_adb
  say "Philips / TP Vision packages (review by hand - many are needed for inputs, tuner, Ambilight):"
  sh_ pm list packages -f | tr -d '\r' | grep -E 'org\.droidtv|com\.tpvision|com\.philips' | sed 's/^package:/  /' || true
  say "Google packages:"
  sh_ pm list packages | tr -d '\r' | grep -E 'com\.google' | sed 's/^package:/  /' || true
  say "Third-party apps:"
  sh_ pm list packages -3 | tr -d '\r' | sed 's/^package:/  /' || true
}

cmd_speed() {
  need_adb
  say "Halving UI animation time (snappier menus)"
  sh_ settings put global window_animation_scale 0.5
  sh_ settings put global transition_animation_scale 0.5
  sh_ settings put global animator_duration_scale 0.5

  say "Stopping always-on Wi-Fi / Bluetooth background scanning"
  sh_ settings put global wifi_scan_always_enabled 0
  sh_ settings put global ble_scan_always_enabled 0

  say "Compiling apps ahead of time (takes a few minutes, TV stays usable)"
  sh_ cmd package bg-dexopt-job || warn "dexopt job did not finish; it will run again overnight."

  say "Trimming caches"
  sh_ pm trim-caches 4G || true
  say "Speed tweaks applied."
}

cmd_privacy() {
  need_adb
  local dns="${1:-dns.adguard-dns.com}"
  say "Setting Private DNS to $dns (blocks ad + tracker domains for every app)"
  sh_ settings put global private_dns_mode hostname
  sh_ settings put global private_dns_specifier "$dns"

  say "Turning off Google usage & diagnostics upload where the setting is exposed"
  sh_ settings put global upload_apk_enable 0 || true
  sh_ settings put global send_action_app_error 0 || true
  sh_ settings put global package_verifier_user_consent -1 || true

  cat <<'EOF'

Finish these on the TV (no ADB setting exists for them):
  * Settings > Privacy > Ads > "Opt out of Ads Personalisation" ON, then "Reset advertising ID"
  * Settings > Privacy > Usage & Diagnostics > OFF
  * Settings > Privacy > Location > OFF
  * Philips: Settings > Privacy settings > untick "Viewing history" / "Philips TV Collection" data sharing
  * Philips: Settings > Privacy settings > Terms of use / Privacy policy > decline optional consents
EOF
}

remove_pkg() {
  local p="$1"
  if ! installed "$p"; then return 0; fi
  if [[ $p == "$STOCK_HOME" || $p == com.google.android.gms* || $p == org.droidtv.* ]]; then
    warn "Refusing to remove $p from a list - it is critical."; return 0
  fi
  if sh_ pm uninstall -k --user 0 "$p" >/dev/null 2>&1; then
    say "removed $p"
    (( DRY )) || echo "$p" >> "$STATE"
  else
    # some system apps refuse uninstall; disable instead
    if sh_ pm disable-user --user 0 "$p" >/dev/null 2>&1; then
      say "disabled $p"; (( DRY )) || echo "$p" >> "$STATE"
    else
      warn "could not remove $p"
    fi
  fi
}

cmd_debloat() {
  need_adb
  local lists=("$HERE/lists/bloat.txt" "$HERE/lists/trackers.txt")
  [[ ${1:-} == --aggressive ]] && lists+=("$HERE/lists/optional.txt")
  for f in "${lists[@]}"; do
    say "Processing $(basename "$f")"
    while read -r p; do remove_pkg "$p"; done < <(read_list "$f")
  done
  say "Done. Reboot the TV (adb reboot) to free RAM."
}

cmd_launcher() {
  need_adb
  local apk="${1:-}"; [[ -f $apk ]] || die "Usage: ./tvtune.sh launcher <launcher.apk> [--disable-stock]"
  say "Installing $(basename "$apk")"
  adb_ install -r "$apk"

  local home
  if (( DRY )); then home="me.efesser.flauncher/.MainActivity"; else
    home="$(adb shell cmd package query-activities --brief -a android.intent.action.MAIN \
             -c android.intent.category.HOME | tr -d '\r' | grep '/' \
             | grep -vE "$STOCK_HOME|com\.android\.(settings|tv\.settings)|setupwraith|org\.droidtv" | head -n1 || true)"
  fi
  [[ -n $home ]] || die "Installed APK does not declare a home screen activity."

  say "Setting home screen to $home"
  sh_ cmd package set-home-activity "$home"

  if [[ ${2:-} == --disable-stock ]]; then
    say "Disabling stock Google TV home (restore brings it back)"
    sh_ pm disable-user --user 0 "$STOCK_HOME"
    (( DRY )) || echo "$STOCK_HOME" >> "$STATE"
  fi
  say "Press HOME on the remote. If the stock home still appears, re-run with --disable-stock."
}

cmd_restore() {
  need_adb
  say "Restoring animation, scan and DNS defaults"
  for k in window_animation_scale transition_animation_scale animator_duration_scale; do
    sh_ settings put global "$k" 1
  done
  sh_ settings put global wifi_scan_always_enabled 1
  sh_ settings put global ble_scan_always_enabled 1
  sh_ settings put global private_dns_mode opportunistic
  sh_ settings delete global private_dns_specifier || true
  sh_ settings put global package_verifier_user_consent 1 || true

  if [[ -s $STATE ]]; then
    say "Re-installing packages removed earlier"
    sort -u "$STATE" | while read -r p; do
      sh_ cmd package install-existing --user 0 "$p" >/dev/null 2>&1 || true
      sh_ pm enable --user 0 "$p" >/dev/null 2>&1 || true
      say "restored $p"
    done
    (( DRY )) || rm -f "$STATE"
  else
    warn "No removal record found; running install-existing for every list entry instead."
    while read -r p; do
      sh_ cmd package install-existing --user 0 "$p" >/dev/null 2>&1 || true
    done < <(cat "$HERE"/lists/*.txt | sed -e 's/#.*//' -e 's/[[:space:]]//g' -e '/^$/d')
    sh_ pm enable --user 0 "$STOCK_HOME" >/dev/null 2>&1 || true
  fi
  say "Restored. Reboot the TV."
}

cmd_all() {
  cmd_speed; cmd_privacy; cmd_debloat
  if [[ -n ${1:-} ]]; then cmd_launcher "$1"; else warn "No launcher APK given - skipped launcher."; fi
  sh_ reboot
}

case "${1:-}" in
  connect)  shift; cmd_connect "$@" ;;
  audit)    cmd_audit ;;
  speed)    cmd_speed ;;
  privacy)  shift; cmd_privacy "$@" ;;
  debloat)  shift; cmd_debloat "$@" ;;
  launcher) shift; cmd_launcher "$@" ;;
  all)      shift; cmd_all "$@" ;;
  restore)  cmd_restore ;;
  *) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//' ;;
esac

#!/bin/sh
# Installs every external tool that Kurator needs, on Fedora: inside the distrobox (see setup-distrobox.sh) or in
# a CI container. Safe to run repeatedly. This is the one list of required tools. Add new tools here, and to
# src/kurator/tools.py, which tells the user what is missing.
set -eu

# Unpack tools, file type detection, runtime, and git for the repository export (ADR-0018)
PACKAGES="unar arj lhasa cabextract bsdtar 7zip file python3 sqlite git"
# unrar by RARLAB is non-free and available only through RPM Fusion. Fedora's package of
# the same name is unrar-free, which does not read old RAR archives reliably.
RPMFUSION="https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-44.noarch.rpm"

as_root() {
  if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

rpm -q rpmfusion-nonfree-release >/dev/null 2>&1 || as_root dnf install -y --setopt=install_weak_deps=False "$RPMFUSION"
as_root dnf remove -y unrar-free >/dev/null 2>&1 || true
# shellcheck disable=SC2086
as_root dnf install -y --setopt=install_weak_deps=False --setopt=exclude=unrar-free $PACKAGES unrar
for tool in unar lsar arj lha cabextract bsdtar 7z unrar file python3 sqlite3 git; do
  command -v "$tool" >/dev/null || { echo "Tool missing: $tool" >&2; exit 1; }
done
unrar 2>&1 | grep -q 'Alexander Roshal' || { echo 'unrar is not the RARLAB version' >&2; exit 1; }
echo "All tools are installed."

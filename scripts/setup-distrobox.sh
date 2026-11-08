#!/bin/sh
# Sets up the distrobox "kurator" with every tool that kurator needs.
# Safe to run repeatedly. Add new tools here.
set -eu

BOX="${KURATOR_BOX:-kurator}"
IMAGE="registry.fedoraproject.org/fedora-toolbox:44"

# Unpack tools, file type detection, runtime, and git for the repository export (ADR-0018)
PACKAGES="unar arj lhasa cabextract bsdtar 7zip file python3 sqlite git"
# unrar by RARLAB is non-free and available only through RPM Fusion. Fedora's package of
# the same name is unrar-free, which does not read old RAR archives reliably.
RPMFUSION="https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-44.noarch.rpm"

if ! distrobox list | awk -F'|' '{gsub(/ /, "", $2); print $2}' | grep -qx "$BOX"; then
  distrobox create --yes --name "$BOX" --image "$IMAGE"
fi

distrobox enter "$BOX" -- sh -euc "
  rpm -q rpmfusion-nonfree-release >/dev/null 2>&1 || sudo dnf install -y --setopt=install_weak_deps=False '$RPMFUSION'
  sudo dnf remove -y unrar-free >/dev/null 2>&1 || true
  sudo dnf install -y --setopt=install_weak_deps=False --setopt=exclude=unrar-free $PACKAGES unrar
  for tool in unar lsar arj lha cabextract bsdtar 7z unrar file python3 sqlite3 git; do
    command -v \"\$tool\" >/dev/null || { echo \"Werkzeug fehlt: \$tool\" >&2; exit 1; }
  done
  unrar 2>&1 | grep -q 'Alexander Roshal' || { echo 'unrar ist nicht die RARLAB-Version' >&2; exit 1; }
  echo \"Distrobox $BOX ist bereit.\"
"

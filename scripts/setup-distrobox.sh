#!/bin/sh
# Richtet die Distrobox "kurator" mit allen Werkzeugen ein, die das Tool braucht.
# Kann gefahrlos wiederholt werden. Neue Werkzeuge bitte hier eintragen.
set -eu

BOX="${KURATOR_BOX:-kurator}"
IMAGE="registry.fedoraproject.org/fedora-toolbox:44"

# Entpacker, Dateityp-Erkennung und Laufzeit
PACKAGES="unar arj lhasa cabextract bsdtar 7zip file python3 sqlite"
# unrar von RARLAB ist unfrei und nur über RPM Fusion erhältlich. Fedoras
# gleichnamiges Paket ist unrar-free, das alte RAR-Archive nicht zuverlässig liest.
RPMFUSION="https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-44.noarch.rpm"

if ! distrobox list | awk -F'|' '{gsub(/ /, "", $2); print $2}' | grep -qx "$BOX"; then
  distrobox create --yes --name "$BOX" --image "$IMAGE"
fi

distrobox enter "$BOX" -- sh -euc "
  rpm -q rpmfusion-nonfree-release >/dev/null 2>&1 || sudo dnf install -y --setopt=install_weak_deps=False '$RPMFUSION'
  sudo dnf remove -y unrar-free >/dev/null 2>&1 || true
  sudo dnf install -y --setopt=install_weak_deps=False --setopt=exclude=unrar-free $PACKAGES unrar
  for tool in unar lsar arj lha cabextract bsdtar 7z unrar file python3 sqlite3; do
    command -v \"\$tool\" >/dev/null || { echo \"Werkzeug fehlt: \$tool\" >&2; exit 1; }
  done
  unrar 2>&1 | grep -q 'Alexander Roshal' || { echo 'unrar ist nicht die RARLAB-Version' >&2; exit 1; }
  echo \"Distrobox $BOX ist bereit.\"
"

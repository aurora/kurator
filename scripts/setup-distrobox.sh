#!/bin/sh
# Sets up the distrobox "kurator" with every tool that kurator needs.
# Safe to run repeatedly. The tools are listed in install-tools.sh.
set -eu

BOX="${KURATOR_BOX:-kurator}"
IMAGE="registry.fedoraproject.org/fedora-toolbox:44"
here="$(cd "$(dirname "$0")" && pwd)"

if ! distrobox list | awk -F'|' '{gsub(/ /, "", $2); print $2}' | grep -qx "$BOX"; then
  distrobox create --yes --name "$BOX" --image "$IMAGE"
fi

distrobox enter "$BOX" -- sh "$here/install-tools.sh"
echo "Distrobox $BOX is ready."

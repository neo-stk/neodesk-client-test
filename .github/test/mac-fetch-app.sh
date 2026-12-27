#!/bin/bash
# The Intel disk image of one app into dmg/: the one of a build run, which has
# to be of CLIENT_REF when that is a commit, or with RELEASED of a release.
# Env: APP (desktop or companion), RELEASED, RUN, TAG, CLIENT_REF, SRC.
set -euo pipefail
if [ -n "$RELEASED" ]; then
  name="neodesk-*-macos-x86_64.dmg"
  if [ "$APP" = companion ]; then name="NeoDesk-Companion-*-macOS-x64.dmg"; fi
  gh release download "$TAG" -R "$SRC" -D dmg -p "$name"
  echo "$APP: release $TAG"
else
  sha="$(gh run view "$RUN" -R "$SRC" --json headSha --jq .headSha)"
  echo "$APP: run $RUN, commit $sha"
  if [[ "$CLIENT_REF" =~ ^[0-9a-f]{40}$ ]] && [ "$sha" != "$CLIENT_REF" ]; then
    echo "::error::run $RUN built $sha, not $CLIENT_REF"; exit 1
  fi
  # A release run's name for it, or test-build.yml's
  gh run download "$RUN" -R "$SRC" -n neodesk-unsigned-macos-x86_64 -D dmg ||
    gh run download "$RUN" -R "$SRC" -p "neodesk*-macos-x86_64" -D dmg
fi
find dmg -name '*.dmg' -exec shasum -a 256 {} +

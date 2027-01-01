#!/bin/sh

# This script builds wheels and source distributions for release packages in the
# dist/ dir, to be uploaded to PyPI.

set -ev

BASEDIR=$(dirname "$(readlink -f "$(dirname "$0")")")
DISTDIR=dist

(
  cd "$BASEDIR"

  # Ensure no untracked or modified files exist in the checkout before building
  status=$(git status --porcelain --untracked-files=normal)
  if [ -n "$status" ]; then
    echo "Error! Working tree is dirty before build:"
    printf '%s\n' "$status"
    exit 1
  fi

  mkdir -p "$DISTDIR"
  rm -rf "${DISTDIR:?}/"*

  uv run --locked --only-group build scripts/release.py build "$DISTDIR"
)

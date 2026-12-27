#!/bin/sh

# This script builds wheels for the API, SDK, and extension packages in the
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

 for d in opentelemetry-api/ opentelemetry-configuration/ opentelemetry-sdk/ opentelemetry-proto/ opentelemetry-proto-json/ opentelemetry-semantic-conventions/ exporter/*/ shim/*/ propagator/*/ tests/opentelemetry-test-utils/; do
   (
     echo "building $d"
     cd "$d"
     # Some ext directories (such as docker tests) are not intended to be
     # packaged. Verify the intent by looking for a pyproject.toml.
     if [ -f pyproject.toml ]; then
       uv run --locked --only-group build --project "$BASEDIR" \
         uv build --no-build-isolation --out-dir "$BASEDIR/$DISTDIR/"
     fi
   )
 done
)

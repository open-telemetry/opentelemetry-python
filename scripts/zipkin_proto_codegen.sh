#!/bin/bash
#
# Regenerate python code from the Zipkin proto in
# https://github.com/openzipkin/zipkin-api
#
# To use, update ZIPKIN_API_REPO_BRANCH_OR_COMMIT variable below to a commit hash or
# tag in zipkin-api repo that you want to build off of. Then, just run this script
# to update the generated files in opentelemetry-exporter-zipkin-proto-http.
#
# Optional envars:
#   ZIPKIN_API_REPO_DIR - the path to an existing checkout of the zipkin-api repo

# Pinned commit/branch/tag for the current version used in opentelemetry-exporter-zipkin-proto-http.
ZIPKIN_API_REPO_BRANCH_OR_COMMIT="1.0.0"

set -e

ZIPKIN_API_REPO_DIR=${ZIPKIN_API_REPO_DIR:-"/tmp/zipkin-api"}
# root of opentelemetry-python repo
repo_root="$(git rev-parse --show-toplevel)"

protoc() {
    uvx -c $repo_root/gen-requirements.txt \
        --python 3.12 \
        --from grpcio-tools \
        --with mypy-protobuf \
        python -m grpc_tools.protoc "$@"
}

protoc --version

# Clone the zipkin-api repo if it doesn't exist
if [ ! -d "$ZIPKIN_API_REPO_DIR" ]; then
    git clone https://github.com/openzipkin/zipkin-api.git $ZIPKIN_API_REPO_DIR
fi

# Pull in changes and switch to requested branch
(
    cd $ZIPKIN_API_REPO_DIR
    git fetch --all
    git checkout $ZIPKIN_API_REPO_BRANCH_OR_COMMIT
    # pull if ZIPKIN_API_REPO_BRANCH_OR_COMMIT is not a detached head
    git symbolic-ref -q HEAD && git pull --ff-only || true
)

cd $repo_root/exporter/opentelemetry-exporter-zipkin-proto-http/src/opentelemetry/exporter/zipkin/proto/http/v2/gen

# clean up old generated code
find . -regex ".*_pb2.*\.pyi?" -exec rm {} +

protoc \
    -I $ZIPKIN_API_REPO_DIR \
    --python_out=. \
    --mypy_out=. \
    $ZIPKIN_API_REPO_DIR/zipkin.proto

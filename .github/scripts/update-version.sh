#!/bin/bash -e

sed -i "/\[stable\]/{n;s/version=.*/version=$1/}" eachdist.ini
sed -i "/\[prerelease\]/{n;s/version=.*/version=$2/}" eachdist.ini

uv run --locked --only-group toml ./scripts/eachdist.py update_versions --versions stable,prerelease

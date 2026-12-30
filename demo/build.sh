#!/bin/sh
# Builds the demo's image from the programs that ./build.sh made.
#
# usage: demo/build.sh [docker build's options]     such as --platform linux/arm64
# For arm64 it also needs the Rust programs for it: cargo build --release --target aarch64-unknown-linux-gnu, in gateway
set -eu
cd "$(dirname "$0")"
rm -rf programs
mkdir -p programs/core programs/amd64 programs/arm64
cp ../dist/tellerslot-core programs/core/core.x86-64
for name in gate pipe mcp; do
    cp "../dist/tellerslot-$name" programs/amd64/
    ! [ -f "../gateway/target/aarch64-unknown-linux-gnu/release/tellerslot-$name" ] ||
        cp "../gateway/target/aarch64-unknown-linux-gnu/release/tellerslot-$name" programs/arm64/
done
cp ../check/mock.py .
docker build ${DEMO_OPTIONS:-} -t "${IMAGE:-tellerslot-demo}" "$@" .
rm -rf programs mock.py

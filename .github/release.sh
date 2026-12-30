#!/bin/sh
# Builds everything for a release, in a fresh debian:12 container, so that it also runs on machines that aren't new.
# release.yml runs this. To run it yourself: docker run --rm -v "$PWD:/src" -w /src debian:12 .github/release.sh
set -eu
apt-get update -qq
apt-get install -y -qq gcc g++ make cmake curl git xz-utils zstd ca-certificates gcc-aarch64-linux-gnu g++-aarch64-linux-gnu > /dev/null
curl -fsSL https://sh.rustup.rs | sh -s -- -q -y --profile minimal --target aarch64-unknown-linux-gnu
curl -fsSL https://raw.githubusercontent.com/mikamika06/rattleup/4a52a8fb6d66212dd0d000d50a9e5f5e97e5d1b9/install.sh | RATTLEUP_VERSION=rattle-3237c1496 sh
export PATH="$HOME/.cargo/bin:$HOME/.rattle/bin:$PATH"
./build.sh
(cd gateway && CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=aarch64-linux-gnu-gcc \
    cargo build --release --locked --target aarch64-unknown-linux-gnu)
mkdir -p release
tar -czf release/tellerslot-linux-x86_64.tar.gz --transform 's/^dist/tellerslot-linux-x86_64/' dist
(cd release && sha256sum tellerslot-linux-x86_64.tar.gz > SHA256SUMS)

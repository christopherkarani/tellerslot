#!/bin/sh
# Builds the four programs into dist/. The core is built only if its proof checks.
# Needs cargo, a C compiler, and rattle-run (README.md says how to get it).
set -eu
cd "$(dirname "$0")"
mkdir -p dist
rattle-run --proved --build-only --name teller --output "$PWD/dist/tellerslot-core" core
(cd gateway && cargo build --release --locked)
for name in gate pipe mcp; do
    cp "gateway/target/release/tellerslot-$name" dist/
done
cp install/install.sh install/*.service dist/
(cd dist && sha256sum tellerslot-core tellerslot-gate tellerslot-pipe tellerslot-mcp > SHA256SUMS)
echo "built into dist/"

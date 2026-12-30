# The demo in one image, for x86-64 and for arm64, such as a Mac's. demo/build.sh puts the programs beside this file.
#
# There is one core, which is the x86-64 program that the proof is about. On arm64 it runs in an emulator, so that the
# demo runs that very program there too. The other three are ordinary Rust, and are built for each.
FROM debian:12-slim
ARG TARGETARCH
RUN apt-get update -qq \
 && apt-get install -y -qq --no-install-recommends python3 openssl curl ca-certificates $([ "$TARGETARCH" = amd64 ] || echo qemu-user-static) > /dev/null \
 && rm -rf /var/lib/apt/lists/* && find /usr/bin -name "qemu-*-static" ! -name qemu-x86_64-static -delete \
 && for user in tellerslot-pipe tellerslot-gate cloud agent; do useradd --system --user-group --no-create-home --home-dir / "$user"; done
COPY programs/$TARGETARCH programs/core /usr/local/lib/tellerslot/
RUN cd /usr/local/lib/tellerslot \
 && if [ "$TARGETARCH" = amd64 ]; then mv core.x86-64 tellerslot-core; \
    else printf '#!/bin/sh\nexec qemu-x86_64-static /usr/local/lib/tellerslot/core.x86-64\n' > tellerslot-core; fi \
 && chmod 755 * && ln -s /usr/local/lib/tellerslot/tellerslot-mcp /usr/local/bin/
COPY demo.py cloud.py mock.py /demo/
ENTRYPOINT ["python3", "/demo/demo.py"]

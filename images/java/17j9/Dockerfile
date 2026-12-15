#
# Multiversion Minecraft image for Pterodactyl (Java 17j9).
#
# Based on the upstream pterodactyl/yolks images, plus:
#   - jq and unzip, used by the download and auto-update logic
#   - yq, used to edit the server's YAML configs safely
#   - the multiversion entrypoint that detects the installed server software
#
# Build from the parent directory, since the entrypoint lives there:
#   docker buildx build -f java/17j9/Dockerfile -t <image>:java_17j9 .
#
# Licensed MIT, same as the upstream yolks images.
#

FROM        --platform=$TARGETOS/$TARGETARCH ibm-semeru-runtimes:open-17-jdk

LABEL       org.opencontainers.image.licenses=MIT
LABEL       org.opencontainers.image.title="Minecraft Multiversion (Java 17j9)"

RUN         apt-get update -y \
            && apt-get install -y \
                lsof curl ca-certificates openssl git tar sqlite3 fontconfig \
                libfreetype6 tzdata iproute2 libstdc++6 jq unzip \
            && rm -rf /var/lib/apt/lists/* \
            && useradd -d /home/container -m container

# yq edits YAML by structure instead of by regex. Editing spigot.yml or
# paper-world-defaults.yml with sed breaks as soon as a key name repeats under
# a different parent, which in those files it does.
# TARGETARCH is amd64/arm64, matching yq's own release naming.
ARG         TARGETARCH
ARG         YQ_VERSION=4.55.1
RUN         case "${TARGETARCH}" in amd64) YQ_SHA256=6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9 ;; arm64) YQ_SHA256=69d0349df0e6b6bcedc7261d4672c09169505fbbbce277e4a20dcec8ee7580e9 ;; *) exit 1 ;; esac \
            && curl -fsSL "https://github.com/mikefarah/yq/releases/download/v${YQ_VERSION}/yq_linux_${TARGETARCH}" -o /usr/bin/yq \
            && echo "${YQ_SHA256}  /usr/bin/yq" | sha256sum -c - \
            && chmod +x /usr/bin/yq \
            && yq --version

USER        container
ENV         USER=container HOME=/home/container
WORKDIR     /home/container

# Baked in at build time so a running container can identify itself in a
# support ticket, even when the tag has not changed and Wings served a cached
# image. Placed just before COPY so edits to the entrypoint do not invalidate
# the apt layer above.
ARG         BUILD_DATE=desconocida
ARG         BUILD_REF=local
ENV         MV_BUILD_DATE=${BUILD_DATE} MV_BUILD_REF=${BUILD_REF}

COPY        entrypoint.sh /entrypoint.sh
CMD         [ "/bin/bash", "/entrypoint.sh" ]

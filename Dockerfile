# ripshelf, the controller and embedded worker, with MakeMKV (CLI) built from source.
# Build: docker build -t localhost/ripshelf:latest .   (docs/building.md)
# Builds for linux/amd64 and linux/arm64; the Intel media driver and QSV runtime are amd64 only.
# The base images are pinned by digest, so a rebuild gets the same Debian and Python;
# Dependabot opens a pull request when a newer one is published (.github/dependabot.yml).

FROM docker.io/library/node:26-bookworm-slim@sha256:5df79989ed685e09f0a98019db4cebfb22fb9df1a53c0161664a011f7ff6b0f1 AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
ENV NPM_CONFIG_UPDATE_NOTIFIER=false
RUN npm ci --no-audit --no-fund
COPY web/ ./
# svelte-kit sync writes .svelte-kit/tsconfig.json, which web/tsconfig.json extends.
RUN npx svelte-kit sync && npm run build

# MakeMKV's open-source part links libavcodec. Debian's libavcodec is built as GPL,
# which may not be combined with MakeMKV's proprietary makemkvcon, so it gets its
# own LGPL build (no --enable-gpl, no external libraries), linked in statically.
# Debian's ffmpeg program stays for transcoding, as a separate program.
# The two compiles (this LGPL libavcodec and MakeMKV) run on plain Debian, pinned on its
# own, not on the Python image: a new Python digest then reinstalls only the packages
# and ripshelf, and both compiles come from the build cache. Both are Debian bookworm,
# so what's built here links against the same libraries the final image installs.
FROM docker.io/library/debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e AS build-base
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        build-essential pkg-config wget ca-certificates xz-utils nasm \
        libssl-dev libexpat1-dev zlib1g-dev \
 && rm -rf /var/lib/apt/lists/*

FROM build-base AS ffmpeg-lgpl
ARG FFMPEG_VERSION=7.1.5
ARG FFMPEG_SHA256=de668509caf9e35e3cd162473441fdb29538c6d96ed080292b3cf9e6fc5d558f
RUN mkdir /build && cd /build \
 && wget -q https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz \
 && echo "${FFMPEG_SHA256}  ffmpeg-${FFMPEG_VERSION}.tar.xz" | sha256sum -c - \
 && tar xJf ffmpeg-${FFMPEG_VERSION}.tar.xz && cd ffmpeg-${FFMPEG_VERSION} \
 && ./configure --prefix=/opt/ffmpeg-lgpl --enable-static --disable-shared --enable-pic \
        --disable-autodetect --disable-programs --disable-doc --disable-network \
        --disable-avdevice --disable-avformat --disable-avfilter --disable-swscale \
        | tee /tmp/configure.txt \
 && grep -q '^License: LGPL version 2.1 or later' /tmp/configure.txt \
 && make -j"$(nproc)" && make install \
 && mkdir -p /opt/sources && mv /build/ffmpeg-${FFMPEG_VERSION}.tar.xz /opt/sources/

# MakeMKV, installed into /out with the same layout as on /, for the final stage to copy.
# makemkv-bin is installed by hand as its Makefile does, without accepting the EULA
# on anyone's behalf. Whoever runs the image accepts it by setting
# RIPSHELF_ACCEPT_MAKEMKV_EULA=yes; until then ripshelf doesn't run MakeMKV. The
# EULA text stays in /usr/share/doc/makemkv, as it requires when repackaged, and
# the sources of the LGPL and GPL parts are kept in /usr/share/doc/makemkv/source.
FROM build-base AS makemkv
ARG MAKEMKV_VERSION=2.0.0
# Releases other than the newest live under /download/old (pass --build-arg for them).
ARG MAKEMKV_URL_BASE=https://www.makemkv.com/download
ARG MAKEMKV_OSS_SHA256=435316b2d219eb48c880526557addd076b5f5e6de5171424c7651f9cac95b161
ARG MAKEMKV_BIN_SHA256=f1265e74875a186efdfbbbec7459a64e969033515e53cbc4d805f0a374f0a124
COPY --from=ffmpeg-lgpl /opt/ffmpeg-lgpl /opt/ffmpeg-lgpl
COPY --from=ffmpeg-lgpl /opt/sources /out/usr/share/doc/makemkv/source
RUN mkdir /build && cd /build \
 && wget -q ${MAKEMKV_URL_BASE}/makemkv-oss-${MAKEMKV_VERSION}.tar.gz \
            ${MAKEMKV_URL_BASE}/makemkv-bin-${MAKEMKV_VERSION}.tar.gz \
 && echo "${MAKEMKV_OSS_SHA256}  makemkv-oss-${MAKEMKV_VERSION}.tar.gz" | sha256sum -c - \
 && echo "${MAKEMKV_BIN_SHA256}  makemkv-bin-${MAKEMKV_VERSION}.tar.gz" | sha256sum -c - \
 && tar xzf makemkv-oss-${MAKEMKV_VERSION}.tar.gz \
 && tar xzf makemkv-bin-${MAKEMKV_VERSION}.tar.gz \
 && cp makemkv-oss-${MAKEMKV_VERSION}.tar.gz /out/usr/share/doc/makemkv/source/ \
 && cd makemkv-oss-${MAKEMKV_VERSION} \
 && export PKG_CONFIG_PATH=/opt/ffmpeg-lgpl/lib/pkgconfig \
 && ./configure --disable-gui \
        ffmpeg_CFLAGS="$(pkg-config --cflags libavcodec libavutil)" \
        ffmpeg_LIBS="$(pkg-config --static --libs libavcodec libavutil)" \
 && make -j"$(nproc)" && make install DESTDIR=/out \
 && cd ../makemkv-bin-${MAKEMKV_VERSION} \
 && arch=$(dpkg --print-architecture) \
 && install -d /out/usr/bin /out/usr/share/MakeMKV \
 && install bin/${arch}/makemkvcon /out/usr/bin/ \
 && install -m 644 src/share/appdata.tar src/share/blues.jar src/share/blues.policy /out/usr/share/MakeMKV/ \
 && ln -sf makemkvcon /out/usr/bin/sdftool \
 && install -m 644 src/eula_en_linux.txt /out/usr/share/doc/makemkv/ \
 && install -m 644 ../makemkv-oss-${MAKEMKV_VERSION}/License.txt /out/usr/share/doc/makemkv/oss-License.txt \
 && if ldd /out/usr/lib/libmakemkv.so.1 | grep -q libavcodec; then \
        echo "libmakemkv links a shared libavcodec, not the LGPL build" >&2; exit 1; fi

FROM docker.io/library/python:3.15-slim-bookworm@sha256:498829c717b1e59fc42f0e7865eafe4e04ca0f70a3769d4ae70ba218df54507c

# Runtime packages only; MakeMKV comes built from the stage above.
# mkvmerge (mkvtoolnix) splits a TV title holding several episodes at its chapters.
# The Intel media driver (iHD, non-free) is for VAAPI and Quick Sync. Debian's ffmpeg
# reaches Quick Sync through libmfx1, whose own runtime predates 12th gen (Alder Lake)
# and fails with "unsupported (-3)" there; libmfx-gen1.2 is the oneVPL runtime it loads
# instead. Tesseract (with its English and orientation data) reads the text on scans
# of the box, and zbar (libzbar0, for pyzbar) their barcodes. tini is PID 1 (below).
RUN sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' \
        /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        libssl3 libexpat1 zlib1g p7zip-full util-linux ffmpeg mkvtoolnix tini \
        vainfo default-jre-headless \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-osd libzbar0 \
 && if [ "$(dpkg --print-architecture)" = amd64 ]; then \
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
            intel-media-va-driver-non-free libmfx-gen1.2; fi \
 && rm -rf /var/lib/apt/lists/*

COPY --from=makemkv /out/ /
# Built elsewhere, so check every library it needs is here.
RUN ldconfig \
 && if ldd /usr/bin/makemkvcon /usr/lib/libmakemkv.so.1 /usr/lib/libdriveio.so.0 | grep "not found"; then \
        echo "MakeMKV needs a library the image doesn't have" >&2; exit 1; fi

LABEL org.opencontainers.image.licenses="MIT AND LicenseRef-MakeMKV-EULA AND GPL-2.0-or-later" \
      org.opencontainers.image.description="ripshelf with MakeMKV. See /usr/share/doc/ripshelf/THIRD-PARTY-NOTICES.md"

WORKDIR /app
COPY LICENSE THIRD-PARTY-NOTICES.md /usr/share/doc/ripshelf/
# Exact versions with hashes from requirements.lock (scripts/lock-deps.sh), in a layer
# of their own so a code change doesn't reinstall them.
# pypdfium2 (about 9 MB, PDFium bundled) draws the pages of PDFs uploaded to the covers
# shelf; it needs no Debian packages, unlike poppler-utils (about 10 MB with its libraries).
ENV PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.lock ./
RUN pip install --require-hashes --no-deps -r requirements.lock
COPY pyproject.toml README.md ./
COPY src/ src/
COPY --from=web /web/build/ src/ripshelf/static/
RUN pip install --no-deps --no-build-isolation . && pip check && rm -rf /app/src

# The commit built from, shown beside the version in Settings → About. Last, so a new
# commit rebuilds nothing above. Unset (a plain docker build), it shows as unknown.
ARG GIT_COMMIT=
ENV RIPSHELF_GIT_COMMIT=$GIT_COMMIT
LABEL org.opencontainers.image.revision=$GIT_COMMIT

# Mount points. The MakeMKV homes (one per drive, holding _private_data.tar)
# live under /data/makemkv, so they persist with the database. /backups is a
# bind mount too, but not a VOLUME: if it isn't mounted the UI says so.
ENV RIPSHELF_DATA_DIR=/data \
    RIPSHELF_SCRATCH_DIR=/scratch \
    RIPSHELF_LIBRARY_DIR=/library \
    RIPSHELF_BACKUP_DIR=/backups \
    RIPSHELF_ENV_FILE=/data/ripshelf.env \
    RIPSHELF_MAKEMKV_EULA_FILE=/usr/share/doc/makemkv/eula_en_linux.txt \
    RIPSHELF_PORT=8380 \
    HOME=/data
VOLUME ["/data", "/scratch", "/library"]
EXPOSE 8380
# tini runs as PID 1 and reaps orphaned processes. makemkvcon's helper (mmgplsrv)
# is orphaned whenever makemkvcon exits or is killed before it, and the orphan goes
# to PID 1; ripshelf there never reaps it, so each scan left a zombie behind.
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["ripshelf"]

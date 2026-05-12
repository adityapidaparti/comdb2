# Comdb2 workload-runner image.
#
# Multi-stage:
#   build  -- same comdb2 build as server.Dockerfile (shares BuildKit
#             layer cache when the source tree is unchanged). We need
#             /opt/bb here because python-comdb2 statically links
#             libcdb2api.a from /opt/bb/lib at pip-install time.
#   final  -- thin debian + python3 + python-comdb2 + the workload code.
#
# python-comdb2 (https://github.com/bloomberg/python-comdb2) replaces the
# previous subprocess-to-cdb2sql wrapper. It's a Cython binding over
# libcdb2api that gives us a clean Python DB-API 2.0 interface.

ARG DEBIAN_RELEASE=trixie
ARG DEBIAN_BUILD_RELEASE=trixie

# =============================================================================
# build  --  compile comdb2 (same as server.Dockerfile; BuildKit dedups layers)
# =============================================================================
FROM debian:${DEBIAN_BUILD_RELEASE} AS build

ARG DEBIAN_FRONTEND=noninteractive
ENV NO_COLOR=1 GCC_COLORS=

RUN apt-get update && apt-get install -y --no-install-recommends \
    bc bison build-essential clang cmake flex gawk \
    libevent-dev liblz4-dev libprotobuf-c-dev libreadline-dev libsqlite3-dev \
    libssl-dev libunwind-dev libz-dev make ncurses-dev protobuf-c-compiler \
    tcl tcl-dev uuid-dev ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY . /src

RUN printf '#include "antithesis_instrumentation.h"\n' > /src/antithesis/core/sdk/antithesis_glue.c

RUN cat > /src/antithesis/core/antithesis_inject.cmake <<'EOF'
set(ANT_DIR "${CMAKE_SOURCE_DIR}/antithesis/core/sdk")
include_directories(${ANT_DIR})
EOF

RUN cat > /src/antithesis/core/antithesis_comdb2_target.cmake <<'EOF'
set(ANT_DIR "${CMAKE_SOURCE_DIR}/antithesis/core/sdk")
target_sources(comdb2 PRIVATE ${ANT_DIR}/antithesis_glue.c)
target_compile_options(comdb2 PRIVATE -fsanitize-coverage=trace-pc-guard -g)
target_link_options(comdb2 PRIVATE -Wl,--build-id)
set_source_files_properties(${ANT_DIR}/antithesis_glue.c PROPERTIES
    COMPILE_FLAGS "-fno-sanitize-coverage=trace-pc-guard")
EOF

RUN set -e; \
    grep -q 'antithesis_inject.cmake' /src/CMakeLists.txt || \
        sed -i '/^project[[:space:]]*(/a include(${CMAKE_SOURCE_DIR}/antithesis/core/antithesis_inject.cmake)' /src/CMakeLists.txt; \
    grep -q 'antithesis_comdb2_target.cmake' /src/db/CMakeLists.txt || \
        sed -i '/^add_executable(comdb2 /a include(${CMAKE_SOURCE_DIR}/antithesis/core/antithesis_comdb2_target.cmake)' /src/db/CMakeLists.txt

RUN mkdir -p /src/build \
 && cd /src/build \
 && CC=clang CXX=clang++ cmake \
        -DCMAKE_BUILD_TYPE=RelWithDebInfo \
        -DCMAKE_INSTALL_PREFIX=/opt/bb \
        .. \
 && make -j"$(nproc)" \
 && make install

# =============================================================================
# final  --  workload runtime: python3 + python-comdb2 + drivers
# =============================================================================
FROM debian:${DEBIAN_RELEASE} AS final

ARG DEBIAN_FRONTEND=noninteractive
ENV NO_COLOR=1 \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 \
    PATH=/opt/bb/bin:$PATH \
    PKG_CONFIG_PATH=/opt/bb/lib/pkgconfig

# Build deps needed transiently to compile the python-comdb2 Cython
# extension. python-comdb2's setup.py invokes pkgconfig.parse(static=True)
# on `cdb2api`, which expands cdb2api.pc's Requires (libssl, libcrypto,
# libprotobuf-c) plus the explicit Libs (-lz -lzstd -ldl -lresolv) into
# linker flags -- so we need the `-dev` packages for every transitive
# dependency present at link time, plus the matching runtime shared
# libraries (libssl3, libprotobuf-c1, libz1) for whatever ends up
# dynamic.
RUN apt-get update && apt-get install -y --no-install-recommends \
    git pkg-config gcc g++ python3-dev \
    python3 python3-pip \
    libssl-dev libprotobuf-c-dev libzstd-dev zlib1g-dev \
    libevent-2.1-7t64 libevent-core-2.1-7t64 libevent-pthreads-2.1-7t64 \
    liblz4-1 libncurses6 libprotobuf-c1 libreadline8 libsqlite3-0 libssl3 \
    libtinfo6 libunwind8 libuuid1 libz1 libzstd1 \
    iproute2 iputils-ping net-tools ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# /opt/bb has libcdb2api.a, cdb2api.h, and the pkg-config file -- everything
# python-comdb2's setup.py needs.
COPY --from=build /opt/bb /opt/bb

# Antithesis Python SDK + Bloomberg's python-comdb2 (statically links
# libcdb2api.a into the C extension, so the runtime only needs the
# transitive shared deps installed above).
RUN pip install --break-system-packages "antithesis==0.2.0" \
 && pip install --break-system-packages \
        "git+https://github.com/bloomberg/python-comdb2.git"

# Workload code: same layout as before so /opt/antithesis/catalog/ keeps
# the same assertion message inventory across Antithesis runs.
RUN mkdir -p /opt/antithesis/catalog /opt/bb/python
COPY antithesis/workload/lib /opt/bb/python/comdb2_workload
RUN cp -r /opt/bb/python/comdb2_workload /opt/antithesis/catalog/comdb2_workload

RUN mkdir -p /opt/antithesis/test/v1/bank /opt/antithesis/test/v1/register
COPY antithesis/test/bank /opt/antithesis/test/v1/bank
COPY antithesis/test/register /opt/antithesis/test/v1/register

COPY antithesis/setup-complete.sh /usr/local/bin/antithesis-setup-complete
RUN chmod +x /usr/local/bin/antithesis-setup-complete

COPY antithesis/images/workload-entrypoint.sh /usr/local/bin/workload-entrypoint.sh
RUN chmod +x /usr/local/bin/workload-entrypoint.sh

ENV PYTHONPATH=/opt/bb/python
ENTRYPOINT ["/usr/local/bin/workload-entrypoint.sh"]

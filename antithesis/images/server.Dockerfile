# Comdb2 cluster-node image (Antithesis-instrumented).
#
# Multi-stage:
#   build  -- compile comdb2 from /src with sancov instrumentation on the
#             comdb2 binary only (per-target). Produces /opt/bb/{bin,lib,include}.
#   final  -- thin debian runtime that just runs the comdb2 binary.
#
# The instrumentation seam is two single-line `sed` injections into the
# unmodified CMakeLists.txt files. The actual SDK header lives at
# antithesis/core/sdk/antithesis_instrumentation.h. See server.Dockerfile
# (this file) for the per-target compile flag scoping — when the flag is
# applied globally the build helpers (mkkeywordhash, lemon) get instrumented
# too and the SDK init message corrupts their stdout-redirected codegen.
#
# NO_COLOR=1 everywhere -- Antithesis stores raw bytes; ANSI escape codes
# render as garbage in the report.

ARG DEBIAN_RELEASE=trixie
ARG DEBIAN_BUILD_RELEASE=trixie

# =============================================================================
# build  --  compile comdb2 with -fsanitize-coverage and -g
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

# Inline-generate the SDK glue TU. This is the only place the strong sancov
# callbacks live; we attach it per-target to the comdb2 binary so symbols
# resolve cleanly at link time without instrumenting build helpers.
RUN printf '#include "antithesis_instrumentation.h"\n' > /src/antithesis/core/sdk/antithesis_glue.c

# Top-level CMake fragment: just put the SDK header on the include path.
# The actual sancov flag and glue TU are attached to the comdb2 target only,
# in the per-target fragment below.
RUN cat > /src/antithesis/core/antithesis_inject.cmake <<'EOF'
set(ANT_DIR "${CMAKE_SOURCE_DIR}/antithesis/core/sdk")
include_directories(${ANT_DIR})
EOF

# Per-target fragment included from db/CMakeLists.txt right after
# add_executable(comdb2). Wires sancov + the glue TU into the comdb2 target
# only; build-time helpers (mkkeywordhash, lemon) and shared client tools
# (cdb2sql, cdb2sockpool, comdb2ar) stay un-instrumented. This was learned
# the hard way -- run #5 with global sancov produced a 1,450-process-exit
# m2 crash storm.
RUN cat > /src/antithesis/core/antithesis_comdb2_target.cmake <<'EOF'
set(ANT_DIR "${CMAKE_SOURCE_DIR}/antithesis/core/sdk")
target_sources(comdb2 PRIVATE ${ANT_DIR}/antithesis_glue.c)
target_compile_options(comdb2 PRIVATE -fsanitize-coverage=trace-pc-guard -g)
target_link_options(comdb2 PRIVATE -Wl,--build-id)
set_source_files_properties(${ANT_DIR}/antithesis_glue.c PROPERTIES
    COMPILE_FLAGS "-fno-sanitize-coverage=trace-pc-guard")
EOF

# Two single-line sed injections to load the fragments from the unmodified
# top-level and per-target CMakeLists.txt files.
RUN set -e; \
    grep -q 'antithesis_inject.cmake' /src/CMakeLists.txt || \
        sed -i '/^project[[:space:]]*(/a include(${CMAKE_SOURCE_DIR}/antithesis/core/antithesis_inject.cmake)' /src/CMakeLists.txt; \
    grep -q 'antithesis_inject.cmake' /src/CMakeLists.txt || (echo 'inject failed: top-level CMakeLists.txt' >&2; exit 1); \
    grep -q 'antithesis_comdb2_target.cmake' /src/db/CMakeLists.txt || \
        sed -i '/^add_executable(comdb2 /a include(${CMAKE_SOURCE_DIR}/antithesis/core/antithesis_comdb2_target.cmake)' /src/db/CMakeLists.txt; \
    grep -q 'antithesis_comdb2_target.cmake' /src/db/CMakeLists.txt || (echo 'inject failed: db/CMakeLists.txt' >&2; exit 1)

RUN mkdir -p /src/build \
 && cd /src/build \
 && CC=clang CXX=clang++ cmake \
        -DCMAKE_BUILD_TYPE=RelWithDebInfo \
        -DCMAKE_INSTALL_PREFIX=/opt/bb \
        .. \
 && make -j"$(nproc)" \
 && make install

RUN nm /opt/bb/bin/comdb2 | grep -q antithesis_load_libvoidstar \
 || (echo "Antithesis instrumentation not linked into comdb2 binary" >&2 && exit 1)

# Pre-create the testdb so every node starts from identical files. The lrl
# is re-rendered at container start with the cluster topology.
RUN mkdir -p /db.seed \
 && /opt/bb/bin/comdb2 --create --dir /db.seed testdb \
 && rm -f /db.seed/testdb.lrl

# =============================================================================
# final  --  runtime image for cluster nodes
# =============================================================================
FROM debian:${DEBIAN_RELEASE} AS final

ARG DEBIAN_FRONTEND=noninteractive
ENV NO_COLOR=1 GCC_COLORS= PATH=/opt/bb/bin:$PATH

RUN apt-get update && apt-get install -y --no-install-recommends \
    libevent-2.1-7t64 libevent-core-2.1-7t64 libevent-pthreads-2.1-7t64 \
    liblz4-1 libncurses6 libprotobuf-c1 libreadline8 libsqlite3-0 libssl3 \
    libtinfo6 libunwind8 libuuid1 libz1 \
    iproute2 iputils-ping net-tools procps ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/bb /opt/bb
COPY --from=build /db.seed /db.seed

RUN mkdir -p /symbols && ln -s /opt/bb/bin/comdb2 /symbols/comdb2

COPY antithesis/setup-complete.sh /usr/local/bin/antithesis-setup-complete
RUN chmod +x /usr/local/bin/antithesis-setup-complete

COPY antithesis/images/cluster-entrypoint.sh /usr/local/bin/cluster-entrypoint.sh
COPY antithesis/images/testdb.lrl.template /opt/bb/etc/testdb.lrl.template
RUN chmod +x /usr/local/bin/cluster-entrypoint.sh && mkdir -p /db

EXPOSE 5105
ENTRYPOINT ["/usr/local/bin/cluster-entrypoint.sh"]

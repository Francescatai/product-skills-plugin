# product-formal 的工具鏈：兩個目標，依需要只建其中一個。
#   docker build --target tla  -t product-formal-tla:tla1.8.0   -f formal.dockerfile .
#   docker build --target lean -t product-formal-lean:lean4.36.0 -f formal.dockerfile .
# 建置會下載檔案，所以只經由 formal_run.py 的 build（要明確帶 --yes-download），而且要使用者先同意 plan 列出的內容。
# 建好之後所有檢查都用 --network none 離線跑。版本與雜湊固定在這裡與 formal-toolchain.json，兩處要一致。
# 基底映像用標籤、沒有固定到摘要：基底映像本身的內容不在雜湊保證範圍內。

# ---- TLA+：Java 執行環境加 TLC（tla2tools.jar）----
FROM eclipse-temurin:21-jre AS tla
ARG TLA_URL=https://github.com/tlaplus/tlaplus/releases/download/v1.8.0/tla2tools.jar
ARG TLA_SHA256=28db9aefb82351b746c3d87cfab58a9c82ae704ebcc9ee7544b79e68462d6f1b
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && mkdir -p /opt/tla \
 && curl -fsSL -o /opt/tla/tla2tools.jar "$TLA_URL" \
 && echo "$TLA_SHA256  /opt/tla/tla2tools.jar" | sha256sum -c - \
 && apt-get purge -y curl && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /work

# ---- Lean 4：官方發行的工具鏈壓縮檔，驗雜湊後解壓，不使用 elan ----
FROM debian:bookworm-slim AS lean
ARG TARGETARCH
ARG LEAN_VERSION=4.36.0
ARG LEAN_SHA256_AMD64=2b7ab1ed8b92d2e6abfaf41344823b510064dbc9c0260cac73eb496ab2dea6eb
ARG LEAN_SHA256_ARM64=35471998152191ef809418ce5bf61f8fc5f209e5e3be05b48bdc4949fdb3e726
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates zstd \
 && case "$TARGETARCH" in \
      amd64) asset="linux"; sum="$LEAN_SHA256_AMD64" ;; \
      arm64) asset="linux_aarch64"; sum="$LEAN_SHA256_ARM64" ;; \
      *) echo "unsupported architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac \
 && curl -fsSL -o /tmp/lean.tar.zst "https://github.com/leanprover/lean4/releases/download/v${LEAN_VERSION}/lean-${LEAN_VERSION}-${asset}.tar.zst" \
 && echo "$sum  /tmp/lean.tar.zst" | sha256sum -c - \
 && mkdir -p /opt/lean && tar --zstd -xf /tmp/lean.tar.zst -C /opt/lean --strip-components=1 \
 && rm /tmp/lean.tar.zst \
 && apt-get purge -y curl zstd && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*
ENV PATH=/opt/lean/bin:$PATH
WORKDIR /work

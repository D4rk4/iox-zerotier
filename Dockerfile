FROM debian:bookworm-slim AS build

# Public upstream release, verified against the immutable commit behind the tag.
ARG ZEROTIER_VERSION=1.16.2
ARG ZEROTIER_COMMIT=fc5c3ec22090b5b2a0f274e863651fe9ca489bf4
ARG BUILD_JOBS=2
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential ca-certificates git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git init . \
    && git remote add origin https://github.com/zerotier/ZeroTierOne.git \
    && git fetch --depth 1 origin "refs/tags/$ZEROTIER_VERSION" \
    && git checkout --detach FETCH_HEAD \
    && actual_commit=$(git rev-parse HEAD) \
    && { test "$actual_commit" = "$ZEROTIER_COMMIT" || { printf "Upstream commit mismatch: %s\n" "$actual_commit" >&2; exit 1; }; } \
    && make -j"$BUILD_JOBS" ZT_SSO_SUPPORTED=0 \
    && strip zerotier-one

FROM debian:bookworm-slim
LABEL org.opencontainers.image.source="https://github.com/D4rk4/iox-zerotier"
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates iproute2 iputils-ping jq libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/zerotier-one /usr/sbin/zerotier-one
COPY --from=build /src/LICENSE.txt /src/LICENSE-MPL.txt /usr/share/doc/zerotier-one/
RUN ln -s zerotier-one /usr/sbin/zerotier-cli \
    && ln -s zerotier-one /usr/sbin/zerotier-idtool
COPY entrypoint.sh /entrypoint.sh
RUN chmod 0755 /entrypoint.sh
EXPOSE 9993/udp
CMD ["/entrypoint.sh"]

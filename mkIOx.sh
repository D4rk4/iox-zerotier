#!/bin/sh
set -eu
cd "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
for command in docker ioxclient python3; do
    command -v "$command" >/dev/null || { echo "Missing command: $command" >&2; exit 1; }
done
[ -f package.yaml ] || { echo 'Copy package.yaml.example to package.yaml first.' >&2; exit 1; }
image=${IMAGE_NAME:-iox-zerotier:local}
mkdir -p dist
stage=$(mktemp -d "${TMPDIR:-/tmp}/iox-zerotier.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
trap 'exit 1' INT TERM
# A clean staging directory prevents local credentials/configuration entering the package.
docker buildx build --platform linux/amd64 --provenance=false --load -t "$image" .
docker image save -o "$stage/docker-save.tar" "$image"
mkdir "$stage/package"
python3 scripts/docker-save-legacy.py "$stage/docker-save.tar" "$stage/package/rootfs.tar"
cp package.yaml "$stage/package/package.yaml"
(cd "$stage/package" && ioxclient package -n zerotier .)
[ -s "$stage/package/zerotier.tar" ] || { echo 'ioxclient did not produce zerotier.tar.' >&2; exit 1; }
mv "$stage/package/zerotier.tar" dist/zerotier.tar
printf '%s\n' 'Built dist/zerotier.tar (linux/amd64).'

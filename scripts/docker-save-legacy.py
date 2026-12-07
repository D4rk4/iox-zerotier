#!/usr/bin/env python3
"""Normalize one linux/amd64 Docker-save image for legacy IOx layer readers.

Reads members as streams; never extracts archive paths to the filesystem.
OCI-layout-only archives are deliberately not accepted: use `docker image save`.
"""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile
import tempfile


def add_bytes(archive, name, value):
    info = tarfile.TarInfo(name)
    info.mode = 0o644
    info.size = len(value)
    archive.addfile(info, io.BytesIO(value))


def json_bytes(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()


def normalize(source, destination):
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError("Input and output must be different files")
    with tarfile.open(source, "r:*") as src:
        members = {}
        for member in src:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("Unsafe archive member path")
            name = str(path)
            if name in members:
                raise ValueError("Duplicate archive member")
            members[name] = member

        def read(name):
            member = members.get(str(PurePosixPath(name)))
            if member is None or not member.isfile():
                raise ValueError("Missing or non-regular referenced member")
            return src.extractfile(member)

        if "manifest.json" not in members:
            raise ValueError("Missing Docker-save manifest.json; export with docker image save")
        with read("manifest.json") as stream:
            manifests = json.load(stream)
        if not isinstance(manifests, list) or len(manifests) != 1:
            raise ValueError("Export exactly one image")
        manifest = manifests[0]
        with read(manifest["Config"]) as stream:
            config_bytes = stream.read()
        config = json.loads(config_bytes)
        if config.get("os") != "linux" or config.get("architecture") != "amd64":
            raise ValueError("IOx descriptor requires linux/amd64")
        layers = manifest["Layers"]
        diff_ids = config.get("rootfs", {}).get("diff_ids", [])
        if not layers or len(layers) != len(diff_ids):
            raise ValueError("Layer count must match rootfs.diff_ids")
        config_name = hashlib.sha256(config_bytes).hexdigest() + ".json"
        # Atomic replacement: a failed conversion never leaves a usable-looking tar.
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            output = Path(temp) / "rootfs.tar"
            with tarfile.open(output, "w", format=tarfile.PAX_FORMAT) as dst:
                add_bytes(dst, config_name, config_bytes)
                parent = ""
                legacy_layers = []
                for index, (layer_path, expected_digest) in enumerate(zip(layers, diff_ids)):
                    layer_id = hashlib.sha256((parent + "\n" + expected_digest).encode()).hexdigest()
                    legacy_path = layer_id + "/layer.tar"
                    with read(layer_path) as raw, tempfile.TemporaryFile() as uncompressed:
                        magic = raw.read(2)
                        raw.seek(0)
                        stream = gzip.GzipFile(fileobj=raw) if magic == b"\x1f\x8b" else raw
                        digest = hashlib.sha256()
                        while chunk := stream.read(1024 * 1024):
                            digest.update(chunk)
                            uncompressed.write(chunk)
                        if stream is not raw:
                            stream.close()
                        if "sha256:" + digest.hexdigest() != expected_digest:
                            raise ValueError("Layer diff_id mismatch (or unsupported compression)")
                        info = tarfile.TarInfo(legacy_path)
                        info.mode = 0o644
                        info.size = uncompressed.tell()
                        uncompressed.seek(0)
                        dst.addfile(info, uncompressed)
                    metadata = {"id": layer_id, "os": "linux", "architecture": "amd64"}
                    if parent:
                        metadata["parent"] = parent
                    if "created" in config:
                        metadata["created"] = config["created"]
                    if index == len(layers) - 1:
                        metadata["config"] = config.get("config", {})
                        if "container_config" in config:
                            metadata["container_config"] = config["container_config"]
                    add_bytes(dst, layer_id + "/VERSION", b"1.0")
                    add_bytes(dst, layer_id + "/json", json_bytes(metadata))
                    legacy_layers.append(legacy_path)
                    parent = layer_id
                tags = manifest.get("RepoTags") or []
                add_bytes(dst, "manifest.json", json_bytes([{
                    "Config": config_name, "RepoTags": tags, "Layers": legacy_layers,
                }]))
                repositories = {}
                for tag in tags:
                    repo, separator, version = tag.rpartition(":")
                    if not separator or "/" in version:
                        raise ValueError("Image must have an explicit repository tag")
                    repositories.setdefault(repo, {})[version] = parent
                add_bytes(dst, "repositories", json_bytes(repositories))
            output.replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        normalize(args.source, args.destination)
    except (ValueError, KeyError, TypeError, OSError, tarfile.TarError) as error:
        parser.exit(1, f"Cannot prepare IOx image: {error}\n")
    print("Prepared a legacy linux/amd64 Docker image archive.")


if __name__ == "__main__":
    main()

import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("legacy", Path(__file__).parents[1] / "scripts/docker-save-legacy.py")
legacy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(legacy)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / "input.tar"
        self.output = Path(self.temp.name) / "output.tar"

    def fixture(self, compressed=False, arch="amd64", bad_digest=False, extra=None):
        layers = []
        for name in ("first", "second"):
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as archive:
                legacy.add_bytes(archive, name, name.encode())
            layers.append(stream.getvalue())
        config = {"os": "linux", "architecture": arch,
                  "config": {"Cmd": ["/entrypoint.sh"], "Env": ["LANG=C"]},
                  "rootfs": {"type": "layers", "diff_ids": ["sha256:" + hashlib.sha256(x).hexdigest() for x in layers]}}
        if bad_digest:
            config["rootfs"]["diff_ids"][0] = "sha256:" + "0" * 64
        manifest = [{"Config": "blobs/sha256/config", "RepoTags": ["example/zt:test"],
                     "Layers": ["blobs/sha256/first", "blobs/sha256/second"]}]
        with tarfile.open(self.source, "w") as archive:
            legacy.add_bytes(archive, "manifest.json", json.dumps(manifest).encode())
            legacy.add_bytes(archive, manifest[0]["Config"], json.dumps(config).encode())
            for path, data in zip(manifest[0]["Layers"], layers):
                legacy.add_bytes(archive, path, gzip.compress(data) if compressed else data)
            if extra:
                legacy.add_bytes(archive, extra, b"ignored")
        return layers, config

    def test_blobs_become_legacy_layers_without_losing_configuration(self):
        layers, config = self.fixture()
        legacy.normalize(self.source, self.output)
        with tarfile.open(self.output) as result:
            manifest = json.load(result.extractfile("manifest.json"))[0]
            self.assertEqual(json.load(result.extractfile(manifest["Config"])), config)
            parent = None
            for path, data in zip(manifest["Layers"], layers):
                self.assertEqual(result.extractfile(path).read(), data)
                folder = path.split("/")[0]
                metadata = json.load(result.extractfile(folder + "/json"))
                self.assertEqual(metadata.get("parent"), parent)
                self.assertEqual(result.extractfile(folder + "/VERSION").read(), b"1.0")
                parent = folder
            self.assertEqual(metadata["config"], config["config"])
            self.assertEqual(json.load(result.extractfile("repositories")), {"example/zt": {"test": parent}})

    def test_gzip_layers_are_decompressed_and_verified(self):
        self.fixture(compressed=True)
        legacy.normalize(self.source, self.output)
        # The normalized result can itself be normalized again.
        third = Path(self.temp.name) / "again.tar"
        legacy.normalize(self.output, third)
        self.assertEqual(self.output.read_bytes(), third.read_bytes())

    def test_wrong_architecture_rejected(self):
        self.fixture(arch="arm64")
        with self.assertRaisesRegex(ValueError, "linux/amd64"):
            legacy.normalize(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_corrupt_layer_does_not_replace_previous_output(self):
        self.fixture(bad_digest=True)
        self.output.write_bytes(b"previous package")
        with self.assertRaisesRegex(ValueError, "diff_id"):
            legacy.normalize(self.source, self.output)
        self.assertEqual(self.output.read_bytes(), b"previous package")

    def test_archive_path_traversal_rejected_without_extraction(self):
        self.fixture(extra="../escaped")
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            legacy.normalize(self.source, self.output)
        self.assertFalse((Path(self.temp.name).parent / "escaped").exists())

    def test_duplicate_members_rejected(self):
        self.fixture(extra="manifest.json")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            legacy.normalize(self.source, self.output)

    def test_oci_only_archive_explains_required_export(self):
        with tarfile.open(self.source, "w") as archive:
            legacy.add_bytes(archive, "index.json", b"{}")
        with self.assertRaisesRegex(ValueError, "docker image save"):
            legacy.normalize(self.source, self.output)

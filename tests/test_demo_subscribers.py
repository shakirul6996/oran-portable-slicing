import csv
import importlib.util
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import types
import unittest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import generate_demo_subscribers as demo
import verify_open5gs_release as security


def load_add_users_without_optional_runtime_dependencies():
    """Load the real pure parsing/provisioning functions with import stubs."""
    click = types.ModuleType("click")
    click.command = lambda *a, **k: (lambda fn: fn)
    click.option = lambda *a, **k: (lambda fn: fn)
    bson = types.ModuleType("bson")
    pymongo = types.ModuleType("pymongo")
    pymongo.errors = types.SimpleNamespace(DuplicateKeyError=type("DuplicateKeyError", (Exception,), {}))
    misc = types.ModuleType("misc")
    misc.__path__ = []
    db = types.ModuleType("misc.db")
    db.__path__ = []
    python_pkg = types.ModuleType("misc.db.python")
    python_pkg.__path__ = []
    open5gs_mod = types.ModuleType("misc.db.python.Open5GS")
    open5gs_mod.Open5GS = type("Open5GS", (), {})
    injected = {
        "click": click, "bson": bson, "pymongo": pymongo,
        "misc": misc, "misc.db": db, "misc.db.python": python_pkg,
        "misc.db.python.Open5GS": open5gs_mod,
    }
    previous = {name: sys.modules.get(name) for name in injected}
    sys.modules.update(injected)
    try:
        path = Path(__file__).resolve().parents[1] / "open5gs/add_users.py"
        spec = importlib.util.spec_from_file_location("staged_open5gs_add_users", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for name, old in previous.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


class SubscriberProvisioningTests(unittest.TestCase):
    def test_ten_records_match_scenario_supi_and_ip_pattern(self):
        rows = demo.build_rows(10)
        self.assertEqual(len(rows), 11)
        self.assertEqual(rows[0], demo.HEADER)
        self.assertEqual([r[1] for r in rows[1:]],
                         [f"00101012345{6780+i}" for i in range(10)])
        self.assertEqual([r[7] for r in rows[1:]],
                         [f"10.45.1.{i+2}" for i in range(10)])

    def test_credentials_are_unique_and_all_three_slices_authorized(self):
        rows = demo.build_rows(10)
        self.assertEqual(len({r[2] for r in rows[1:]}), 10)
        self.assertEqual(len({r[4] for r in rows[1:]}), 10)
        self.assertTrue(all(r[10] == "2:000002|3:000003" for r in rows[1:]))
        self.assertTrue(all(len(r[2]) == len(r[4]) == 32 for r in rows[1:]))

    def test_ue_count_is_bounded(self):
        for count in (0, 11, -1):
            with self.subTest(count=count), self.assertRaises(ValueError):
                demo.build_rows(count)

    def test_private_file_mode_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "private" / "subscribers.csv"
            demo.write_private_csv(path, 2)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                demo.write_private_csv(path, 3)
            self.assertEqual(path.read_bytes(), before)
            with path.open(newline="") as stream:
                self.assertEqual(len(list(csv.reader(stream))), 3)

    def test_open5gs_image_recipe_does_not_copy_subscriber_data(self):
        package = Path(__file__).resolve().parents[1]
        dockerfile = (package / "open5gs/Dockerfile").read_text()
        self.assertNotIn("subscriber_db.csv", dockerfile)
        self.assertNotIn("provision_subscribers.py", dockerfile)
        self.assertIn("open5gs/add_users.py", dockerfile)

    def test_compose_is_pull_only_and_uses_one_gui_image(self):
        package = Path(__file__).resolve().parents[1]
        compose = yaml.safe_load((package / "compose.portable-v2.1.yaml").read_text())
        services = compose["services"]
        self.assertTrue(all("build" not in service for service in services.values()))
        self.assertEqual(services["gui"]["image"], services["gui-bridge"]["image"])
        self.assertEqual(services["gui"]["image"], services["gui-pusher"]["image"])
        self.assertEqual(services["ns3-ran"]["profiles"], ["simulation"])
        self.assertEqual(services["ns3-ran"]["restart"], "no")

    def test_generated_supis_sessions_and_csv_match_staged_provisioner(self):
        package = Path(__file__).resolve().parents[1]
        scenario = (package / "repairs/topology-clock/ns3/scratch/scenario-zero-slicing.cc").read_text()
        self.assertIn('"00101012345" + std::to_string (imsiSuffix)', scenario)
        self.assertIn("const uint32_t imsiSuffix = 6780 + u", scenario)
        generator = iter(("aa" * 16, "bb" * 16, "cc" * 16, "dd" * 16,
                          "ee" * 16, "ff" * 16))
        rows = demo.build_rows(3, token_hex=lambda _n: next(generator))
        importer = load_add_users_without_optional_runtime_dependencies()
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "synthetic-subscribers.csv"
            with csv_path.open("w", newline="") as stream:
                csv.writer(stream).writerows(rows)
            records = importer.read_from_db(csv_path)
        self.assertEqual([r["imsi"] for r in records],
                         [f"00101012345{6780+i}" for i in range(3)])
        for i, (raw, record) in enumerate(zip(rows[1:], records)):
            self.assertEqual(record["ip_alloc"], f"10.45.1.{i+2}")
            self.assertEqual(record["key"], raw[2])
            self.assertEqual(record["opc"], raw[4])
            normalized = importer.add_user(**record)
            self.assertEqual(normalized["security"]["k"], raw[2])
            self.assertEqual(normalized["security"]["opc"], raw[4])
            self.assertEqual([s["sst"] for s in normalized["slice"]], [1, 2, 3])
            self.assertEqual(normalized["slice"][0]["sd"], "000001")
            self.assertTrue(all(s["session"] for s in normalized["slice"]))
        provision_source = (package / "open5gs/add_users.py").read_text()
        self.assertIn("elif len(fields) == 11", provision_source)
        self.assertIn('"security": {"k": key, "amf": amf, "op": op, "opc": opc}', provision_source)

    def test_staged_build_context_and_dockerfile_exclude_credentials(self):
        package = Path(__file__).resolve().parents[1]
        security.verify_context(package)
        with tempfile.TemporaryDirectory() as td:
            context = Path(td)
            (context / "open5gs").mkdir()
            (context / ".dockerignore").write_text((package / ".dockerignore").read_text())
            (context / "open5gs/Dockerfile").write_text(
                "FROM scratch\nCOPY open5gs/subscriber_db.csv /db.csv\n")
            with self.assertRaises(ValueError):
                security.verify_context(context)

    def _write_image_archive(self, archive_path, layer_entries):
        layer_buffer = io.BytesIO()
        with tarfile.open(fileobj=layer_buffer, mode="w") as layer:
            for name, data in layer_entries:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                layer.addfile(info, io.BytesIO(data))
        layer_bytes = layer_buffer.getvalue()
        with tarfile.open(archive_path, mode="w") as image:
            info = tarfile.TarInfo("layer.tar")
            info.size = len(layer_bytes)
            image.addfile(info, io.BytesIO(layer_bytes))

    def test_image_layer_verifier_accepts_safe_and_rejects_private_records(self):
        header = b"# name,imsi,key,op_type,op_or_opc,amf,qci,ip,sst,sd,extra_slices\n"
        with tempfile.TemporaryDirectory() as td:
            safe_archive = Path(td) / "safe.tar"
            self._write_image_archive(safe_archive, [("opt/app", b"safe bytes")])
            security.verify_image_archive(safe_archive)
            filename_archive = Path(td) / "named-private.tar"
            self._write_image_archive(filename_archive,
                                      [("open5gs/subscriber_db.csv", b"synthetic only")])
            with self.assertRaises(ValueError):
                security.verify_image_archive(filename_archive)
            env_archive = Path(td) / "env-layer.tar"
            self._write_image_archive(env_archive,
                                      [("etc/open5gs/.env.production", b"synthetic=only")])
            with self.assertRaises(ValueError):
                security.verify_image_archive(env_archive)
            schema_archive = Path(td) / "schema-private.tar"
            self._write_image_archive(schema_archive, [("var/tmp/data.csv", header)])
            with self.assertRaises(ValueError):
                security.verify_image_archive(schema_archive)

    def test_context_archive_scanner_rejects_subscriber_csv_payload(self):
        with tempfile.TemporaryDirectory() as td:
            context = Path(td)
            (context / "open5gs").mkdir()
            (context / "vendor").mkdir()
            package = Path(__file__).resolve().parents[1]
            (context / ".dockerignore").write_text((package / ".dockerignore").read_text())
            (context / "open5gs/Dockerfile").write_text("FROM scratch\nCOPY open5gs/add_users.py /app.py\n")
            nested = io.BytesIO()
            payload = b"# name,imsi,key,op_type,op_or_opc,amf,qci,ip,sst,sd,extra_slices\n"
            with tarfile.open(fileobj=nested, mode="w:gz") as archive:
                info = tarfile.TarInfo("fixture.csv")
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            (context / "vendor/test-source.tar.gz").write_bytes(nested.getvalue())
            with self.assertRaises(ValueError):
                security.verify_context(context, scan_archives=True)

    def test_disposable_docker_probe_copies_context_with_schema_canary(self):
        source = (Path(__file__).resolve().parents[1] /
                  "scripts/verify_open5gs_release.py").read_text()
        self.assertIn('"FROM scratch\\nCOPY . /context/\\n"', source)
        self.assertIn("SYNTHETIC-ONLY-NOT-A-REAL-SUBSCRIBER", source)
        self.assertIn("# name,imsi,key,op_type,op_or_opc,amf,qci,ip,sst,sd,extra_slices", source)


if __name__ == "__main__":
    unittest.main()

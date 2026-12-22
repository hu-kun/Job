from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from job_agent.security.sensitive_storage import SensitiveStorage, SensitiveStorageError


class SensitiveStorageTests(unittest.TestCase):
    def test_root_is_mandatory(self) -> None:
        with self.assertRaises(TypeError):
            SensitiveStorage()  # type: ignore[call-arg]
        with self.assertRaises(SensitiveStorageError):
            SensitiveStorage("")

    def test_secure_content_addressed_write_and_read(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            data = b"evidence-bytes"
            digest = __import__("hashlib").sha256(data).hexdigest()
            relative = f"candidate/{digest}.bin"
            self.assertTrue(storage.secure_write(relative, data))
            self.assertEqual(storage.secure_read(relative, digest), data)
            self.assertFalse(storage.secure_write(relative, data))

    def test_secure_write_refuses_silent_replacement(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            relative = "candidate/evidence.bin"
            storage.secure_write(relative, b"first")
            with self.assertRaises(SensitiveStorageError):
                storage.secure_write(relative, b"second")

    def test_secure_read_rejects_symlink_component(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            root = Path(directory) / "root"
            outside = Path(directory) / "outside"
            outside.mkdir()
            storage = SensitiveStorage(root)
            (root / "link").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(SensitiveStorageError):
                storage.secure_read("link/file.bin", "0" * 64)

    def test_secure_storage_fails_closed_without_posix_root_fd(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            storage._root_fd = None
            with self.assertRaises(SensitiveStorageError):
                storage.secure_write("candidate/file", b"x")
            with self.assertRaises(SensitiveStorageError):
                storage.secure_read("candidate/file", "0" * 64)

    def test_secure_read_missing_and_hash_mismatch(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            storage.secure_write("candidate/file", b"data")
            with self.assertRaises(SensitiveStorageError):
                storage.secure_read("candidate/missing", "0" * 64)
            with self.assertRaises(SensitiveStorageError):
                storage.secure_read("candidate/file", "0" * 64)
            storage.secure_delete("candidate/missing")

    def test_secure_write_rejects_oversize_and_non_bytes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            with self.assertRaises(SensitiveStorageError):
                storage.secure_write("candidate/file", b"xxxx", max_bytes=2)
            with self.assertRaises(SensitiveStorageError):
                storage.secure_write("candidate/file", "not-bytes")  # type: ignore[arg-type]

    def test_secure_path_component_must_be_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            (storage.root / "block").write_text("x", encoding="utf-8")
            with self.assertRaises(SensitiveStorageError):
                storage.secure_read("block/file", "0" * 64)

    def test_directory_and_file_are_confined(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            nested = storage.directory("candidate/evidence")
            self.assertTrue(nested.is_dir())
            file_path = storage.file("candidate/evidence/reference.txt", create=True)
            file_path.write_text("x", encoding="utf-8")
            storage.file("candidate/evidence/reference.txt")
            self.assertTrue(file_path.is_file())

    def test_parent_traversal_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            for relative in ("", ".", "../outside", "candidate/../../outside", "/absolute"):
                with self.assertRaises(SensitiveStorageError):
                    storage.directory(relative)

    def test_resolved_escape_is_rejected(self) -> None:
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            storage = SensitiveStorage(Path(directory) / "root")
            with patch("pathlib.Path.resolve", return_value=Path("/outside")):
                with self.assertRaises(SensitiveStorageError):
                    storage.directory("candidate")

    def test_symlink_components_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            root = Path(directory) / "root"
            outside = Path(directory) / "outside"
            outside.mkdir()
            storage = SensitiveStorage(root)
            (root / "link").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(SensitiveStorageError):
                storage.directory("link/evidence")
            target = outside / "target.txt"
            target.write_text("x", encoding="utf-8")
            (root / "file-link").symlink_to(target)
            with self.assertRaises(SensitiveStorageError):
                storage.file("file-link")

    def test_unexpected_root_object_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="job-agent-sensitive-") as directory:
            root = Path(directory) / "root"
            root.write_text("not a directory", encoding="utf-8")
            with self.assertRaises(Exception):
                SensitiveStorage(root)


if __name__ == "__main__":
    unittest.main()

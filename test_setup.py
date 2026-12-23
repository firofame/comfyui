from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import main


class PreparationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        self.source_root = self.root / "training"
        self.source_root.mkdir()
        self.source = self.source_root / "final.safetensors"
        self.source.write_bytes(b"trained weight")
        self.models_root = self.root / "models"
        self.destination = self.models_root / "loras" / "identity.safetensors"
        self.enterContext(patch.object(main, "SOURCE_DIR", str(self.source_root)))
        self.enterContext(patch.object(main, "MODELS_DIR", str(self.models_root)))
        self.commit = self.enterContext(patch.object(main.models, "commit"))

    def install(self, source_path="final.safetensors", filename="identity.safetensors"):
        return main.install_lora.local(source_path, filename)

    def test_missing_lora_does_not_commit(self):
        with self.assertRaisesRegex(FileNotFoundError, "Final trained LoRA"):
            self.install("missing.safetensors")
        self.commit.assert_not_called()
        self.assertFalse(self.destination.exists())

    def test_installs_and_verifies_final_lora(self):
        self.assertEqual(self.install(), str(self.destination))
        self.assertEqual(main.file_sha256(self.source), main.file_sha256(self.destination))
        self.commit.assert_called_once_with()
        self.assertEqual(list(self.destination.parent.iterdir()), [self.destination])

    def test_accepts_nested_source_path(self):
        directory = self.source_root / "output" / "run"
        directory.mkdir(parents=True)
        self.source.rename(directory / "final.safetensors")
        self.install("/output/run/final.safetensors")
        self.assertEqual(self.destination.read_bytes(), b"trained weight")

    def test_reuses_matching_weight(self):
        self.install()
        self.commit.reset_mock()
        with patch.object(main.shutil, "copy2") as copy:
            self.install()
            copy.assert_not_called()
        self.commit.assert_not_called()

    def test_replaces_outdated_weight_without_touching_other_models(self):
        self.destination.parent.mkdir(parents=True)
        self.destination.write_bytes(b"old weight")
        unrelated = self.destination.parent / "unrelated.safetensors"
        unrelated.write_bytes(b"unrelated weight")
        self.install()
        self.assertEqual(self.destination.read_bytes(), self.source.read_bytes())
        self.assertEqual(unrelated.read_bytes(), b"unrelated weight")
        self.commit.assert_called_once_with()

    def test_verification_failure_preserves_old_weight_and_cleans_up(self):
        self.destination.parent.mkdir(parents=True)
        self.destination.write_bytes(b"old weight")
        with patch.object(
            main.shutil, "copy2",
            side_effect=lambda source, target: Path(target).write_bytes(b"corrupted"),
        ):
            with self.assertRaisesRegex(RuntimeError, "SHA-256 verification failed"):
                self.install()
        self.assertEqual(self.destination.read_bytes(), b"old weight")
        self.assertEqual(list(self.destination.parent.iterdir()), [self.destination])
        self.commit.assert_not_called()

    def test_copy_failure_cleans_up_without_committing(self):
        with patch.object(main.shutil, "copy2", side_effect=OSError("copy failed")):
            with self.assertRaisesRegex(OSError, "copy failed"):
                self.install()
        self.assertEqual(list(self.destination.parent.iterdir()), [])
        self.commit.assert_not_called()

    def test_commit_failure_is_reported(self):
        self.commit.side_effect = RuntimeError("commit failed")
        with self.assertRaisesRegex(RuntimeError, "commit failed"):
            self.install()

    def test_rejects_invalid_destination_names(self):
        for filename in ("", ".", "..", "../escape.safetensors", "/tmp/escape.safetensors"):
            with self.subTest(filename=filename):
                with self.assertRaisesRegex(ValueError, "plain filename"):
                    self.install(filename=filename)
        self.commit.assert_not_called()

    def test_rejects_source_path_outside_volume(self):
        with self.assertRaisesRegex(ValueError, "inside the source volume"):
            self.install("../escape.safetensors")
        self.commit.assert_not_called()

    def test_mounts_requested_source_volume_on_cpu_installer(self):
        source_volume = Mock()
        with (
            patch.object(main.modal.Volume, "from_name", return_value=source_volume) as volume,
            patch.object(main.install_lora, "with_options") as configure,
        ):
            main.prepare_lora("training-volume", "output/final.safetensors", "final.safetensors")
            volume.assert_called_once_with("training-volume")
            configure.assert_called_once_with(
                volumes={main.MODELS_DIR: main.models, main.SOURCE_DIR: source_volume}
            )
            configure.return_value.remote.assert_called_once_with(
                "output/final.safetensors", "final.safetensors"
            )


class DownloadTests(unittest.TestCase):
    def test_downloads_requested_model_using_existing_cache(self):
        with patch.object(main, "download_models") as download:
            main.download_model.local("example/base-model", "split_files/model.safetensors", "diffusion_models")
            download.assert_called_once_with(
                "example/base-model",
                [("split_files/model.safetensors", "diffusion_models")],
                main.HUB_CACHE_DIR,
            )

    def test_rejects_unsupported_model_subfolders(self):
        with patch.object(main, "download_models") as download:
            with self.assertRaisesRegex(ValueError, "Unsupported model subfolder"):
                main.download_model.local("example/base-model", "model.safetensors", "../escape")
            download.assert_not_called()

    def test_download_errors_are_reported(self):
        with patch.object(main, "download_models", side_effect=RuntimeError("download failed")):
            with self.assertRaisesRegex(RuntimeError, "download failed"):
                main.download_model.local("example/base-model", "model.safetensors")


class DownloadModelsTests(unittest.TestCase):
    def test_replaces_dangling_symlink(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(main, "MODELS_DIR", str(root / "models")))
        self.enterContext(patch.object(main.modal.Volume, "from_name"))
        cached = root / "cache" / "model.safetensors"
        cached.parent.mkdir()
        cached.write_bytes(b"weights")
        dest = root / "models" / "checkpoints" / "model.safetensors"
        dest.parent.mkdir(parents=True)
        dest.symlink_to(root / "cache" / "gone.safetensors")
        hub = Mock(hf_hub_download=Mock(return_value=str(cached)))
        with patch.dict("sys.modules", {"huggingface_hub": hub}):
            main.download_models("example/repo", [("model.safetensors", "checkpoints")], str(root / "hub"))
        hub.hf_hub_download.assert_called_once()
        self.assertEqual(dest.read_bytes(), b"weights")


if __name__ == "__main__":
    unittest.main()

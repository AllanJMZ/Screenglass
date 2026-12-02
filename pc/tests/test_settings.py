from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from screenglass.config import ReceiverConfig
from screenglass.settings import load_settings, save_settings


class SettingsPersistenceTests(unittest.TestCase):
    def test_save_and_reload_settings_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            settings_file = Path(tmpdir) / "Screenglass" / "settings.json"
            original = ReceiverConfig(
                host="192.168.1.50",
                port=28000,
                mode="usb",
                recordings_dir=Path(tmpdir) / "videos",
                recording_format="mkv",
                adb_executable=r"C:\platform-tools\adb.exe",
            )

            saved_path = save_settings(original, path=settings_file)
            self.assertEqual(saved_path, settings_file)
            self.assertTrue(settings_file.exists())

            reloaded = load_settings(path=settings_file)
            self.assertEqual(reloaded.host, "192.168.1.50")
            self.assertEqual(reloaded.port, 28000)
            self.assertEqual(reloaded.mode, "usb")
            self.assertEqual(reloaded.recordings_dir, Path(tmpdir) / "videos")
            self.assertEqual(reloaded.recording_format, "mkv")
            self.assertEqual(reloaded.adb_executable, r"C:\platform-tools\adb.exe")

    def test_corrupted_settings_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            settings_file = Path(tmpdir) / "settings.json"
            settings_file.write_text("{invalid json", encoding="utf-8")

            reloaded = load_settings(path=settings_file)
            self.assertEqual(reloaded.port, 27183)
            self.assertEqual(reloaded.mode, "tcp")
            self.assertEqual(reloaded.recording_format, "mp4")


if __name__ == "__main__":
    unittest.main()


"""在没有同级项目、生产配置或网络服务的临时目录验证公开入口。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class Standalone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "gateway"
        shutil.copytree(ROOT / "scripts", self.root / "scripts")
        shutil.copytree(ROOT / "tests", self.root / "tests", ignore=shutil.ignore_patterns("__pycache__"))

    def invoke(self, script, *args, **env):
        return subprocess.run([sys.executable, "-B", script, *args], cwd=self.root,
                              env={"PATH": os.environ["PATH"], **env}, timeout=10,
                              text=True, capture_output=True)

    def test_help_requires_no_external_project(self):
        for script in ("media", "concurrency", "asr_end", "tts_timeouts", "live_calls"):
            with self.subTest(script=script):
                result = self.invoke(f"tests/{script}.py", "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("--help", result.stdout)

    def test_legacy_caller_uses_file_relative_config(self):
        # 从不同工作目录以首版拨测端的方式加载。不能导入调用方的同名模块。
        (self.root / "route_config.py").write_text("raise RuntimeError('shadowed')\n")
        result = self.invoke("-c", """
import runpy, sys
from pathlib import Path
original = sys.path[:]
settings = runpy.run_path("scripts/start.py")
assert sys.path == original
assert "route_config" not in sys.modules
assert not Path(".local").exists()
for name in ("read_settings", "openai_settings", "local_settings"):
    assert callable(settings[name]), name
assert "OPENAI_API_KEY" in settings["OPENAI_NAMES"]
print(settings["client_tts_timeout_ms"]())
""", COMPAT_TTS_TOTAL_TIMEOUT_MS="40500")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "42500")

    def test_metadata_does_not_disclose_or_replace_credentials(self):
        result = self.invoke("scripts/route_config.py", "--prepare")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"version": 1, "clientTtsTimeoutMs": 32000})
        data = self.root / ".local/compat.env"
        self.assertEqual(data.stat().st_mode & 0o077, 0)
        original = data.read_bytes()
        for total, expected in (("2400", 12000), ("42000", 44000)):
            result = self.invoke("scripts/route_config.py", "--prepare", COMPAT_TTS_TOTAL_TIMEOUT_MS=total)
            self.assertEqual(json.loads(result.stdout), {"version": 1, "clientTtsTimeoutMs": expected})
            self.assertEqual(data.read_bytes(), original)

    def test_malformed_file_stays_private(self):
        path = self.root / ".local"
        path.mkdir()
        config = path / "compat.env"
        config.write_text("ALIYUN_AK_ID=private-fixture\nALIYUN_AK_ID=duplicate\n")
        result = self.invoke("scripts/route_config.py", "--prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("private-fixture", result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Launch the gateway using only the project's local configuration copy."""

from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path


def _load_config():
    # 首版拨测端通过 run_path 从任意目录加载本文件，不能依赖脚本目录在 sys.path 中。
    path = Path(__file__).resolve().with_name("route_config.py")
    spec = spec_from_file_location("route_config", path)
    config = module_from_spec(spec)
    spec.loader.exec_module(config)
    return config


# 仅保留已发布拨测端实际使用的入口。新调用方使用 route_config.py --prepare。
_config = _load_config()
ROOT = _config.ROOT
OPENAI_NAMES = _config.OPENAI_NAMES
read_settings = _config.read_settings
local_settings = _config.local_settings
openai_settings = _config.openai_settings
client_tts_timeout_ms = _config.client_tts_timeout_ms


def main():
    jar = ROOT / "target" / "speech-compat-gateway-0.1.0-SNAPSHOT.jar"
    if not jar.is_file():
        raise SystemExit(f"请先构建：{ROOT / 'scripts/build.sh'} package")
    env = {**os.environ, **local_settings(), **openai_settings(), "COMPAT_PORT": "18120"}
    env.pop("COMPAT_REALTIME_URL", None)
    os.execvpe("java", ["java", "-jar", str(jar)], env)


if __name__ == "__main__":
    main()

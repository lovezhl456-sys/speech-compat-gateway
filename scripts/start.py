#!/usr/bin/env python3
"""Launch the gateway using only the project's local configuration copy."""

import os
from route_config import ROOT, local_settings, openai_settings


def main():
    jar = ROOT / "target" / "speech-compat-gateway-0.1.0-SNAPSHOT.jar"
    if not jar.is_file():
        raise SystemExit(f"请先构建：{ROOT / 'scripts/build.sh'} package")
    env = {**os.environ, **local_settings(), **openai_settings(), "COMPAT_PORT": "18120"}
    env.pop("COMPAT_REALTIME_URL", None)
    os.execvpe("java", ["java", "-jar", str(jar)], env)


if __name__ == "__main__":
    main()

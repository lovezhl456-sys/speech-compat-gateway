"""跨仓启动契约。每个组合使用独立文件和进程，不访问现有配置或语音服务。"""

import argparse
from itertools import product
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CAPTURE = ROOT / "tests/support/launch_capture.py"
PROVIDER_KEYS = (
    "TENCENT_ASR_APP_ID", "TENCENT_ASR_SECRET_ID", "TENCENT_ASR_SECRET_KEY",
    "ALIYUN_NLS_APP_KEY", "ALIYUN_AK_ID", "ALIYUN_AK_SECRET",
)
COMPAT_KEYS = PROVIDER_KEYS + (
    "TENCENT_ASR_URL", "ALIYUN_NLS_URL", "ALIYUN_NLS_TOKEN_URL", "ALIYUN_NLS_VOICE",
)


def prepare(base, client, gateway, ready):
    view = base / "mjsip-call-test"
    media = base / "mjsip-media-gateway"
    service = base / "speech-compat-gateway"
    for folder in (view, media / ".local", media / "scripts", media / "target",
                   service / ".local", service / "target", base / "run", base / "bin"):
        folder.mkdir(parents=True)
    for name in ("unified-gateway.py", "compat-routes.py", "business-echo.py", "configure.py",
                 "start-compat.command"):
        shutil.copy2(client / name, view / name)
    if (client / "dial").is_dir():
        shutil.copytree(client / "dial", view / "dial", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(gateway / "scripts", service / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    # 旧版启动器强制加载媒体项目的工具链。模拟路径只提供空脚本和 Java 替身。
    (media / "scripts/toolchain.sh").write_text("# fixture\n")
    (media / ".local/openai-live.env").write_text("OPENAI_API_KEY=fixture-media\n")
    (media / ".local/moss-realtime.env").write_text("MOSS_API_KEY=fixture-moss\n")
    (media / ".local/streaming-cascade.env").write_text("".join(f"{k}=fixture\n" for k in PROVIDER_KEYS))
    (service / ".local/openai-live.env").write_text("OPENAI_API_KEY=fixture-compat\n")
    config = service / ".local/compat.env"
    if ready:
        config.write_text("".join(f"{k}=existing\n" for k in COMPAT_KEYS))
        config.chmod(0o600)
    jar = media / "target/mjsip-media-gateway-0.1.0-SNAPSHOT.jar"
    jar.write_bytes(b"fixture")
    (service / "target/speech-compat-gateway-0.1.0-SNAPSHOT.jar").write_bytes(b"fixture")
    shutil.copy2(CAPTURE, view / "launch_capture.py")
    shutil.copy2(CAPTURE, base / "bin/java")
    (base / "bin/java").chmod(0o700)
    (base / "bin/python3").symlink_to(sys.executable)
    return view, media, service, config, jar


def run_case(client, gateway, ready, layout, expect_init, rollback=None):
    with tempfile.TemporaryDirectory(prefix="dial contracts ") as tmp:
        base = Path(tmp)
        view, media, service, config, jar = prepare(base, client, gateway, ready)
        env = {"HOME": tmp, "PATH": f"{base}/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
               "COMPAT_REALTIME_URL": "ws://127.0.0.1:1/test", "PYTHONDONTWRITEBYTECODE": "1"}

        def check(cmd, marker="launch-contract-ok", rejected=False):
            result = subprocess.run(cmd, env=env, cwd=base, capture_output=True, text=True, timeout=15)
            if any(v in result.stdout + result.stderr for v in ("fixture-compat", "fixture-media", "fixture-moss")):
                raise AssertionError("不应输出配置值")
            if rejected:
                if (result.returncode == 0 or "请先初始化兼容网关" not in result.stderr or
                        marker in result.stdout or config.exists()):
                    raise AssertionError("未初始化旧网关需要明确提示，并保持原状")
            elif result.returncode or marker not in result.stdout:
                last = result.stderr.strip().splitlines()[-1:] or ["缺少成功回执"]
                raise AssertionError(f"{Path(cmd[0]).name} 启动验证失败 {last[0]}")

        if layout == "unified":
            cmd = [sys.executable, "-B", view / "unified-gateway.py", jar, media, base / "run", "5070", "8088"]
        else:
            check([view / "start-compat.command", "--help"], marker="--existing-compat")
            cmd = [sys.executable, "-B", view / "launch_capture.py", "split"]
        start = [service / "scripts/start.sh"]
        if expect_init:
            # 旧服务不提供 --prepare。用户先启动网关，再重试原拨测命令。
            check(cmd, rejected=True)
            check(start)
        previous = config.read_bytes() if config.exists() else None
        check(cmd)
        first = config.read_bytes()
        if not first or (previous is not None and previous != first) or config.stat().st_mode & 0o077:
            raise AssertionError("兼容文件被替换、为空或权限过宽")
        check(start)
        if config.read_bytes() != first:
            raise AssertionError("网关重启不得重新生成凭据")
        if rollback:
            # 在同一临时目录切换服务端脚本，保留刚才实际生成的配置。
            (service / "scripts").rename(base / "new-scripts")
            shutil.copytree(rollback / "scripts", service / "scripts")
            check(start)
            check(cmd)
            if config.read_bytes() != first:
                raise AssertionError("回退后凭据发生变化")
            print("网关回退后复用新版本配置通过")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--legacy-client", required=True, type=Path, help="固定首版拨测仓库目录")
    cli.add_argument("--client", type=Path, help="待测拨测仓库目录")
    cli.add_argument("--legacy-gateway", type=Path, help="固定首版网关仓库目录")
    args = cli.parse_args()
    clients = {"legacy": args.legacy_client.resolve()}
    gateways = {"current": ROOT}
    if args.client:
        clients["current"] = args.client.resolve()
    if args.legacy_gateway:
        gateways["legacy"] = args.legacy_gateway.resolve()
    cases = product(clients, gateways, (False, True), ("unified", "split"))
    for client, gateway, ready, layout in cases:
        needs_init = client == "current" and gateway == "legacy" and not ready
        print(f"client={client} gateway={gateway} existing={ready} layout={layout}", flush=True)
        rollback = gateways.get("legacy") if gateway == "current" and not ready else None
        run_case(clients[client], gateways[gateway], ready, layout, needs_init, rollback)
        print("初始化后重试通过" if needs_init else "通过")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""只在合成工作区运行，检查启动参数。产出回执，不输出任何配置值。"""

import json
import os
from pathlib import Path
import runpy
import sys


def require(value, name):
    if not value:
        raise AssertionError(name)


def check_unified(env):
    profile = json.loads(env["SPRING_APPLICATION_JSON"])["gateway"]["routing"]
    require(len(profile["routes"]) == 9, "分机数")
    for route in ("9910", "9913", "9914"):
        require(profile["routes"][route]["profile"] == "compat", "兼容分机")
    compat = profile["profiles"]["compat"]
    require(compat["streaming"]["aliyun-synthesis-timeout-ms"] == 32000, "合成超时")
    require(compat["live"]["api-key"] == "fixture-compat", "兼容配置来源")
    require(env["OPENAI_API_KEY"] == "fixture-media", "媒体配置来源")


def check_split():
    # 使用真实分机入口构建环境，只替换端口占用检查和启动子进程的边界。
    path = Path(__file__).with_name("compat-routes.py")
    run = runpy.run_path(str(path))["run"]
    sys.argv = [str(path), "9913"]
    children = []

    class Captured(Exception):
        pass

    def child(stack, cmd, env, log, port):
        children.append(port)
        if port == 18120:
            require(Path(cmd[0]).name == "start.sh", "兼容服务启动命令")
            return None
        require(children == [18120, 18113], "分机子进程")
        require(cmd[:2] == ["java", "-jar"], "媒体启动命令")
        require(env["SPEECH_MODE"] == "openai-live-client", "分机模式")
        require(env["OPENAI_API_KEY"] == "fixture-compat", "分机配置来源")
        require(env["ALIYUN_NLS_SYNTHESIS_TIMEOUT_MS"] == "32000", "分机超时")
        raise Captured

    run.__globals__.update(check_ports=lambda *args: None, child=child)
    try:
        run()
    except Captured:
        return
    raise AssertionError("分机入口未启动媒体子进程")


def main():
    if sys.argv[1:] == ["split"]:
        check_split()
    else:
        require(sys.argv[1] == "-jar", "启动参数")
        require(Path(sys.argv[2]).read_bytes() == b"fixture", "临时 JAR")
        if os.environ.get("SPEECH_MODE") == "external":
            check_unified(os.environ)
        else:
            require(os.environ["COMPAT_PORT"] == "18120", "网关服务端口")
            require(os.environ["OPENAI_API_KEY"] == "fixture-compat", "网关配置来源")
            require("COMPAT_REALTIME_URL" not in os.environ, "测试出口隔离")
    print("launch-contract-ok")


if __name__ == "__main__":
    main()

# 语音兼容网关 · 开发与验证

## 先用本地替身验证合成

准备 JDK 17 或更高版本、Maven 3.9、Python 3.12、Bash 和可用回环端口。首次构建会下载依赖。以下在根目录执行，使用本地模型替身，无需配置云端凭据。若构建版本发生变化，先核对 [pom.xml](../../pom.xml) 和 [CI 命令](../../.github/workflows/verify.yml)。

~~~sh
bash scripts/build.sh verify
logs=$(mktemp -d "${TMPDIR:-/tmp}/speech-test.XXXXXXXX")
python3 tests/tts_timeouts.py --compat-jar target/speech-compat-gateway-0.1.0-SNAPSHOT.jar --output-dir "$logs"
~~~

[时序回归](../../tests/tts_timeouts.py)会刻意触发 `TaskFailed`。看进程退出码、断言、超时分类和失败后的下一次成功，不要只统计错误字符串。复核后清理本轮 `$logs`。

## 示例改动 · 诊断有首帧但后续停顿

先区分等待上游就绪、等待首块音频、音频间隔过长和总时限。对照短任务成功、持续有进度的长任务、复用连接停顿以及下游断开的场景。超时应归还容量，失败连接不能带着旧音频进入下一任务。

修改共享生命周期时加查[尾句](../../tests/asr_end.py)和[并发回压](../../tests/concurrency.py)。改配置接口时，按 CI 的固定旧客户端运行[版本组合](../../tests/check_dial_compat.py)。单个 ZIP 不含这些旧版本。真实线路只在授权环境中另验。

[查找源码](code-map.md) · [选择任务提示词](prompts.md)

[文档目录](README.md) · [项目约定](../../AGENTS.md) · [项目首页](../../README.md)

# OpenAI 语音兼容网关

本机服务在 `127.0.0.1:18120` 兼容项目所用的腾讯 `8k_zh`、阿里 `CreateToken` 和普通语音合成。MjSIP 的现有 Java SDK 照常收发协议。真实转写使用 `gpt-live-transcribe`，合成使用 `gpt-realtime-2.1-mini`。

[Agent 文档](docs/agent/README.md) · [项目约定](AGENTS.md) · [可直接使用的提示词](docs/agent/prompts.md)

在编程工具中打开项目根目录，使用 DeepSeek Flash 等模型时，先让助手读取 `AGENTS.md`。单独验证配置兼容、语音连接和超时，区分本地替身与真实拨测。

## 拨测入口

[打开现有 8080 拨测页](http://127.0.0.1:8080/mjsip-call-test/)。

| 分机 | 对照分机 | 经过 18120 的功能 |
|---|---|---|
| [9910 · 复述](http://127.0.0.1:8080/mjsip-call-test/?route=9910) | 9900 | 识别和合成 |
| [9913 · 委派播报](http://127.0.0.1:8080/mjsip-call-test/?case=openai-client-single) | 9903 | 合成 |
| [9914 · 查订单](http://127.0.0.1:8080/mjsip-call-test/?route=9914) | 9904 | 识别和合成 |

FreeSWITCH 将所有分机桥接到同一个语音中控 SIP/UDP 5070。语音中控按 SIP Request-URI 分流，三个对照分机选择语音网关的 18120 兼容端点。

## 启停

1. 安装 JDK 17 或更高版本、Maven 3.9 和 Python 3。首次运行 `./scripts/build.sh package` 下载项目依赖。已有完整缓存时可用 `./scripts/build.sh -o package`。可用 `MAVEN_REPO_LOCAL` 指定缓存目录。
2. 需要运行真实服务时，先执行 `mkdir -p .local`。首次配置把 MjSIP 项目的 `.local/openai-live.env` 完整复制到本项目的 `.local/openai-live.env`，副本权限设为 `0600`。新服务读取副本中的 `OPENAI_API_KEY` 与 `OPENAI_LIVE_HTTP_PROXY`。轮换密钥时分别更新副本和原文件，并重启对应服务。
3. 运行 `./scripts/start.sh` 启动语音网关。首次启动会生成本项目的 `.local/compat.env`，供语音中控和语音网关完成协议鉴权。字段见 [配置模板](config/compat.env.example)。
4. 在 [拨测项目](https://github.com/lovezhl456-sys/mjsip-call-test) 运行 `./start.command` 启动语音中控和拨测服务。首次部署探针代理时使用拨测项目的 `install-navigation.py`。浏览器继续使用 8080 入口。
5. 在各自终端按 Ctrl+C 可分别停止拨测服务和语音网关。

## 单仓构建与联调约定

[工具链入口](scripts/toolchain.sh) 支持 `JAVA_HOME`、`MAVEN_HOME` 和系统 PATH。已有工作区未显式指定 Java 和 Maven 时，仍可使用媒体网关的工具链脚本及依赖缓存。可通过 `MJSIP_GATEWAY_DIR` 选择媒体仓库，或通过 `SPEECH_TOOLCHAIN` 指向受信任的本机工具链脚本。单仓构建无需媒体仓库、语音账号或 FreeSWITCH。

[兼容配置命令](scripts/route_config.py) 与启动脚本分离。拨测端可执行 `python3 scripts/route_config.py --prepare`，首次创建权限为 0600 的 `.local/compat.env`，再次运行保留原值并检查必填项。标准输出只含协议版本 `version=1` 和客户端合成超时 `clientTtsTimeoutMs`。默认值为 32000 毫秒，计算时在服务端总期限上加 2000 毫秒，最少 12000 毫秒。配置值留在本机文件，终端和日志不应输出密钥。

### 旧拨测端与升级顺序

首版拨测端用 `runpy.run_path` 加载启动脚本，读取兼容参数和合成超时。网关为它保留必要入口，按脚本自身位置加载配置。新接入请使用上面的配置命令，避免依赖 Python 内部符号。

- 单独升级网关时，首版拨测端的统一入口和 9913 分机都能继续启动。
- 使用新版拨测端搭配首版网关时，先启动网关生成本机兼容配置。若安装目录已有配置，重启会保留原值。回退到旧版本也沿用同一配置。
- [自动检查](.github/workflows/verify.yml)先独立构建，再检出[固定首版拨测端](https://github.com/lovezhl456-sys/mjsip-call-test/tree/650d580b99d64d69a6ad65791130e500687cb0aa)验证两种入口。可在仓库根目录运行 `python3 tests/check_dial_compat.py --legacy-client ../legacy-client`，参数指向该版本的检出目录。测试只复制启动代码并生成临时配置，Java 进程由替身接收参数，不接入真实媒体服务。

## 架构与数据流

[Gateway](src/main/java/com/remond/speechcompat/Gateway.java) 负责握手、限流、会话注册和资源池。[SpeechCall](src/main/java/com/remond/speechcompat/SpeechCall.java) 负责单通话的写队列、截止时间、异常和释放。转写尾句与终态由 [AsrCall](src/main/java/com/remond/speechcompat/AsrCall.java) 处理，合成关联、取消与复用由 [TtsCall](src/main/java/com/remond/speechcompat/TtsCall.java) 处理。新增协议行为时先确认归属，保留两路独立容量和原有终态顺序。

```mermaid
flowchart LR
    P["浏览器 / SIP 主叫"] --> F["现有 FreeSWITCH"]
    F -->|"SIP 5070 · 保留被叫分机"| N["一个语音中控 · 按被叫分流"]
    N -->|"9900 / 9903 / 9904"| V["原腾讯 / 阿里链路"]
    N -->|"9910 / 9914 · 腾讯兼容协议"| C["语音兼容网关 · 18120"]
    N -->|"9910 / 9913 / 9914 · 阿里兼容协议"| C
    N -->|"9913"| L["GPT-Live / Luna"]
    E["新项目内的密钥副本"] --> C
    C <-->|"PCM 与最终转写"| A["GPT-Live-Transcribe"]
    C <-->|"文本与音频"| T["GPT-Realtime-2.1-mini"]
```

```mermaid
sequenceDiagram
    participant P as 主叫
    participant M as 语音中控 9910
    participant C as 兼容网关
    participant A as OpenAI ASR
    participant B as 业务
    participant T as OpenAI TTS
    M->>C: 腾讯 SDK 签名建连
    C->>A: 建立独立转写会话
    C-->>M: 返回就绪
    P->>M: 说话
    M->>C: 8 kHz PCM
    C-->>M: 句首事件
    C->>A: 24 kHz PCM，断句后提交
    A-->>C: 对应 item_id 的最终转写
    C-->>M: 腾讯稳态结果
    M->>B: 创建业务轮次
    B-->>M: 业务文本
    M->>C: Token 与 StartSynthesis
    C->>T: 请求朗读
    T-->>C: 流式音频
    C-->>M: 8 kHz PCM
    M-->>P: 播放
    opt 用户插话
        M->>C: 关闭旧 TTS 任务
        C->>T: 取消合成
        M->>B: 取消旧业务轮次
    end
```

## 验收入口

仓库根目录下的以下命令使用临时端口和本地模拟上游，不发起真实模型请求。先完成 JAR 构建。独立测试共用 [协议客户端和模拟服务](tests/support/)，不从其他测试文件导入实现。

```sh
python3 -m unittest discover -s tests -v
python3 tests/asr_end.py
python3 tests/concurrency.py
python3 tests/tts_timeouts.py --compat-jar target/speech-compat-gateway-0.1.0-SNAPSHOT.jar --output-dir .local/test-tts
```

完整通话联调还需要媒体 JAR、`MJSIP_GATEWAY_DIR/tests/media` 下的通话夹具，以及拨测项目的 `dial/routes.py` 与 `dial/echo.py`。默认查找同级 `mjsip-media-gateway` 和 `mjsip-call-test`，可分别设置 `MJSIP_GATEWAY_DIR` 和 `MJSIP_CALL_TEST_DIR`。仅运行帮助或上面的本地测试时无需准备这些组件。此前版本的实际联调范围见[历史验收记录](ACCEPTANCE.md)。

- `tests/media.py --ephemeral` 用实际 SDK 和 SIP/RTP 直连测试本机 OpenAI 夹具。
- `python3 tests/asr_end.py` 用本地 WebSocket 夹具验证停止上传后提交尾句、等待已上传音频的稳态结果、发送成功终态以及错误时回收连接。
- `tests/media.py --ephemeral --through-switch` 另起隔离 FreeSWITCH，跑同一组桥接用例。
- 两种电话测试均可加 `--long-tts`，验证 9910 和 9913 收到持续合成约 12.5 秒的任务尾音。可用 `--media-jar` 指定语音中控制品。
- `tests/tts_timeouts.py --compat-jar JAR --output-dir DIR` 核对长任务的完整 PCM、阶段超时、慢读、断开和复用旧事件。
- `tests/concurrency.py` 只连本地夹具，验证 ASR／TTS 独立准入、慢读和超时回收、TTS 连接复用及旧任务隔离。两个脚本都支持 `--compat-jar` 和 `--output-dir`。
- `tests/live_calls.py .local/measure --routes 9900 9910 --sample order-2 --barge --rounds 30 --parallel 6` 走现有 FreeSWITCH 测云端线路，生成逐轮 JSON 和双声道 WAV，左声道为上行、右声道为返听。自动插话指标按录音间隙识别候选边界，需结合录音核对旧音与新音。实际云端拨测按账号用量计费。
- `/healthz` 返回 ASR／TTS 各自的活动会话、限额、空闲 TTS 上游数及分类计数。日志记录上游建连、会话就绪、提交到最终转写、发起生成到首块 PCM 和网关首块 PCM 发出等阶段。

## 并发和超时

环境变量 `COMPAT_ASR_LIMIT` 与 `COMPAT_TTS_LIMIT` 默认各为 64。名额按兼容协议独立计数，从 WebSocket 建立起占用，连接及上游任务清理后释放。超限沿用 WebSocket `1013 Busy`。

网关按会话顺序异步发送兼容协议的结果和 PCM，慢读下游触发写入超时并回收该会话。ASR 最终转写等待期限由 `COMPAT_ASR_RESULT_TIMEOUT_MS` 配置，默认 12000 毫秒，从该句提交时开始计时。通话中的静音和断句继续沿用原协议。

TTS 客户端在 WebSocket 建立后有 3 秒提交 `StartSynthesis`。有效请求按以下期限执行，单位为毫秒。

| 环境变量 | 默认值 | 适用阶段 |
| --- | --- | --- |
| `COMPAT_TTS_READY_TIMEOUT_MS` | 5000 | 等待上游冷连接就绪 |
| `COMPAT_TTS_FIRST_AUDIO_TIMEOUT_MS` | 6000 | 提交合成后等待首块 PCM |
| `COMPAT_TTS_AUDIO_IDLE_TIMEOUT_MS` | 5000 | 下游上一块写完后，等待下一块有效 PCM 或完成事件 |
| `COMPAT_TTS_TOTAL_TIMEOUT_MS` | 30000 | 从 `StartSynthesis` 起的合成总时限 |

下游写入期间仍执行独立的发送限制和合成总时限。超时返回原有的 `TaskFailed`，阶段原因可在 `/healthz` 的 `tts_ready_timeout`、`tts_first_audio_timeout`、`tts_audio_idle_timeout`、`tts_total_timeout` 计数中查看。调整总时限时，启动 18120 和拨测服务使用相同的 `COMPAT_TTS_TOTAL_TIMEOUT_MS`，使 9913 的单句等待能覆盖上游期限和终止事件。

TTS 只保留正常结束、能够校验响应归属的上游连接。每条连接一次服务一个任务，空闲 30 秒回收，取消或失败后关闭。默认最多保留 4 条，可通过 `COMPAT_TTS_IDLE_LIMIT` 调整，设为 0 时每个任务新建上游连接。连接复用不会提前发起合成请求。

## 许可证

本仓库自有代码和文档采用 [Apache License 2.0](LICENSE)。

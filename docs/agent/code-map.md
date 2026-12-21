# 语音兼容网关 · 源码地图

**先区分连接、单次任务和调用方。** [Gateway](../../src/main/java/com/remond/speechcompat/Gateway.java) 管理连接准入和资源。每条通话在 `SpeechCall` 下维护写入、截止时间与关闭。识别与合成分别维护自己的协议状态。

配置协议看 [route_config.py](../../scripts/route_config.py) 的 `client_tts_timeout_ms`。新调用方读取元数据。旧版从任意工作目录加载 [start.py](../../scripts/start.py)，必须按脚本自身位置定位配置模块。

## 从问题定位文件

| 现象 | 负责的文件 | 优先检查 |
| --- | --- | --- |
| 启动器报配置错误 | [配置契约](../../scripts/route_config.py) · [旧入口](../../scripts/start.py) | 旧客户端从任意目录用 `run_path` 加载。保留按文件位置加载和已有函数，避免依赖当前目录 |
| 握手失败或并发占满 | [Gateway](../../src/main/java/com/remond/speechcompat/Gateway.java) → [SpeechCall](../../src/main/java/com/remond/speechcompat/SpeechCall.java) | 区分握手、会话配额、写队列和终态释放。断开后检查名额能否再次使用 |
| 识别漏掉最后一句 | [AsrCall](../../src/main/java/com/remond/speechcompat/AsrCall.java) → [AsrTurns](../../src/main/java/com/remond/speechcompat/AsrTurns.java) | 对照[尾句测试](../../tests/asr_end.py)核查分句和结束信号的顺序 |
| 合成超时或错播上次声音 | [TtsCall](../../src/main/java/com/remond/speechcompat/TtsCall.java) · [TtsTimeouts](../../src/main/java/com/remond/speechcompat/TtsTimeouts.java) | 分清就绪、首音频、空闲、总时限。核对响应归属和[复用测试](../../src/test/java/com/remond/speechcompat/OpenAiTtsReuseTest.java) |

优先使用本地协议替身。不要打印 .local 中的配置、令牌或音频。真实转写、合成与电话线路需要明确授权。

[上手示例](usage.md) · [开发与验证](development.md)

[文档目录](README.md) · [项目约定](../../AGENTS.md) · [项目首页](../../README.md)

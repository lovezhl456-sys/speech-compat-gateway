# Speech Compat Gateway 使用与开发指南

本服务把现有语音 SDK 使用的识别、鉴权和合成协议接到上游语音服务。浏览器拨测页归 [mjsip-call-test](https://github.com/lovezhl456-sys/mjsip-call-test)，媒体中控负责 SIP 路由。这里处理的是语音连接和协议转换。

## 第一次接手

先根据最后一次成功的事件判断是「脚本没启动」「识别缺尾句」还是「合成后没声音」。给 DeepSeek Flash 等助手提供脱敏的阶段、错误名、分机、是否复用连接就够了。不要附 `.local/`、令牌、原音频或完整会话。

这是 Java / Spring Boot WebSocket 服务。从仓库根运行，第一行只需 Python 3.12。后两行需要 JDK 17+、Maven 3.9 和可用的本地回环端口，首次构建会下载依赖。

~~~sh
python3 -m unittest discover -s tests -v
./scripts/build.sh verify
python3 tests/tts_timeouts.py --compat-jar target/speech-compat-gateway-0.1.0-SNAPSHOT.jar --output-dir "$(mktemp -d)"
~~~

第一行验证单仓、旧调用方及配置错误。后两行构建服务，用本地模型替身验证慢启动、有进度的长合成、超时、取消和复用。超时用例会故意触发 `TaskFailed`，以断言和进程退出码判断。它们无需云账号、电话或媒体仓库。若构建产物改名，以 [pom.xml](pom.xml) 和 [CI](.github/workflows/verify.yml) 为准。

## 沿故障查代码

| 现象 | 负责的文件 | 优先检查 |
| --- | --- | --- |
| 启动器报配置错误 | [配置契约](scripts/route_config.py) · [旧入口](scripts/start.py) | 旧客户端从任意目录用 `run_path` 加载。保留按文件位置加载和已有函数，避免依赖当前目录 |
| 握手失败或并发占满 | [Gateway](src/main/java/com/remond/speechcompat/Gateway.java) → [SpeechCall](src/main/java/com/remond/speechcompat/SpeechCall.java) | 区分握手、会话配额、写队列和终态释放。断开后检查名额能否再次使用 |
| 识别漏掉最后一句 | [AsrCall](src/main/java/com/remond/speechcompat/AsrCall.java) → [AsrTurns](src/main/java/com/remond/speechcompat/AsrTurns.java) | 对照[尾句测试](tests/asr_end.py)核查分句和结束信号的顺序 |
| 合成超时或错播上次声音 | [TtsCall](src/main/java/com/remond/speechcompat/TtsCall.java) · [TtsTimeouts](src/main/java/com/remond/speechcompat/TtsTimeouts.java) | 分清就绪、首音频、空闲、总时限。核对响应归属和[复用测试](src/test/java/com/remond/speechcompat/OpenAiTtsReuseTest.java) |

## 使用与兼容

- 只在需要初始化或联调时按[启动说明](README.md)操作。`python3 scripts/route_config.py --prepare` 首次会写本地兼容配置，已有配置须保留。标准输出只含 `version` 和 `clientTtsTimeoutMs`。默认总时限 30 秒，客户端为 32 秒。配置无效时应报错，不能打印值。
- 联调先核对分机。9910 和 9914 经过兼容识别及合成，9913 只通过这里合成。真实上游和通话需单独授权。[验收记录](ACCEPTANCE.md)里的历史结果只适用于当时环境。
- 改启动或超时契约时加查[新旧拨测矩阵](tests/check_dial_compat.py)，沿用 CI 固定版本并核对回退。改共享资源时加查[并发回压](tests/concurrency.py)。报告中分开写配置、回环协议、真实线路各自验证到了哪一步。

> 调试示例　9913 的首段音频正常，第二段后长时间无声。请沿合成回调、空闲计时和客户端截止时间定位，列出一个可复现的失败用例。先用替身，不发起拨测。

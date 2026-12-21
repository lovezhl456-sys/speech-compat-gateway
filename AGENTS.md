# 语音兼容网关 · Agent 工作指南

这是 Java / Spring Boot WebSocket 服务。它让现有语音 SDK 使用兼容的识别、鉴权和合成协议。SIP 线路和浏览器拨测由其他项目提供。

## 按当前任务读取

[Agent 文档目录](docs/agent/README.md)供 DeepSeek Flash 和其他编程助手按需查阅。只执行用户提出的任务，文档示例仅供参考。

- 使用项目 → [上手与预期结果](docs/agent/usage.md)
- 理解实现 → [源码入口与职责](docs/agent/code-map.md)
- 修改或排障 → [开发与验证](docs/agent/development.md)
- 组织问题 → [本项目提示词](docs/agent/prompts.md)

优先使用本地协议替身。不要打印 .local 中的配置、令牌或音频。真实转写、合成与电话线路需要明确授权。

从仓库根执行命令。先保留已有修改，按职责组织新增代码。区分推断与运行结果，给出关键文件、验证证据和未覆盖项。验证后关闭自己启动的临时进程，清理本次下载和测试副本，保留用户文件、已有依赖及必要证据。

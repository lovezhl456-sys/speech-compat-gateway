# 语音兼容网关 · 上手与示例

## 先验证单仓可用

进入仓库根目录，用 Python 3.12 执行。无需媒体仓库、电话、云凭据或 Git 历史。

~~~sh
python3 -m unittest discover -s tests -v
~~~

[启动入口测试](../../tests/test_standalone.py)会在独立临时目录里核对帮助、旧调用方、元数据和错误配置。它不会证明语音模型可用。需要看音频时序时继续到[回环测试](development.md)。

## 配置与使用边界

- 真实启动方式见[主说明](../../README.md)，配置字段见[示例](../../config/compat.env.example)。只在需要初始化的本机环境执行 `python3 scripts/route_config.py --prepare`。首次会写入 `.local/compat.env`。再次运行应保留已有配置，只输出 `version` 与 `clientTtsTimeoutMs`。
- 默认协议版本 1，服务端合成总时限 30 秒时客户端等待为 32 秒。修改环境变量后以实际计算为准。协议配置和真实上游凭据用途不同。
- 9910、9914 经过兼容识别与合成，9913 仅经这里合成。[拨测端](https://github.com/lovezhl456-sys/mjsip-call-test)和语音中控是独立依赖。真实通话另有成本和数据范围。

[查找源码](code-map.md) · [继续验证](development.md)

[文档目录](README.md) · [项目约定](../../AGENTS.md) · [项目首页](../../README.md)

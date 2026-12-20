"""只有 SIP 联调才需要的外部媒体组件。按给定目录解析，避免污染 Python 搜索路径。"""

from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import sys
from unittest.mock import patch

from .loopback import COUNTS, ROOT
from .model import ModelEvents

MEDIA = Path(os.environ.get("MJSIP_GATEWAY_DIR", ROOT.parent / "mjsip-media-gateway"))
SITE = Path(os.environ.get("MJSIP_CALL_TEST_DIR", ROOT.parent / "mjsip-call-test"))
FIXTURES = MEDIA / "tests/media"


def load_module(path):
    if not path.is_file():
        raise SystemExit(f"缺少联调组件 {path}，请检查 MJSIP_GATEWAY_DIR 和 MJSIP_CALL_TEST_DIR")
    spec = spec_from_file_location(path.stem, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def phone_backend():
    return load_module(FIXTURES / "phone.py")


def media_model():
    streaming = load_module(FIXTURES / "streaming_fixture.py")
    streaming.COUNTS = COUNTS
    # 旧媒体夹具使用顶层模块名。仅在启动线程之前解析其两个具名依赖。
    with patch.dict(sys.modules, streaming_fixture=streaming,
                    provider_fixture=load_module(FIXTURES / "provider_fixture.py")):
        live = load_module(FIXTURES / "live_client_fixture.py")

    class MediaModel(ModelEvents, live.LiveClientFixture):
        pass

    return MediaModel

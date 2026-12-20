"""协议客户端、并发测试模型和共用的回压场景。"""

import base64
from contextlib import ExitStack
import hmac
from http.server import ThreadingHTTPServer
import json
import os
import socket
import struct
import time
from urllib.parse import urlencode

from .loopback import health, no_active, start_jar, tone_frame, wait_until
from .model import KEY, OpenAiFixture


ENV = {
    "TENCENT_ASR_APP_ID": "12345",
    "TENCENT_ASR_SECRET_ID": "fixture-id",
    "TENCENT_ASR_SECRET_KEY": "fixture-tencent",
    "ALIYUN_NLS_APP_KEY": "fixture-app",
    "ALIYUN_AK_ID": "fixture-id",
    "ALIYUN_AK_SECRET": "fixture-aliyun",
    "OPENAI_API_KEY": KEY,
    "OPENAI_LIVE_HTTP_PROXY": "",
}
ASR_LIMIT = 64
TTS_LIMIT = 64


def sign(key, value, digest):
    return base64.b64encode(hmac.digest(ENV[key].encode(), value.encode(), digest)).decode()


def asr_path(voice):
    path = "/asr/v2/12345"
    now = int(time.time())
    fields = {
        "engine_model_type": "8k_zh", "voice_format": "1", "needvad": "1",
        "vad_silence_time": "700", "timestamp": str(now), "expired": str(now + 60),
        "voice_id": voice, "secretid": "fixture-id",
    }
    canonical = "&".join(f"{key}={value}" for key, value in sorted(fields.items()))
    fields["signature"] = sign("TENCENT_ASR_SECRET_KEY", "asr.cloud.tencent.com" + path + "?" + canonical, "sha1")
    return path + "?" + urlencode(fields)


def tts_path():
    value = f"{int(time.time()) + 60}.fixture"
    token = value + "." + sign("ALIYUN_AK_SECRET", value, "sha256")
    return "/ws/v1?" + urlencode({"token": token})


class Peer:
    def __init__(self, port, path, receive_buffer=None):
        self.socket = socket.socket()
        self.socket.settimeout(8)
        if receive_buffer:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)
        self.stream = self.socket.makefile("rb")
        try:
            self.socket.connect(("127.0.0.1", port))
            key = base64.b64encode(os.urandom(16)).decode()
            self.socket.sendall((
                f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode())
            status = self.stream.readline()
            assert status.startswith(b"HTTP/1.1 101 "), status
            while self.stream.readline() not in (b"\r\n", b""):
                pass
        except Exception:
            self.close()
            raise

    def close(self):
        self.stream.close()
        self.socket.close()

    def send(self, opcode, body):
        mask = os.urandom(4)
        size = bytes([len(body) | 128]) if len(body) < 126 else b"\xfe" + struct.pack("!H", len(body))
        masked = bytes(value ^ mask[i % 4] for i, value in enumerate(body))
        self.socket.sendall(bytes([0x80 | opcode]) + size + mask + masked)

    def text(self, event):
        self.send(1, json.dumps(event).encode())

    def recv(self):
        header = self.stream.read(2)
        assert len(header) == 2, header
        length = header[1] & 127
        if length in (126, 127):
            length = int.from_bytes(self.stream.read(2 if length == 126 else 8), "big")
        return header[0] & 15, self.stream.read(length)

    def event(self):
        opcode, data = self.recv()
        assert opcode == 1, (opcode, data)
        return json.loads(data)

    def close_code(self):
        opcode, data = self.recv()
        assert opcode == 8, (opcode, data)
        return int.from_bytes(data[:2], "big")

    def start_tts(self, text="隔离拨测。"):
        self.text({
            "header": {"name": "StartSynthesis", "namespace": "SpeechSynthesizer",
                       "task_id": "a" * 32, "appkey": ENV["ALIYUN_NLS_APP_KEY"]},
            "payload": {"text": text, "voice": "aixia", "format": "pcm", "sample_rate": 8000},
        })


class FixtureServer(ThreadingHTTPServer):
    request_queue_size = 128
    slow_tasks = 0
    stall_result = False
    tts_barrier = None
    next_tts_error = None


class Fixture(OpenAiFixture):
    def render_tts(self, command, result, previous):
        barrier = self.server.tts_barrier
        if barrier is not None:
            barrier.wait(6)
        failure = self.server.next_tts_error
        if failure is not None:
            self.server.next_tts_error = None
            assert previous is not None, "lease error test must reuse the existing connection"
            error = {"code": "fixture_rejected"}
            if failure == "old":
                error["event_id"] = previous["metadata"]["compat_request"]
            elif failure == "current":
                error["event_id"] = command["event_id"]
            self.event({"type": "error", "error": error})
            if failure != "old":
                return False
        return super().render_tts(command, result, previous)

    def synthesize_model(self):
        with self.server.lock:
            slow = self.server.slow_tasks > 0
            if slow:
                self.server.slow_tasks -= 1
        if not slow:
            return super().synthesize_model()
        self.read_event("session.update")
        self.event({"type": "session.updated"})
        self.read_event("response.create")
        self.event({"type": "response.created", "response": {"id": "slow-reader"}})
        delta = base64.b64encode(bytes(46_080)).decode()
        for _ in range(700):
            self.event({"type": "response.output_audio.delta", "delta": delta})

    def recognize_model(self):
        if not self.server.stall_result:
            return super().recognize_model()
        self.read_event("session.update")
        self.event({"type": "session.updated"})
        while self.read_event()["type"] != "input_audio_buffer.commit":
            pass
        self.event({"type": "input_audio_buffer.committed", "item_id": "pending"})
        self.read_event()


def open_asr(port, stack, voice):
    peer = Peer(port, asr_path(voice))
    stack.callback(peer.close)
    assert peer.event()["code"] == 0
    return peer


def read_tts(peer):
    audio = bytearray()
    while True:
        opcode, payload = peer.recv()
        if opcode in (0, 2):
            audio.extend(payload)
        else:
            assert opcode == 1 and json.loads(payload)["header"]["name"] == "SynthesisCompleted", payload
            assert len(audio) == 9600, len(audio)
            assert peer.close_code() == 1000
            return audio


def send_asr_turn(peer):
    pcm = b"".join(struct.pack("<h", 1200 if index % 16 < 8 else -1200) for index in range(160))
    peer.send(2, pcm * 5)
    for _ in range(7):
        peer.send(2, bytes(320 * 5))


def expected_pcm(frequency):
    pcm = tone_frame(frequency) * 30
    return b"".join(struct.pack("<h", int(sum(samples) / 3)) for samples in struct.iter_unpack("<hhh", pcm))


def launch(stack, args, fixture, idle_limit, log_name, extra_env=None):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    env = {**os.environ, **ENV, "COMPAT_PORT": str(port),
           "COMPAT_REALTIME_URL": f"ws://127.0.0.1:{fixture.server_port}/v1/realtime",
           "COMPAT_ASR_LIMIT": str(ASR_LIMIT), "COMPAT_TTS_LIMIT": str(TTS_LIMIT),
           "COMPAT_TTS_IDLE_LIMIT": str(idle_limit), "COMPAT_ASR_RESULT_TIMEOUT_MS": "1000",
           **(extra_env or {})}
    start_jar(stack, args.compat_jar, env, args.output_dir / log_name, port)
    return port


def exercise_slow_readers(port, fixture):
    before = health(port)["events"].get("tts_first_audio", 0)
    with ExitStack() as stack:
        fixture.slow_tasks = 2
        for _ in range(2):
            slow = Peer(port, tts_path(), receive_buffer=4096)
            stack.callback(slow.close)
            slow.start_tts()
        wait_until(lambda: health(port)["events"].get("tts_first_audio", 0) >= before + 2, "slow tasks not started", 5)
        idle = Peer(port, tts_path())
        stack.callback(idle.close)
        start = time.monotonic()
        normal = Peer(port, tts_path())
        stack.callback(normal.close)
        normal.start_tts()
        read_tts(normal)
        assert time.monotonic() - start < 2
        assert idle.close_code() == 1000
        elapsed = time.monotonic() - start
        assert 2.7 < elapsed < 3.7, elapsed
        wait_until(lambda: no_active(port), "slow connections were not reclaimed", 6)
        assert health(port)["events"].get("tts_client_backpressure", 0) >= 2
    print(f"2 blocked readers reclaimed, unrelated 3 s deadline fired at {elapsed:.3f} s", flush=True)

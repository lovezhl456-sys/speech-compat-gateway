"""仅供回环测试使用的模型端 WebSocket 和客户端生命周期。"""

import base64
from collections import Counter
import hashlib
from http.server import BaseHTTPRequestHandler
import json
import math
from pathlib import Path
import struct
import subprocess
from threading import Lock
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
COUNTS = Counter()
_LOCK = Lock()


def count(name, delta=1):
    with _LOCK:
        COUNTS[name] += delta
        return COUNTS[name]


def tone_frame(frequency):
    # 20 ms，24 kHz，单声道 S16LE。
    return struct.pack("<480h", *(round(8000 * math.sin(math.tau * frequency * i / 24000)) for i in range(480)))


def wait_until(condition, message, timeout):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            raise AssertionError(message)
        time.sleep(0.02)


def health(port):
    with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as response:
        return json.load(response)


def no_active(port):
    value = health(port)
    return (value["asrActive"] == value["ttsActive"] == 0
            and COUNTS["model_asr_active"] == COUNTS["live_active"] == 0
            and COUNTS["model_tts_active"] == value.get("ttsUpstreamIdle", 0))


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def start_jar(stack, jar, env, log, port):
    if not jar.is_file():
        raise SystemExit(f"找不到网关 JAR {jar}")
    output = stack.enter_context(log.open("w"))
    process = subprocess.Popen(["java", "-jar", str(jar.resolve())], env=env, stdout=output,
                               stderr=subprocess.STDOUT, start_new_session=True)
    stack.callback(stop, process)

    def ready():
        if process.poll() is not None:
            raise AssertionError(f"网关在就绪前退出，查看 {log}")
        try:
            return health(port).get("status") == "UP"
        except (OSError, ValueError):
            return False

    wait_until(ready, f"网关未就绪，查看 {log}", 25)


class ModelSocket(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_request(self, *_):
        pass

    def do_GET(self):
        self.send_error(404)

    def body(self, value):
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def upgrade(self, handle, active):
        key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        digest = hashlib.sha1(key.encode()).digest()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", base64.b64encode(digest).decode())
        self.end_headers()
        self.close_connection = True
        self.connection.settimeout(45)
        count(active)
        try:
            handle()
        except (EOFError, ConnectionError):
            # 取消、超时、释放连接都会令对端主动关闭。
            pass
        finally:
            count(active, -1)

    def read_exact(self, size):
        data = self.rfile.read(size)
        if len(data) != size:
            raise EOFError
        return data

    def frame(self):
        first, second = self.read_exact(2)
        assert first & 128 and second & 128, "期望完整且带掩码的客户端帧"
        size = second & 127
        if size >= 126:
            size = int.from_bytes(self.read_exact(2 if size == 126 else 8), "big")
        assert size <= 1 << 20
        mask = self.read_exact(4)
        body = bytes(value ^ mask[index % 4] for index, value in enumerate(self.read_exact(size)))
        if first & 15 == 8:
            self.wfile.write(b"\x88" + bytes([size]) + body)
            raise EOFError
        return first & 15, body

    def event(self, value):
        data = json.dumps(value, ensure_ascii=False).encode()
        n = len(data)
        size = bytes([n]) if n < 126 else (struct.pack("!BH", 126, n) if n <= 65535 else struct.pack("!BQ", 127, n))
        self.wfile.write(b"\x81" + size + data)

"""模拟网关实际收发的转写和合成事件。"""

import base64
import json
import re
import socket
import struct
import time

from .loopback import COUNTS, ModelSocket, count, tone_frame

KEY = "fixture-openai-key"
LONG_TTS_TAIL = 2450


class ModelEvents:
    def do_GET(self):
        if self.path == "/test/status":
            return self.body(dict(COUNTS))
        if self.path == "/v1/realtime?intent=transcription":
            assert self.headers.get("Authorization") == "Bearer " + KEY
            return self.upgrade(self.recognize_model, "model_asr_active")
        if self.path == "/v1/realtime?model=gpt-realtime-2.1-mini":
            assert self.headers.get("Authorization") == "Bearer " + KEY
            return self.upgrade(self.synthesize_model, "model_tts_active")
        return super().do_GET()

    def read_event(self, kind=None):
        opcode, data = self.frame()
        event = json.loads(data)
        assert opcode == 1
        if kind:
            assert event["type"] == kind, event["type"]
        return event

    def recognize_model(self):
        audio = self.read_event("session.update")["session"]["audio"]["input"]
        assert audio["format"] == {"type": "audio/pcm", "rate": 24000}
        assert audio["transcription"]["model"] == "gpt-live-transcribe" and audio["turn_detection"] is None
        connection = count("model_asr_started")
        if getattr(self.server, "reject_next_asr", False):
            self.server.reject_next_asr = False
            self.event({"type": "error", "error": {"code": "fixture_rejected"}})
            return
        self.event({"type": "session.updated"})
        recorded = bytearray()
        index = 0
        while True:
            event = self.read_event()
            if event["type"] == "input_audio_buffer.append":
                if getattr(self.server, "break_next_asr", False):
                    self.server.break_next_asr = False
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                recorded.extend(base64.b64decode(event["audio"], validate=True))
            elif event["type"] == "input_audio_buffer.clear":
                recorded.clear()
            else:
                assert event["type"] == "input_audio_buffer.commit"
                assert len(recorded) >= 4800 and len(recorded) % 960 == 0, len(recorded)
                samples = tuple(value for (value,) in struct.iter_unpack("<h", recorded[:960]))
                recorded.clear()
                index += 1
                count("model_commits")
                item = f"item-{connection}-{index}"
                self.event({"type": "input_audio_buffer.committed", "item_id": item})
                self.event({"type": "conversation.item.input_audio_transcription.delta",
                            "item_id": item, "delta": "九零"})
                result = {"type": "conversation.item.input_audio_transcription.completed",
                          "item_id": item, "transcript": f"九零七零四二。测试频率{650 + (connection % 8) * 150}。"}
                if getattr(self.server, "individual", False):
                    crossings = sum((a < 0) != (b < 0) for a, b in zip(samples, samples[1:]))
                    source = round(crossings * 25 / 100)
                    result["transcript"] = f"频率{650 + (source - 5) * 150}。"
                elif getattr(self.server, "order_recognition", False):
                    result["transcript"] = "九零七零四二"
                elif getattr(self.server, "single_response", False):
                    result["transcript"] = f"频率{650 + (connection % 8) * 150}。"
                self.event(result)
                self.event({"type": "input_audio_buffer.committed", "item_id": item})
                self.event(result)

    def synthesize_model(self):
        self.connection.settimeout(45)
        connection = count("model_tts_connections")
        session = self.read_event("session.update")["session"]
        assert session["output_modalities"] == ["audio"]
        assert session["audio"]["output"]["format"] == {"type": "audio/pcm", "rate": 24000}
        self.event({"type": "session.updated"})
        previous = None
        task = 0
        while True:
            command = self.read_event()
            if command["type"] == "response.cancel":
                count("model_cancels")
                return
            assert command["type"] == "response.create", command["type"]
            task += 1
            result = {"id": f"response-{connection}-{task}", "metadata": command["response"].get("metadata", {})}
            if not self.render_tts(command, result, previous):
                return
            previous = result

    def render_tts(self, command, result, previous):
        response = command["response"]
        assert response["output_modalities"] == ["audio"] and response["conversation"] == "none"
        assert response["input"] == []
        text = response["instructions"].split("\n\n", 1)[-1]
        if getattr(self.server, "fail_next_tts", False):
            self.server.fail_next_tts = False
            self.event({"type": "error", "error": {"code": "rate_limit_exceeded"}})
            count("model_rejected")
            return False
        match = re.search(r"([0-9]{3,4})[。]?$", text)
        frequency = int(match[1]) if match else (1400 if "查到了" in text else 500)
        self.event({"type": "response.created", "response": result})
        if previous is not None:
            # Deliver old events while a new request owns the same connection.
            self.event({"type": "response.created", "response": previous})
            self.event({"type": "response.output_audio.delta", "response_id": previous["id"],
                        "delta": base64.b64encode(tone_frame(2100)).decode()})
            self.event({"type": "response.done", "response": {**previous, "status": "completed"}})
        if getattr(self.server, "cancel_next_tts", False):
            self.server.cancel_next_tts = False
            self.event({"type": "response.output_audio.delta", "response_id": result["id"],
                        "delta": base64.b64encode(tone_frame(frequency) * 12).decode()})
            cancelled = self.read_event("response.cancel")
            assert cancelled.get("response_id") == result["id"]
            count("model_cancels")
            return False
        if getattr(self.server, "extend_next_tts", False):
            self.server.extend_next_tts = False
            for frame in range(125):
                marker = LONG_TTS_TAIL if frame == 124 else 1650
                pcm = tone_frame(frequency if frame < 115 else marker)
                self.event({"type": "response.output_audio.delta", "response_id": result["id"],
                            "delta": base64.b64encode(pcm).decode()})
                time.sleep(0.1)
            self.event({"type": "response.done", "response": {**result, "status": "completed"}})
            count("model_tts_finished")
            return True
        frames = 30
        pcm = tone_frame(frequency) * frames
        for offset in range(0, len(pcm), 2999):
            self.event({"type": "response.output_audio.delta", "response_id": result["id"],
                        "delta": base64.b64encode(pcm[offset:offset + 2999]).decode()})
        self.event({"type": "response.done", "response": {**result, "status": "completed"}})
        count("model_tts_finished")
        return True


class OpenAiFixture(ModelEvents, ModelSocket):
    """独立回环服务，无需媒体网关或 OpenAI 账号。"""

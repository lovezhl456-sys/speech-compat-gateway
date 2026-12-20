#!/usr/bin/env python3
"""Exercise gateway capacity and slow peers with loopback WebSockets and a fake upstream."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import threading
import time

from support.loopback import COUNTS, ROOT, health, no_active, wait_until
from support.wire import (
    ASR_LIMIT, TTS_LIMIT, Fixture, FixtureServer, Peer, asr_path, exercise_slow_readers,
    expected_pcm, launch, open_asr, read_tts, send_asr_turn, tts_path,
)


def test_admission(port, fixture):
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=16) as pool:
        active = list(pool.map(lambda i: open_asr(port, stack, f"load-{i}"), range(ASR_LIMIT)))
        rejected = Peer(port, asr_path("overload"))
        stack.callback(rejected.close)
        assert rejected.close_code() == 1013
        tasks = [Peer(port, tts_path()) for _ in range(TTS_LIMIT)]
        for peer in tasks:
            stack.callback(peer.close)
        rejected_tts = Peer(port, tts_path())
        stack.callback(rejected_tts.close)
        assert rejected_tts.close_code() == 1013
        value = health(port)
        assert (value["asrActive"], value["ttsActive"]) == (ASR_LIMIT, TTS_LIMIT), value
        active[0].text({"type": "end"})
        assert active[0].event()["final"] == 1
        wait_until(lambda: health(port)["asrActive"] == ASR_LIMIT - 1, "ASR permit not released", 4)
        active[0] = open_asr(port, stack, "replacement")
        fixture.tts_barrier = threading.Barrier(TTS_LIMIT)
        for peer in tasks:
            peer.start_tts()
        list(pool.map(read_tts, tasks))
        fixture.tts_barrier = None
        for peer in active:
            peer.text({"type": "end"})
    wait_until(lambda: no_active(port), "mixed saturation resources not drained", 8)
    print(f"{ASR_LIMIT} ASR held while {TTS_LIMIT} simultaneous TTS completed, independent rejection and recovery",
          flush=True)


def test_stalled_result(port, fixture):
    with ExitStack() as stack:
        fixture.stall_result = True
        peer = open_asr(port, stack, "stalled")
        send_asr_turn(peer)
        assert peer.event()["result"]["slice_type"] == 0
        assert peer.event()["code"] == 4000
        assert peer.close_code() == 1000
        assert health(port)["events"]["asr_result_timeout"] == 1
        wait_until(lambda: no_active(port), "stalled ASR resources not reclaimed", 6)
        fixture.stall_result = False
        peer = open_asr(port, stack, "recovery")
        send_asr_turn(peer)
        assert peer.event()["result"]["slice_type"] == 0
        assert peer.event()["result"]["slice_type"] == 1
        assert peer.event()["result"]["slice_type"] == 2
        peer.text({"type": "end"})
        assert peer.event()["final"] == 1
        assert peer.close_code() == 1000
    wait_until(lambda: no_active(port), "ASR replacement resources not drained", 6)
    print("stalled ASR result timed out, subsequent recognition completed", flush=True)


def test_tts_reuse(port, fixture):
    before = COUNTS["model_tts_connections"]
    with ExitStack() as stack:
        def synthesize(frequency):
            peer = Peer(port, tts_path())
            stack.callback(peer.close)
            peer.start_tts(f"频率{frequency}。")
            assert read_tts(peer) == expected_pcm(frequency)
            wait_until(lambda: no_active(port), "reusable task did not drain", 5)
            assert health(port)["ttsUpstreamIdle"] == 1

        synthesize(800)
        fixture.next_tts_error = "old"
        synthesize(1100)
        assert COUNTS["model_tts_connections"] == before + 1
        assert health(port)["events"]["tts_reused"] == 1

        cancels = COUNTS["model_cancels"]
        fixture.cancel_next_tts = True
        peer = Peer(port, tts_path())
        stack.callback(peer.close)
        peer.start_tts()
        assert peer.recv()[0] == 2
        peer.close()
        wait_until(lambda: no_active(port) and COUNTS["model_cancels"] == cancels + 1,
                   "cancellation did not retire the reused connection", 5)
        assert health(port)["ttsUpstreamIdle"] == 0
        synthesize(1600)
        assert COUNTS["model_tts_connections"] == before + 2
        print("2 completed tasks reused 1 connection, old correlated error/output discarded, cancelled lease retired",
              flush=True)

        idle_at = time.monotonic()
        wait_until(lambda: no_active(port) and health(port)["ttsUpstreamIdle"] == 0,
                   "the idle connection did not expire", 34)
        assert time.monotonic() - idle_at >= 28
        print("idle upstream connection expired and drained", flush=True)

        for category in ("current", "uncorrelated"):
            synthesize(1600)
            rejected = health(port)["events"].get("tts_model_rejected", 0)
            fixture.next_tts_error = category
            peer = Peer(port, tts_path())
            stack.callback(peer.close)
            peer.start_tts()
            assert peer.event()["header"]["name"] == "TaskFailed"
            assert peer.close_code() == 1000
            wait_until(lambda: no_active(port) and health(port)["ttsUpstreamIdle"] == 0,
                       f"{category} model error did not retire the lease", 5)
            assert health(port)["events"]["tts_model_rejected"] == rejected + 1
        print("current and uncorrelated upstream errors still fail the reused task", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compat-jar", type=Path, default=ROOT / "target/speech-compat-gateway-0.1.0-SNAPSHOT.jar")
    parser.add_argument("--output-dir", type=Path, default=ROOT / ".local/test-concurrency")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        fixture = stack.enter_context(FixtureServer(("127.0.0.1", 0), Fixture))
        fixture.lock = threading.Lock()
        threading.Thread(target=fixture.serve_forever, daemon=True).start()
        stack.callback(fixture.shutdown)
        with ExitStack() as gateway:
            port = launch(gateway, args, fixture, idle_limit=0, log_name="gateway.log")
            test_admission(port, fixture)
            exercise_slow_readers(port, fixture)
            test_stalled_result(port, fixture)
        with ExitStack() as gateway:
            port = launch(gateway, args, fixture, idle_limit=1, log_name="tts-reuse.log")
            test_tts_reuse(port, fixture)


if __name__ == "__main__":
    main()

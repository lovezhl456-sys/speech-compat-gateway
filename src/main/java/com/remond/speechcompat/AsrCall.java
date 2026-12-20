package com.remond.speechcompat;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.util.concurrent.Semaphore;
import org.springframework.web.socket.WebSocketSession;

/** 转写事件排序、尾帧提交与结束握手。 */
final class AsrCall extends SpeechCall {
    private final long asrResultTimeoutNanos;
    private final String voiceId;
    private final AsrTurns turns;
    private long oldestPending;
    private boolean inputEnded;

    AsrCall(Resources resources, WebSocketSession socket, Semaphore slots, long asrResultTimeoutNanos) {
        super(resources, socket, "asr", slots);
        this.asrResultTimeoutNanos = asrResultTimeoutNanos;
        voiceId = (String) socket.getAttributes().get("voiceId");
        turns = new AsrTurns(json, voiceId, this::send,
                nanos -> stage("commit_to_final", nanos));
    }

    @Override
    void start() {
        deadline(4400);
        var config = message("session.update");
        var session = config.putObject("session").put("type", "transcription");
        var audio = session.putObject("audio").putObject("input");
        audio.putObject("format").put("type", "audio/pcm").put("rate", 24000);
        audio.putObject("transcription").put("model", "gpt-live-transcribe").put("language", "zh");
        audio.putNull("turn_detection");
        open(true, config);
    }

    @Override
    void event(JsonNode event) throws IOException {
        switch (event.path("type").asText()) {
            case "session.updated", "transcription_session.updated" -> {
                if (!turns.ready()) {
                    clearDeadline();
                    send(json.createObjectNode().put("code", 0).put("voice_id", voiceId));
                    turns.start(model::send);
                    count("asr_ready");
                    stage("ready", System.nanoTime() - startNanos);
                    if (inputEnded) {
                        finishOrAwaitResults();
                    }
                }
            }
            default -> {
                turns.event(event);
                finishOrAwaitResults();
            }
        }
    }

    @Override
    void audio(ByteBuffer data) throws IOException {
        if (inputEnded) {
            throw new IllegalArgumentException("Audio received after end");
        }
        turns.audio(data);
        finishOrAwaitResults();
    }

    private void finishOrAwaitResults() throws IOException {
        if (!turns.ready()) {
            return;
        }
        long pending = turns.oldestPendingNanos();
        if (inputEnded && pending == 0) {
            send(json.createObjectNode().put("code", 0).put("voice_id", voiceId).put("final", 1));
            end(true);
            return;
        }
        if (pending != oldestPending) {
            oldestPending = pending;
            if (pending == 0) {
                clearDeadline();
            } else {
                deadline(asrResultTimeoutNanos - (System.nanoTime() - pending), "result_timeout");
            }
        }
    }

    @Override
    void text(JsonNode data) throws IOException {
        if (!"end".equals(data.path("type").asText())) {
            throw new IllegalArgumentException("Expected end");
        }
        if (inputEnded) {
            return;
        }
        inputEnded = true;
        if (turns.ready()) {
            turns.finishInput();
            finishOrAwaitResults();
        }
    }

    @Override
    void error() throws IOException {
        send(json.createObjectNode().put("code", 4000).put("voice_id", voiceId).put("message", "ASR unavailable"));
    }
}

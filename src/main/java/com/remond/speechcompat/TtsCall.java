package com.remond.speechcompat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import org.springframework.web.socket.WebSocketSession;

/** 合成请求关联、音频送达、取消和连接复用。 */
final class TtsCall extends SpeechCall {
    private final Auth auth;
    private final TtsTimeouts ttsTimeouts;
    private final Pcm.Down pcm = new Pcm.Down();
    private final String requestId;
    private String task;
    private String text;
    private String responseId;
    private boolean reused;
    private boolean correlated;
    private boolean requested;
    private boolean audible;
    private boolean writingAudio;
    private long synthesisNanos;
    private long requestNanos;

    TtsCall(Resources resources, WebSocketSession socket, Semaphore slots, Auth auth, TtsTimeouts ttsTimeouts) {
        super(resources, socket, "tts", slots);
        this.auth = auth;
        this.ttsTimeouts = ttsTimeouts;
        requestId = "tts_" + socket.getId();
    }

    @Override
    void start() {
        deadline(3000);
    }

    @Override
    void text(JsonNode data) {
        var header = data.path("header");
        var payload = data.path("payload");
        String id = header.path("task_id").asText();
        String input = payload.path("text").asText();
        String voice = payload.path("voice").asText();
        if (task != null || !"StartSynthesis".equals(header.path("name").asText())
                || !"SpeechSynthesizer".equals(header.path("namespace").asText())
                || !id.matches("[a-fA-F0-9]{32}")) {
            throw new IllegalArgumentException("Invalid StartSynthesis");
        }
        task = id;
        if (!auth.appKey(header.path("appkey").asText()) || !"pcm".equals(payload.path("format").asText())
                || payload.path("sample_rate").asInt() != 8000 || input.isBlank() || input.length() > 4096
                || !("aixia".equals(voice) || "xiaoyun".equals(voice))) {
            throw new IllegalArgumentException("Unsupported synthesis settings");
        }
        text = input;
        synthesisNanos = System.nanoTime();
        synthesisDeadline(ttsTimeouts.readyMs(), "ready_timeout");
        var config = message("session.update");
        var session = config.putObject("session").put("type", "realtime");
        session.putArray("output_modalities").add("audio");
        var audio = session.putObject("audio");
        audio.putObject("input").putNull("turn_detection");
        var out = audio.putObject("output").put("voice", "marin");
        out.putObject("format").put("type", "audio/pcm").put("rate", 24000);
        reused = open(false, config);
        if (reused) {
            count("tts_reused");
            requestSynthesis();
        }
    }

    private void requestSynthesis() {
        if (requested) {
            return;
        }
        stage("upstream_ready", System.nanoTime() - startNanos);
        var command = message("response.create").put("event_id", requestId);
        var response = command.putObject("response").put("conversation", "none")
                .put("instructions", "Read the following text exactly as written, in its language. "
                        + "Speak only the given text, including all numbers.\n\n" + text);
        response.putObject("metadata").put("compat_request", requestId);
        response.putArray("input");
        response.putArray("output_modalities").add("audio");
        requested = true;
        requestNanos = System.nanoTime();
        synthesisDeadline(ttsTimeouts.firstAudioMs(), "first_audio_timeout");
        model.send(command);
    }

    private long remainingSynthesisNanos() {
        return TimeUnit.MILLISECONDS.toNanos(ttsTimeouts.totalMs()) - (System.nanoTime() - synthesisNanos);
    }

    private void synthesisDeadline(long stageMs, String reason) {
        long remaining = remainingSynthesisNanos();
        long stage = TimeUnit.MILLISECONDS.toNanos(stageMs);
        if (stage < remaining) {
            deadline(stage, reason);
        } else {
            deadline(remaining, "total_timeout");
        }
    }

    @Override
    synchronized CompletableFuture<Void> modelEventFlushed() {
        var flushed = super.modelEventFlushed();
        return writingAudio ? flushed.thenRun(this::awaitNextAudio) : flushed;
    }

    private synchronized void awaitNextAudio() {
        writingAudio = false;
        synthesisDeadline(ttsTimeouts.audioIdleMs(), "audio_idle_timeout");
    }

    private void responseCreated(JsonNode response) {
        String request = response.path("metadata").path("compat_request").asText();
        if (requestId.equals(request)) {
            responseId = response.path("id").asText(null);
            correlated = responseId != null;
        } else if (!reused && request.isEmpty() && responseId == null) {
            responseId = response.path("id").asText(null);
        }
    }

    private boolean isCurrentResponse(String id) {
        if (!id.isEmpty()) {
            return id.equals(responseId);
        }
        // A legacy upstream may omit identifiers. It can serve one task on a cold connection.
        correlated = false;
        return !reused;
    }

    @Override
    boolean acceptsModelError(JsonNode error) {
        String eventId = error.path("event_id").asText();
        return !reused || eventId.isEmpty() || requestId.equals(eventId);
    }

    @Override
    void event(JsonNode event) throws IOException {
        switch (event.path("type").asText()) {
            case "session.updated" -> requestSynthesis();
            case "response.created" -> responseCreated(event.path("response"));
            case "response.output_audio.delta" -> {
                if (!isCurrentResponse(event.path("response_id").asText())) {
                    return;
                }
                byte[] converted = pcm.append(java.util.Base64.getDecoder().decode(event.path("delta").asText()));
                if (converted.length == 0) {
                    return;
                }
                boolean first = !audible;
                if (first) {
                    count("tts_first_audio");
                    stage("first_pcm", System.nanoTime() - startNanos);
                    stage("response_to_first_pcm", System.nanoTime() - requestNanos);
                    audible = true;
                }
                send(converted);
                // No next upstream event is requested until this write completes.
                writingAudio = true;
                deadline(remainingSynthesisNanos(), "total_timeout");
                if (first) {
                    output.flushed().thenRun(() -> stage("first_pcm_sent", System.nanoTime() - startNanos));
                }
            }
            case "response.done" -> {
                JsonNode response = event.path("response");
                if (!isCurrentResponse(response.path("id").asText())) {
                    return;
                }
                if (!"completed".equals(response.path("status").asText()) || !audible) {
                    fail("incomplete");
                    return;
                }
                send(pcm.finish());
                endAfterTtsCompletion(send(nls("SynthesisCompleted", 20000000)));
            }
            default -> { }
        }
    }

    @Override
    boolean canRecycleModel() {
        return correlated;
    }

    @Override
    String cancel() {
        if (!requested) {
            return null;
        }
        var cancel = message("response.cancel");
        if (responseId != null) {
            cancel.put("response_id", responseId);
        }
        count("tts_cancelled");
        return cancel.toString();
    }

    @Override
    void error() throws IOException {
        if (task != null) {
            send(nls("TaskFailed", 40000000));
        }
    }

    private ObjectNode nls(String name, int status) {
        var result = json.createObjectNode();
        result.putObject("header").put("namespace", "SpeechSynthesizer").put("name", name)
                .put("task_id", task).put("status", status);
        return result;
    }
}

package com.remond.speechcompat;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;
import org.slf4j.Logger;
import org.springframework.web.socket.WebSocketSession;

/** ASR 和 TTS 共用的会话生命周期。单次会话持有自己的锁、截止时间和输出队列。 */
abstract class SpeechCall {
    @FunctionalInterface
    interface Input {
        void run() throws IOException;
    }

    /** 网关负责资源池和注册表。具体协议仅接收共享资源及相应的容量配额。 */
    record Resources(ObjectMapper json, OpenAi upstream, ExecutorService writers, ExecutorService closers,
            ExecutorService stageLogs, ScheduledThreadPoolExecutor timers, Logger logger,
            Consumer<String> count, Consumer<String> release) {}

    private final Resources resources;
    final ObjectMapper json;
    final WebSocketSession socket;
    private final String label;
    final long startNanos = System.nanoTime();
    final ClientOutput output;
    private final Semaphore slots;
    final CompletableFuture<Void> closed = new CompletableFuture<>();
    OpenAi.Stream model;
    private ScheduledFuture<?> timeout;
    private long deadlineVersion;
    private boolean done;

    SpeechCall(Resources resources, WebSocketSession socket, String label, Semaphore slots) {
        this.resources = resources;
        this.json = resources.json();
        this.socket = socket;
        this.label = label;
        this.slots = slots;
        this.output = new ClientOutput(socket, resources.writers(), resources.closers(), this::clientWriteFailed);
    }

    final ObjectNode message(String type) {
        return json.createObjectNode().put("type", type);
    }

    final void count(String name) {
        resources.count().accept(name);
    }

    abstract void start();
    abstract void event(JsonNode event) throws IOException;
    abstract void error() throws IOException;

    void text(JsonNode data) throws IOException {
        throw new IllegalArgumentException("Unexpected message");
    }

    void audio(ByteBuffer data) throws IOException {
        throw new IllegalArgumentException("Unexpected audio");
    }

    void receive(Input input) {
        synchronized (this) {
            if (!done) {
                try {
                    input.run();
                } catch (ClientOutput.Backpressure blocked) {
                    clientWriteFailed();
                } catch (OpenAi.Backpressure blocked) {
                    fail("model_backpressure");
                } catch (Exception exception) {
                    fail("invalid_or_unavailable");
                }
            }
        }
        output.flush();
    }

    boolean open(boolean asr, ObjectNode config) {
        long openingNanos = System.nanoTime();
        model = resources.upstream().stream(asr, event -> {
            receive(() -> {
                if ("error".equals(event.path("type").asText())) {
                    JsonNode error = event.path("error");
                    if (acceptsModelError(error)) {
                        if ("rate_limit_exceeded".equals(error.path("code").asText())) {
                            count(label + "_model_rate_limited");
                        }
                        fail("model_rejected");
                    }
                } else {
                    event(event);
                }
            });
            return modelEventFlushed();
        }, () -> stage("upstream_connected", System.nanoTime() - openingNanos), this::fail);
        return model.open(config);
    }

    CompletableFuture<Void> modelEventFlushed() {
        return output.flushed();
    }

    boolean acceptsModelError(JsonNode error) {
        return true;
    }

    void deadline(long milliseconds) {
        deadline(TimeUnit.MILLISECONDS.toNanos(milliseconds), "timeout");
    }

    void deadline(long nanos, String reason) {
        if (done) {
            return;
        }
        clearDeadline();
        long version = deadlineVersion;
        timeout = resources.timers().schedule(() -> expire(version, reason), nanos, TimeUnit.NANOSECONDS);
    }

    void clearDeadline() {
        deadlineVersion++;
        if (timeout != null) {
            timeout.cancel(false);
            timeout = null;
        }
    }

    private synchronized void expire(long version, String reason) {
        if (version == deadlineVersion) {
            fail(reason);
        }
    }

    void stage(String stage, long nanos) {
        String sessionId = socket.getId();
        resources.stageLogs().execute(() -> resources.logger().info("path={} session={} stage={} elapsed_ms={}", label, sessionId, stage,
                TimeUnit.NANOSECONDS.toMillis(nanos)));
    }

    CompletableFuture<Void> send(ObjectNode message) throws IOException {
        return output.send(message.toString());
    }

    void send(byte[] pcm) throws IOException {
        output.send(pcm);
    }

    synchronized void fail(String reason) {
        if (!done) {
            count(label + "_" + reason);
            try {
                error();
                end(false);
            } catch (IOException blocked) {
                clientWriteFailed();
            }
        }
    }

    synchronized void clientWriteFailed() {
        count(label + "_client_backpressure");
        if (done) {
            output.abort();
        } else {
            end(false, false);
        }
    }

    synchronized void disconnect() {
        if (done) {
            // A peer can disappear after the terminal frame was queued but before its send callback.
            output.abort();
        } else {
            count(label + "_disconnected");
            end(false, false);
        }
    }

    String cancel() {
        return null;
    }

    boolean canRecycleModel() {
        return false;
    }

    void end(boolean success) {
        end(success, true);
    }

    void endAfterTtsCompletion(CompletableFuture<Void> terminalWrite) {
        end(true, true, terminalWrite.handle((ignored, error) -> {
            if (error == null) {
                count("tts_completed");
            }
            return error == null;
        }));
    }

    private void end(boolean success, boolean drain) {
        end(success, drain, CompletableFuture.completedFuture(success));
    }

    private void end(boolean success, boolean drain, CompletableFuture<Boolean> delivered) {
        done = true;
        clearDeadline();
        CompletableFuture<Void> stopped = stopModel(success, delivered);
        if (drain) {
            output.finish();
        } else {
            output.abort();
        }
        CompletableFuture.allOf(stopped, output.closed(), delivered).whenComplete((ignored, error) -> {
            String sessionId = socket.getId();
            resources.release().accept(sessionId);
            slots.release();
            long elapsedMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startNanos);
            resources.stageLogs().execute(() -> resources.logger().info("path={} session={} success={} elapsed_ms={}",
                    label, sessionId, delivered.getNow(false), elapsedMs));
            closed.complete(null);
        });
    }

    private CompletableFuture<Void> stopModel(boolean success, CompletableFuture<Boolean> delivered) {
        if (model == null) {
            return CompletableFuture.completedFuture(null);
        }
        if (success && canRecycleModel()) {
            return resources.upstream().finishTts(model, delivered, output.closed());
        }
        return model.stop(success ? null : cancel());
    }
}

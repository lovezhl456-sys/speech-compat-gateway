package com.remond.speechcompat;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.time.Instant;
import java.util.Map;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.Semaphore;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.LongAdder;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.server.ServerHttpRequest;
import org.springframework.http.server.ServerHttpResponse;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.socket.BinaryMessage;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.TextMessage;
import org.springframework.web.socket.WebSocketHandler;
import org.springframework.web.socket.WebSocketSession;
import org.springframework.web.socket.config.annotation.EnableWebSocket;
import org.springframework.web.socket.config.annotation.WebSocketConfigurer;
import org.springframework.web.socket.config.annotation.WebSocketHandlerRegistry;
import org.springframework.web.socket.handler.AbstractWebSocketHandler;
import org.springframework.web.socket.server.HandshakeInterceptor;

@SpringBootApplication
@EnableWebSocket
@EnableConfigurationProperties(TtsTimeouts.class)
public class Gateway implements WebSocketConfigurer {
    private static final Logger LOG = LoggerFactory.getLogger(Gateway.class);
    private final ObjectMapper json = new ObjectMapper();
    private final Auth auth = new Auth();
    private final Object admission = new Object();
    private final Map<String, SpeechCall> calls = new ConcurrentHashMap<>();
    private final Map<String, LongAdder> counts = new ConcurrentHashMap<>();
    private final ExecutorService writers = workers(4, "compat-client-write");
    private final ExecutorService closers = workers(8, "compat-client-close");
    private final ExecutorService commands = workers(4, "compat-model-write");
    private final ExecutorService stageLogs = new ThreadPoolExecutor(1, 1, 0, TimeUnit.SECONDS,
            new ArrayBlockingQueue<>(1024), work -> worker(work, "compat-stage-log"),
            (work, executor) -> count("stage_log_dropped"));
    private final ScheduledThreadPoolExecutor timers = new ScheduledThreadPoolExecutor(2);
    private final OpenAi upstream;
    private final SpeechCall.Resources resources;
    private final Semaphore asrSlots;
    private final Semaphore ttsSlots;
    private final int asrLimit;
    private final int ttsLimit;
    private final long asrResultTimeoutNanos;
    private final TtsTimeouts ttsTimeouts;
    private boolean stopping;

    public Gateway(@Value("${compat.asr-limit}") int asrLimit,
            @Value("${compat.tts-limit}") int ttsLimit,
            @Value("${compat.tts-idle-limit}") int ttsIdleLimit,
            @Value("${compat.asr-result-timeout-ms}") long asrResultTimeoutMs,
            TtsTimeouts ttsTimeouts) {
        if (asrLimit < 1 || ttsLimit < 1 || ttsIdleLimit < 0 || asrResultTimeoutMs < 1) {
            throw new IllegalArgumentException("Invalid compatibility capacity or timeout");
        }
        this.asrLimit = asrLimit;
        this.ttsLimit = ttsLimit;
        this.asrSlots = new Semaphore(asrLimit);
        this.ttsSlots = new Semaphore(ttsLimit);
        this.asrResultTimeoutNanos = TimeUnit.MILLISECONDS.toNanos(asrResultTimeoutMs);
        this.ttsTimeouts = ttsTimeouts;
        this.upstream = new OpenAi(json, commands, timers, Math.min(ttsIdleLimit, ttsLimit), ttsTimeouts.readyMs());
        timers.setRemoveOnCancelPolicy(true);
        resources = new SpeechCall.Resources(json, upstream, writers, closers, stageLogs, timers, LOG,
                this::count, calls::remove);
    }

    private static ExecutorService workers(int size, String name) {
        return Executors.newFixedThreadPool(size, work -> worker(work, name));
    }

    private static Thread worker(Runnable work, String name) {
        var thread = new Thread(work, name);
        thread.setDaemon(true);
        return thread;
    }

    public static void main(String[] args) {
        SpringApplication.run(Gateway.class, args);
    }

    @jakarta.annotation.PreDestroy
    void shutdown() {
        SpeechCall[] active;
        synchronized (admission) {
            stopping = true;
            active = calls.values().toArray(SpeechCall[]::new);
        }
        CompletableFuture<Void> idleClosed = upstream.closeIdle();
        for (SpeechCall call : active) {
            call.disconnect();
        }
        try {
            CompletableFuture.allOf(idleClosed, CompletableFuture.allOf(java.util.Arrays.stream(active)
                    .map(call -> call.closed).toArray(CompletableFuture[]::new))).get(5, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (java.util.concurrent.ExecutionException | java.util.concurrent.TimeoutException error) {
            LOG.warn("Gateway shutdown wait elapsed", error);
        }
        timers.shutdownNow();
        writers.shutdown();
        closers.shutdown();
        commands.shutdown();
        stageLogs.shutdown();
    }

    @RestController
    final class Access {
        @GetMapping("/healthz")
        Map<String, Object> health() {
            var events = new java.util.TreeMap<String, Long>();
            counts.forEach((name, count) -> events.put(name, count.sum()));
            return Map.of("status", "UP", "asrActive", asrLimit - asrSlots.availablePermits(),
                    "ttsActive", ttsLimit - ttsSlots.availablePermits(),
                    "asrLimit", asrLimit, "ttsLimit", ttsLimit, "ttsUpstreamIdle", upstream.idleTtsCount(),
                    "events", events);
        }

        @GetMapping(value = "/", params = "Action=CreateToken")
        ResponseEntity<?> token(jakarta.servlet.http.HttpServletRequest request) {
            try {
                if (auth.aliyun(Auth.query(request.getQueryString()))) {
                    long expires = Instant.now().plusSeconds(3600).getEpochSecond();
                    count("token_issued");
                    return ResponseEntity.ok().header("Cache-Control", "no-store")
                            .body(Map.of("Token", Map.of("Id", auth.token(expires), "ExpireTime", expires)));
                }
            } catch (RuntimeException ignored) {
                // A malformed or expired signing request is handled as invalid credentials.
            }
            count("auth_rejected");
            return ResponseEntity.status(403).body(Map.of("Code", "InvalidSignature", "Message", "Invalid credentials"));
        }
    }

    @Override
    public void registerWebSocketHandlers(WebSocketHandlerRegistry registry) {
        registry.addHandler(new Handler(true), "/asr/v2/*").addInterceptors(new Authenticate(true));
        registry.addHandler(new Handler(false), "/ws/v1").addInterceptors(new Authenticate(false));
    }

    private final class Authenticate implements HandshakeInterceptor {
        private final boolean asr;

        Authenticate(boolean asr) {
            this.asr = asr;
        }

        @Override
        public boolean beforeHandshake(ServerHttpRequest request, ServerHttpResponse response, WebSocketHandler handler,
                Map<String, Object> attributes) {
            try {
                var fields = Auth.query(request.getURI().getRawQuery());
                if (asr && auth.tencent(request.getURI().getPath(), fields,
                        request.getHeaders().getFirst("Authorization"))) {
                    attributes.put("voiceId", fields.get("voice_id"));
                    return true;
                }
                String token = request.getHeaders().getFirst("X-NLS-Token");
                if (!asr && auth.validToken(token == null ? fields.get("token") : token)) {
                    return true;
                }
            } catch (RuntimeException ignored) {
                // Invalid requests share a single response without exposing authentication data.
            }
            count("auth_rejected");
            response.setStatusCode(HttpStatus.FORBIDDEN);
            return false;
        }

        @Override
        public void afterHandshake(ServerHttpRequest request, ServerHttpResponse response, WebSocketHandler handler,
                Exception exception) {}
    }

    private final class Handler extends AbstractWebSocketHandler {
        private final boolean asr;

        Handler(boolean asr) {
            this.asr = asr;
        }

        @Override
        public void afterConnectionEstablished(WebSocketSession socket) throws IOException {
            SpeechCall call = admit(socket);
            if (call == null) {
                count("busy");
                count(asr ? "asr_busy" : "tts_busy");
                socket.close(new CloseStatus(1013, "Busy"));
            } else if (socket.isOpen()) {
                call.receive(call::start);
            } else {
                call.disconnect();
            }
        }

        private SpeechCall admit(WebSocketSession socket) {
            Semaphore slots = asr ? asrSlots : ttsSlots;
            synchronized (admission) {
                if (stopping || !slots.tryAcquire()) {
                    return null;
                }
                try {
                    socket.setBinaryMessageSizeLimit(16_384);
                    socket.setTextMessageSizeLimit(16_384);
                    SpeechCall call = asr
                            ? new AsrCall(resources, socket, slots, asrResultTimeoutNanos)
                            : new TtsCall(resources, socket, slots, auth, ttsTimeouts);
                    calls.put(socket.getId(), call);
                    return call;
                } catch (RuntimeException unavailable) {
                    slots.release();
                    throw unavailable;
                }
            }
        }

        @Override
        protected void handleTextMessage(WebSocketSession socket, TextMessage message) {
            SpeechCall call = calls.get(socket.getId());
            if (call != null) {
                call.receive(() -> call.text(json.readTree(message.getPayload())));
            }
        }

        @Override
        protected void handleBinaryMessage(WebSocketSession socket, BinaryMessage message) {
            SpeechCall call = calls.get(socket.getId());
            if (call != null) {
                call.receive(() -> call.audio(message.getPayload()));
            }
        }

        @Override
        public void handleTransportError(WebSocketSession socket, Throwable error) {
            afterConnectionClosed(socket, CloseStatus.SERVER_ERROR);
        }

        @Override
        public void afterConnectionClosed(WebSocketSession socket, CloseStatus status) {
            SpeechCall call = calls.get(socket.getId());
            if (call != null) {
                call.disconnect();
            }
        }
    }

    private void count(String name) {
        counts.computeIfAbsent(name, key -> new LongAdder()).increment();
    }
}

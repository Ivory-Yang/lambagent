// An independent worker keeps TLS and inference waits out of the Wi-Fi event loop.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "esp_http_client.h"
#include "esp_timer.h"
#include "lwip/inet.h"
#include "nvs.h"
#include "link.h"
#include "training.h"
#include "audio.h"
#include "esp_heap_caps.h"
#include <strings.h>

extern const char ca[] asm("_binary_ca_pem_start");
typedef struct {
    char ip[16], token[65];
} endpoint_t;
typedef struct {
    endpoint_t target;
    unsigned generation;
    bool heartbeat, voice, wake;
    char text[1025];
} job_t;
static nvs_handle_t db;
static endpoint_t target;
static QueueHandle_t jobs;
static atomic_bool up, pending, probing;
static atomic_uint generation;
static char response[4096];
static size_t received;
static bool overflow;
static atomic_bool talking, wake_hit, refresh;
static atomic_uint listen_until;
static SemaphoreHandle_t mic;
static bool allow_wake;

static bool standby(void) {
    unsigned deadline = atomic_load(&listen_until);
    unsigned now = (unsigned)(esp_timer_get_time()/1000);
    return !training_busy() && deadline && (int32_t)(deadline-now) > 0 && atomic_load(&up) &&
           !atomic_load(&talking) && !atomic_load(&wake_hit);
}

// Only the main task queues jobs. This task never touches credentials or Wi-Fi.
// The mutex also covers the shared I2S DMA scratch buffers during handover.
static void listen_task(void *unused) {
    for (;;) {
        if (training_busy() && xSemaphoreTake(mic, 0) == pdTRUE) {
            atomic_store(&wake_hit, false);
            atomic_store(&listen_until, 0);
            atomic_store(&refresh, true);
            training_run();
            xSemaphoreGive(mic);
        } else if (standby() && xSemaphoreTake(mic, 0) == pdTRUE) {
            if (standby() && audio_wait_wake(standby) && standby()) {
                atomic_store(&wake_hit, true);
            }
            xSemaphoreGive(mic);
        }
        vTaskDelay(pdMS_TO_TICKS(120));
    }
}

static bool valid_endpoint(const endpoint_t *ep) {
    struct in_addr addr;
    if (!memchr(ep->ip, 0, sizeof(ep->ip)) || ep->token[64] ||
        strspn(ep->token, "0123456789abcdef") != 64 || inet_pton(AF_INET, ep->ip, &addr) != 1) {
        return false;
    }
    uint32_t ip = ntohl(addr.s_addr);
    return (ip >> 24) == 10 || (ip >> 20) == 0xac1 || (ip >> 16) == 0xc0a8;
}

static esp_err_t collect(esp_http_client_event_t *e) {
    if (e->event_id == HTTP_EVENT_ON_HEADER && !strcasecmp(e->header_key, "X-Lamb-Wake")) {
        allow_wake = !strcmp(e->header_value, "xiao-yang-v1");
    }
    if (e->event_id == HTTP_EVENT_ON_DATA && e->data_len > 0) {
        if (received + e->data_len >= sizeof(response)) {
            overflow = true;
            return ESP_FAIL;
        }
        memcpy(response + received, e->data, e->data_len);
        received += e->data_len;
    }
    return ESP_OK;
}

static void request(job_t *job) {
    bool chat = job->text[0] != 0;
    char url[96], auth[80];
    snprintf(url, sizeof(url), "https://%s:18443/v1/%s", job->target.ip, chat ? "chat" : "health");
    snprintf(auth, sizeof(auth), "Bearer %s", job->target.token);
    esp_http_client_config_t cfg = {
        .url = url,
        .cert_pem = ca,
        .common_name = "lamb.local",
        .disable_auto_redirect = true,
        .event_handler = collect,
        .timeout_ms = chat ? 65000 : 5500,
        .method = chat ? HTTP_METHOD_POST : HTTP_METHOD_GET,
    };
    received = 0;
    overflow = false;
    allow_wake = false;
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    esp_err_t err = client ? esp_http_client_set_header(client, "Authorization", auth) : ESP_FAIL;
    if (err == ESP_OK && job->heartbeat) {
        err = esp_http_client_set_header(client, "X-Lamb-Standby", "v6.3");
    }
    if (err == ESP_OK && chat) {
        err = esp_http_client_set_header(client, "Content-Type", "text/plain; charset=utf-8");
        if (err == ESP_OK) {
            err = esp_http_client_set_post_field(client, job->text, strlen(job->text));
        }
    }
    if (err == ESP_OK) {
        err = esp_http_client_perform(client);
    }
    int code = client ? esp_http_client_get_status_code(client) : 0;
    response[received] = 0;
    bool complete = err == ESP_OK && code == 200 && !overflow && received &&
                    esp_http_client_is_complete_data_received(client) &&
                    !memchr(response, 0, received) && !strpbrk(response, "\r\n");
    if (job->generation != atomic_load(&generation)) {
        if (!job->heartbeat) {
            puts("LAMB NO_LINK");
        }
    } else if (job->heartbeat) {
        // Background probes must never satisfy a console PING or CHAT.
        if (complete && !strcmp(response, "{\"ok\":true}")) {
            // Renew only on an authenticated, complete health response.
            atomic_store(&listen_until, allow_wake ? (unsigned)(esp_timer_get_time()/1000)+11000 : 0);
            puts("LAMB HEARTBEAT OK");
        } else {
            atomic_store(&listen_until, 0);
            printf("LAMB HEARTBEAT FAIL http=%d err=%d\n", code, err);
        }
    } else if (!complete) {
        printf("LAMB FAIL %s http=%d err=%d\n", chat ? "chat" : "health", code, err);
    } else if (chat) {
        printf("LAMB REPLY %s\n", response);
    } else if (!strcmp(response, "{\"ok\":true}")) {
        puts("LAMB SERVER OK");
    } else {
        puts("LAMB FAIL health payload");
    }
    if (client) {
        esp_http_client_cleanup(client);
    }
    explicit_bzero(response, sizeof(response));
    explicit_bzero(auth, sizeof(auth));
}

static unsigned voice_generation; // only accessed by the HTTP worker
static bool active(void) {
    return atomic_load(&talking) && atomic_load(&up) &&
           voice_generation == atomic_load(&generation);
}

typedef struct {
    int16_t *out;
    size_t bytes;
    bool pcm, failed;
} voice_reply_t;

static esp_err_t collect_audio(esp_http_client_event_t *e) {
    voice_reply_t *r = e->user_data;
    if (e->event_id == HTTP_EVENT_ON_HEADER && !strcasecmp(e->header_key, "Content-Type")) {
        r->pcm = !strcasecmp(e->header_value, "application/x-lamb-pcm16");
    } else if (e->event_id == HTTP_EVENT_ON_DATA && e->data_len > 0) {
        if (!active() || r->bytes + e->data_len > OUTPUT_FRAMES * 2) {
            r->failed = true;
            return ESP_FAIL;
        }
        memcpy((char *)r->out + r->bytes, e->data, e->data_len);
        r->bytes += e->data_len;
    }
    return ESP_OK;
}

// GET checks the paired server has explicitly enabled audio before opening the mic.
// POST sends exactly one utterance. Never replay a failed POST.
static int exchange(job_t *job, int16_t *in, int frames, int16_t *out) {
    char url[96], auth[80];
    snprintf(url, sizeof(url), "https://%s:18443/v1/%s", job->target.ip,
             job->wake && !frames ? "wake" : "voice");
    snprintf(auth, sizeof(auth), "Bearer %s", job->target.token);
    voice_reply_t reply = {.out = out};
    esp_http_client_config_t cfg = {
        .url = url, .cert_pem = ca, .common_name = "lamb.local",
        .disable_auto_redirect = true, .event_handler = collect_audio, .user_data = &reply,
        .timeout_ms = frames ? 75000 : 5500,
        .method = frames ? HTTP_METHOD_POST : HTTP_METHOD_GET,
    };
    esp_http_client_handle_t c = esp_http_client_init(&cfg);
    esp_err_t err = c ? esp_http_client_set_header(c, "Authorization", auth) : ESP_FAIL;
    if (err == ESP_OK && job->wake)
        err = esp_http_client_set_header(c, "X-Lamb-Trigger", "xiao-yang-v1");
    if (err == ESP_OK && frames)
        err = esp_http_client_set_header(c, "Content-Type", "application/x-lamb-pcm16");
    if (err == ESP_OK && frames) err = esp_http_client_set_post_field(c, (char *)in, frames*2);
    if (err == ESP_OK && active()) err = esp_http_client_perform(c);
    int code = c ? esp_http_client_get_status_code(c) : 0;
    int result = -1;
    if (err == ESP_OK && active() && !reply.failed) {
        if (code == 204 && !reply.bytes) result = 0;
        if (frames && code == 200 && reply.pcm && reply.bytes && !(reply.bytes % 2) &&
            esp_http_client_get_content_length(c) == reply.bytes &&
            esp_http_client_is_complete_data_received(c)) result = reply.bytes/2;
    }
    if (result < 0) printf("LAMB FAIL voice http=%d err=%d\n", code, err);
    if (c) esp_http_client_cleanup(c);
    explicit_bzero(auth, sizeof(auth));
    return result;
}

static void converse(job_t *job) {
    voice_generation = job->generation;
    int16_t *in = heap_caps_malloc(INPUT_FRAMES*2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    int16_t *out = heap_caps_malloc(OUTPUT_FRAMES*2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!in || !out) puts("LAMB FAIL audio_memory");
    if (in && out && active() && exchange(job, NULL, 0, out) == 0) {
        for (int turn = 0; turn < 20 && active(); turn++) {
            int n = audio_capture(in, active);
            if (n <= 0 || !active()) {
                puts(n == 0 ? "LAMB QUIET" : "LAMB MIC_STOP");
                break;
            }
            printf("LAMB PROCESSING frames=%d\n", n);
            int count = exchange(job, in, n, out);
            explicit_bzero(in, INPUT_FRAMES*2);
            if (count <= 0 || !active()) break;
            printf("LAMB SPEAKING frames=%d\n", count);
            if (!audio_play(out, count, active)) {
                puts("LAMB PLAY_STOP");
                break;
            }
            explicit_bzero(out, OUTPUT_FRAMES*2);
            puts("LAMB PLAYED");
        }
    }
    if (in) { explicit_bzero(in, INPUT_FRAMES*2); free(in); }
    if (out) { explicit_bzero(out, OUTPUT_FRAMES*2); free(out); }
    audio_cue(false);
}

static void worker(void *arg) {
    job_t job;
    while (true) {
        xQueueReceive(jobs, &job, portMAX_DELAY);
        if (atomic_load(&up) && job.generation == atomic_load(&generation)) {
            if (job.voice) {
                if (xSemaphoreTake(mic, pdMS_TO_TICKS(1500)) == pdTRUE) {
                    converse(&job);
                    xSemaphoreGive(mic);
                } else {
                    puts("LAMB FAIL mic_busy");
                }
            } else request(&job);
        } else if (!job.heartbeat) {
            puts("LAMB NO_LINK");
        }
        if (job.voice) {
            atomic_store(&listen_until, 0);
            atomic_store(&wake_hit, false);
            atomic_store(&talking, false);
            atomic_store(&refresh, true);
            puts("LAMB VOICE_END");
        }
        atomic_store(job.heartbeat ? &probing : &pending, false);
        explicit_bzero(&job, sizeof(job));
    }
}

static void submit(const char *text, bool heartbeat, bool voice, bool wake) {
    if (!target.ip[0]) {
        puts("LAMB NO_SERVER");
        return;
    }
    if (!atomic_load(&up)) {
        puts("LAMB NO_LINK");
        return;
    }
    if (heartbeat) {
        if (atomic_load(&pending) || atomic_exchange(&probing, true)) {
            return;
        }
    } else if (atomic_exchange(&pending, true)) {
        puts("LAMB BUSY");
        return;
    }
    job_t job = {.target = target, .generation = atomic_load(&generation), .heartbeat = heartbeat, .voice = voice, .wake = wake};
    if (text) {
        strlcpy(job.text, text, sizeof(job.text));
    }
    if (voice) atomic_store(&talking, true);
    if (xQueueSend(jobs, &job, 0) != pdTRUE) {
        if (voice) atomic_store(&talking, false);
        atomic_store(heartbeat ? &probing : &pending, false);
        if (!heartbeat) {
            puts("LAMB BUSY");
        }
    }
    explicit_bzero(&job, sizeof(job));
}

void link_init(void) {
    ESP_ERROR_CHECK(nvs_open("link", NVS_READWRITE, &db));
    size_t size = sizeof(target);
    if (nvs_get_blob(db, "endpoint", &target, &size) != ESP_OK || size != sizeof(target) ||
        !valid_endpoint(&target)) {
        memset(&target, 0, sizeof(target));
    }
    training_init();
    mic = xSemaphoreCreateMutex();
    jobs = xQueueCreate(2, sizeof(job_t));
    if (!mic || !jobs || xTaskCreate(listen_task, "lamb_wake", 8192, NULL, 3, NULL) != pdPASS ||
        xTaskCreate(worker, "lamb_https", 10240, NULL, 4, NULL) != pdPASS) {
        abort();
    }
}

// Called periodically by the same task that handles the USB console.
void link_online(bool online) {
    static int64_t next;
    int64_t now = esp_timer_get_time();
    bool old = atomic_exchange(&up, online);
    if (old && !online) {
        atomic_store(&listen_until, 0);
        atomic_store(&wake_hit, false);
        atomic_fetch_add(&generation, 1);
    }
    if (!online || !target.ip[0] || training_busy()) return;
    if (atomic_load(&wake_hit) && !atomic_load(&pending)) {
        puts("LAMB WAKE_MATCH");
        submit(NULL, false, true, true);
        atomic_store(&wake_hit, false);
    }
    if ((!old || now >= next || atomic_load(&refresh)) && !atomic_load(&pending)) {
        atomic_store(&refresh, false);
        next = now + 4000000;
        submit(NULL, true, false, false);
    }
}

void link_send_text(const char *text) {
    if (!text || !text[0] || strlen(text) > 1024 || strpbrk(text, "\r\n")) {
        puts("LAMB INVALID");
        return;
    }
    submit(text, false, false, false);
}

bool link_command(const char *line) {
    if (training_command(line, atomic_load(&pending) || atomic_load(&talking))) return true;
    if (!strcmp(line, "STOP") || (!strcmp(line, "BUTTON") && atomic_load(&talking))) {
        atomic_store(&wake_hit, false);
        atomic_store(&talking, false);
        puts("LAMB STOPPED");
        return true;
    }
    if (!strcmp(line, "TALK") || !strcmp(line, "BUTTON")) {
        submit(NULL, false, true, false);
        return true;
    }
    if (!strcmp(line, "PING")) {
        submit(NULL, false, false, false);
        return true;
    }
    if (!strncmp(line, "CHAT ", 5)) {
        link_send_text(line + 5);
        return true;
    }
    if (strncmp(line, "PAIR ", 5)) {
        return false;
    }
    endpoint_t tmp = {0};
    const char *sep = strchr(line + 5, ' ');
    if (!sep || sep == line + 5 || (size_t)(sep - line - 5) >= sizeof(tmp.ip) ||
        strlen(sep + 1) != 64) {
        puts("LAMB INVALID");
        return true;
    }
    memcpy(tmp.ip, line + 5, sep - line - 5);
    memcpy(tmp.token, sep + 1, 64);
    if (valid_endpoint(&tmp) && nvs_set_blob(db, "endpoint", &tmp, sizeof(tmp)) == ESP_OK &&
        nvs_commit(db) == ESP_OK) {
        atomic_store(&listen_until, 0);
        atomic_store(&wake_hit, false);
        atomic_fetch_add(&generation, 1);
        target = tmp;
        puts("LAMB PAIRED");
        atomic_store(&up, false);
    } else {
        puts("LAMB INVALID");
    }
    explicit_bzero(&tmp, sizeof(tmp));
    return true;
}

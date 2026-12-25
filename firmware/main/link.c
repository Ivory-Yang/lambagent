// An independent worker keeps TLS and inference waits out of the Wi-Fi event loop.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "esp_http_client.h"
#include "esp_timer.h"
#include "lwip/inet.h"
#include "nvs.h"
#include "link.h"

extern const char ca[] asm("_binary_ca_pem_start");
typedef struct {
    char ip[16], token[65];
} endpoint_t;
typedef struct {
    endpoint_t target;
    unsigned generation;
    bool heartbeat;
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
    esp_http_client_handle_t client = esp_http_client_init(&cfg);
    esp_err_t err = client ? esp_http_client_set_header(client, "Authorization", auth) : ESP_FAIL;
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
            puts("LAMB HEARTBEAT OK");
        } else {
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

static void worker(void *arg) {
    job_t job;
    while (true) {
        xQueueReceive(jobs, &job, portMAX_DELAY);
        if (atomic_load(&up) && job.generation == atomic_load(&generation)) {
            request(&job);
        } else if (!job.heartbeat) {
            puts("LAMB NO_LINK");
        }
        atomic_store(job.heartbeat ? &probing : &pending, false);
        explicit_bzero(&job, sizeof(job));
    }
}

static void submit(const char *text, bool heartbeat) {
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
    job_t job = {.target = target, .generation = atomic_load(&generation), .heartbeat = heartbeat};
    if (text) {
        strlcpy(job.text, text, sizeof(job.text));
    }
    if (xQueueSend(jobs, &job, 0) != pdTRUE) {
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
    jobs = xQueueCreate(2, sizeof(job_t));
    if (!jobs || xTaskCreate(worker, "lamb_https", 10240, NULL, 4, NULL) != pdPASS) {
        abort();
    }
}

// Called periodically by the same task that handles the USB console.
void link_online(bool online) {
    static int64_t next;
    int64_t now = esp_timer_get_time();
    bool old = atomic_exchange(&up, online);
    if (old && !online) {
        atomic_fetch_add(&generation, 1);
    }
    if (online && target.ip[0] && (!old || now >= next)) {
        next = now + 30000000;
        submit(NULL, true);
    }
}

void link_send_text(const char *text) {
    if (!text || !text[0] || strlen(text) > 1024 || strpbrk(text, "\r\n")) {
        puts("LAMB INVALID");
        return;
    }
    submit(text, false);
}

bool link_command(const char *line) {
    if (!strcmp(line, "PING")) {
        submit(NULL, false);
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

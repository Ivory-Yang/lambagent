// ESP32-S3 voice board. Provisioning is local to UART0, with no console echo.
#include <stdio.h>
#include <time.h>
#include <sys/time.h>
#include "esp_netif_sntp.h"
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "driver/uart.h"
#include "driver/gpio.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "esp_mac.h"
#include "esp_timer.h"
#include "nvs_flash.h"
#include "nvs.h"
#include "link.h"
#include "audio.h"

typedef struct {
    uint8_t name[33], key[64];
} network_t;
typedef struct {
    int type, reason;
} notice_t;
enum { DOWN, UP, LOST };
static QueueHandle_t events;
static nvs_handle_t store;
static esp_netif_t *net;
static network_t network;
static bool online, pending;
static int64_t retry_at, deadline;
static unsigned delay_s = 1;
static int64_t now(void) { return esp_timer_get_time() / 1000; }
#define READY "LAMB READY d4eee4 v6.3.2"

static void changed(void *arg, esp_event_base_t base, int32_t id, void *data) {
    notice_t msg = {0};
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        msg.type = DOWN;
        msg.reason = ((wifi_event_sta_disconnected_t *)data)->reason;
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        msg.type = UP;
    } else if (base == IP_EVENT && id == IP_EVENT_STA_LOST_IP) {
        msg.type = LOST;
    } else {
        return;
    }
    xQueueSend(events, &msg, 0);
}

static bool report(void) {
    wifi_ap_record_t ap;
    esp_netif_ip_info_t info;
    if (online && esp_wifi_sta_get_ap_info(&ap) == ESP_OK &&
        esp_netif_get_ip_info(net, &info) == ESP_OK && info.ip.addr) {
        printf("LAMB ONLINE ip=" IPSTR " rssi=%d ch=%u saved=%d uptime=%lld\n", IP2STR(&info.ip),
               ap.rssi, ap.primary, !pending, now() / 1000);
        return true;
    }
    printf("LAMB %s\n", network.name[0] ? "CONNECTING" : "UNCONFIGURED");
    return false;
}

static void retry(int reason) {
    online = false;
    link_online(false);
    deadline = 0;
    retry_at = now() + 1000 * delay_s;
    printf("LAMB OFFLINE reason=%d retry=%u\n", reason, delay_s);
    delay_s = delay_s < 16 ? delay_s * 2 : 30;
}

static void start_network(void) {
    wifi_config_t cfg = {0};
    memcpy(cfg.sta.ssid, network.name, sizeof(cfg.sta.ssid));
    memcpy(cfg.sta.password, network.key, sizeof(cfg.sta.password));
    cfg.sta.threshold.authmode = WIFI_AUTH_WPA2_PSK;
    cfg.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    cfg.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    cfg.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
    esp_err_t err = esp_wifi_set_config(WIFI_IF_STA, &cfg);
    explicit_bzero(&cfg, sizeof(cfg));
    if (err != ESP_OK) {
        retry(-1);
        return;
    }
    retry_at = 0;
    deadline = now() + 30000;
    if (esp_wifi_connect() != ESP_OK) {
        retry(-2);
    }
}

static int decode(const char *src, uint8_t *dst, size_t max) {
    size_t n = strlen(src);
    if (!n || n % 2 || n / 2 >= max) {
        return -1;
    }
    for (size_t i = 0; i < n; i += 2) {
        const char *digits = "0123456789abcdef";
        const char *a = strchr(digits, src[i]), *b = strchr(digits, src[i + 1]);
        if (!a || !b) {
            return -1;
        }
        dst[i / 2] = 16 * (a - digits) + (b - digits);
        if (!dst[i / 2]) {
            return -1;
        }
    }
    return n / 2;
}

// USB can provide UTC on isolated LANs. Otherwise SNTP runs after DHCP.
#define CLOCK_FLOOR 1767225600LL // 2026-01-01 UTC
static bool clock_ready(void) { return time(NULL) >= CLOCK_FLOOR; }

static void command(char *line) {
    if (!strcmp(line, "VOLUME") || !strncmp(line, "VOLUME ", 7)) {
        if (line[6]) {
            const char *arg = line + 7;
            size_t len = strlen(arg);
            if (!len || len > 3 || strspn(arg, "0123456789") != len) {
                puts("LAMB INVALID");
                return;
            }
            unsigned value = (unsigned)atoi(arg);
            if (value < 1 || value > 100) {
                puts("LAMB INVALID");
                return;
            }
            if (value != audio_volume()) {
                if (nvs_set_u8(store, "volume", (uint8_t)value) != ESP_OK ||
                    nvs_commit(store) != ESP_OK) {
                    puts("LAMB FAIL volume");
                    return;
                }
                audio_set_volume(value);
            }
        }
        printf("LAMB VOLUME %u\n", audio_volume());
        return;
    }
    if (!strncmp(line, "TIME ", 5)) {
        const char *stamp = line + 5;
        if (strlen(stamp) != 10 || strspn(stamp, "0123456789") != 10) {
            puts("LAMB INVALID");
            return;
        }
        struct timeval tv = {.tv_sec = strtoll(stamp, NULL, 10)};
        if (tv.tv_sec < CLOCK_FLOOR || settimeofday(&tv, NULL) != 0) {
            puts("LAMB INVALID");
        } else {
            link_online(online);
            puts("LAMB TIME_OK");
        }
        return;
    }
    if (!strcmp(line, "HELLO")) {
        puts(READY);
        report();
        return;
    }
    if (online && !clock_ready() && (!strcmp(line, "PING") || !strcmp(line, "TALK") || !strncmp(line, "CHAT ", 5))) {
        puts("LAMB NO_TIME");
        return;
    }
    if (!strcmp(line, "BUTTON")) {  // BOOT events must originate from GPIO0.
        puts("LAMB INVALID");
        return;
    }
    if (link_command(line)) {
        return;
    }
    if (!strcmp(line, "STATUS")) {
        report();
        return;
    }
    if (!strcmp(line, "RECONNECT") && online) {
        printf("LAMB TEST_DISCONNECT\n");
        esp_wifi_disconnect();
        return;
    }
    if (!strncmp(line, "CHECK ", 6) && !network.name[0]) {
        uint8_t ssid[33] = {0};
        if (decode(line + 6, ssid, sizeof(ssid)) < 1) {
            return;
        }
        wifi_scan_config_t scan = {.ssid = ssid, .show_hidden = true};
        if (esp_wifi_scan_start(&scan, true) != ESP_OK) {
            puts("LAMB SCAN_ERROR");
            return;
        }
        uint16_t count = 1;
        wifi_ap_record_t ap = {0};
        if (esp_wifi_scan_get_ap_records(&count, &ap) == ESP_OK && count) {
            printf("LAMB FOUND ch=%u rssi=%d auth=%d\n", ap.primary, ap.rssi, ap.authmode);
        } else {
            puts("LAMB NOT_FOUND");
        }
        return;
    }
    if (strncmp(line, "SET ", 4)) {
        return;
    }
    char *key = strchr(line + 4, ' ');
    if (!key) {
        return;
    }
    *key++ = '\0';
    network_t tmp = {0};
    if (decode(line + 4, tmp.name, sizeof(tmp.name)) > 0 &&
        decode(key, tmp.key, sizeof(tmp.key)) >= 8) {
        esp_wifi_disconnect();
        online = false;
        link_online(false);
        network = tmp;
        pending = true;
        delay_s = 1;
        deadline = 0;
        retry_at = now() + 500;
        puts("LAMB ACCEPTED");
    } else {
        puts("LAMB INVALID");
    }
    explicit_bzero(&tmp, sizeof(tmp));
}

void app_main(void) {
    uint8_t mac[6];
    ESP_ERROR_CHECK(esp_efuse_mac_get_default(mac));
    if (mac[3] != 0xd4 || mac[4] != 0xee || mac[5] != 0xe4) {
        puts("LAMB WRONG_BOARD");
        return;
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    ESP_ERROR_CHECK(uart_driver_install(UART_NUM_0, 2048, 0, 0, NULL, 0));
    ESP_ERROR_CHECK(nvs_flash_init());
    ESP_ERROR_CHECK(nvs_open("lamb", NVS_READWRITE, &store));
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    net = esp_netif_create_default_wifi_sta();
    events = xQueueCreate(16, sizeof(notice_t));
    if (!events || !net) {
        abort();
    }
    ESP_ERROR_CHECK(esp_netif_set_hostname(net, "lamb-d4eee4"));
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(
        esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, changed, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, ESP_EVENT_ANY_ID, changed, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_start());
    size_t n = sizeof(network);
    if (nvs_get_blob(store, "network", &network, &n) == ESP_OK && n == sizeof(network) &&
        network.name[0] && !network.name[32] && !network.key[63]) {
        retry_at = now() + 100;
    } else {
        memset(&network, 0, sizeof(network));
    }
    esp_sntp_config_t sync = ESP_NETIF_SNTP_DEFAULT_CONFIG("pool.ntp.org");
    sync.start = false;
    sync.wait_for_sync = false;
    ESP_ERROR_CHECK(esp_netif_sntp_init(&sync));
    uint8_t volume;
    if (nvs_get_u8(store, "volume", &volume) == ESP_OK) audio_set_volume(volume);
    link_init();
    gpio_config_t button = {
        .pin_bit_mask = 1ULL << GPIO_NUM_0, .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&button));
    bool released = false;
    int64_t changed_at = 0;
    int last_level = -1;
    puts(READY);
    report();
    static char line[1050] = {0};
    size_t used = 0;
    int64_t last = 0;
    while (true) {
        notice_t m;
        while (xQueueReceive(events, &m, 0) == pdTRUE) {
            if (m.type == UP) {
                wifi_ap_record_t ap;
                if (esp_wifi_sta_get_ap_info(&ap) != ESP_OK ||
                    strncmp((char *)ap.ssid, (char *)network.name, 32)) {
                    continue;
                }
                online = true;
                if (!clock_ready()) {
                    puts("LAMB SYNCING");
                    if (esp_netif_sntp_start() != ESP_OK) {
                        puts("LAMB NO_TIME");
                    }
                }
                delay_s = 1;
                retry_at = deadline = 0;
                if (pending &&
                    nvs_set_blob(store, "network", &network, sizeof(network)) == ESP_OK &&
                    nvs_commit(store) == ESP_OK) {
                    pending = false;
                }
                report();
            } else if (m.type == DOWN && network.name[0]) {
                retry(m.reason);
            } else if (m.type == LOST && online) {
                esp_wifi_disconnect();
                retry(-3);
            }
        }
        link_online(online && clock_ready());
        int level = gpio_get_level(GPIO_NUM_0);
        if (level != last_level) {
            last_level = level;
            changed_at = now();
        } else if (now() - changed_at >= 35) {
            if (!level && released) link_command("BUTTON");
            released = level;
        }
        if (deadline && now() >= deadline) {
            esp_wifi_disconnect();
            retry(-4);
        }
        if (retry_at && now() >= retry_at) {
            start_network();
        }
        if (used && now() - last > 3000) {
            used = 0;
            explicit_bzero(line, sizeof(line));
        }
        uint8_t buf[64];
        int len = uart_read_bytes(UART_NUM_0, buf, sizeof(buf), pdMS_TO_TICKS(50));
        for (int i = 0; i < len; i++) {
            last = now();
            if (buf[i] == '\n' || buf[i] == '\r') {
                if (used && used < sizeof(line)) {
                    command(line);
                }
                explicit_bzero(line, sizeof(line));
                used = 0;
            } else if (!buf[i]) {
                used = sizeof(line);
            } else if (used < sizeof(line)) {
                line[used++] = buf[i];
            }
        }
        explicit_bzero(buf, sizeof(buf));
    }
}

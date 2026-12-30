// Offline enrollment. Console commands never expose PCM or the feature vectors.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdatomic.h>
#include "esp_timer.h"
#include "nvs.h"
#include "training.h"
#include "audio.h"
#include "enrollment.h"

// Keep the previous wake word separate so a rollback can still use it.
#define PROFILE_KEY "xiao_yang"

enum { IDLE, ARMED, RECORD, CANCEL, SAVE, FORGET };
static atomic_int state;
static atomic_bool loaded;
static int64_t arm_until, record_until;

void training_init(void) {
    nvs_handle_t db;
    if (nvs_open("wake", NVS_READONLY, &db) != ESP_OK) return;
    wake_profile_t p = {0};
    size_t n = sizeof(p);
    if (nvs_get_blob(db, PROFILE_KEY, &p, &n) == ESP_OK && n == sizeof(p))
        atomic_store(&loaded, wake_set_profile(&p));
    explicit_bzero(&p, sizeof(p));
    nvs_close(db);
}

static bool persist(const wake_profile_t *p) {
    nvs_handle_t db;
    if (nvs_open("wake", NVS_READWRITE, &db) != ESP_OK) return false;
    esp_err_t err = p ? nvs_set_blob(db, PROFILE_KEY, p, sizeof(*p)) :
                        nvs_erase_key(db, PROFILE_KEY);
    if (!p && err == ESP_ERR_NVS_NOT_FOUND) err = ESP_OK;
    if (err == ESP_OK) err = nvs_commit(db);
    nvs_close(db);
    if (err != ESP_OK) return false;
    atomic_store(&loaded, wake_set_profile(p));
    return !p || atomic_load(&loaded);
}

bool training_busy(void) {
    return atomic_load(&state) != IDLE;
}

bool training_command(const char *line, bool busy) {
    if (!strcmp(line, "LEARN_STATUS")) {
        printf("LAMB PROFILE %d\n", (int)atomic_load(&loaded));
        return true;
    }
    if (!strcmp(line, "LEARN") || !strcmp(line, "FORGET_WAKE")) {
        if (busy || training_busy()) puts("LAMB BUSY");
        else if (!strcmp(line, "LEARN")) {
            arm_until = esp_timer_get_time() + 300000000;
            atomic_store(&state, ARMED);
            puts("LAMB LEARN_WAIT");
        } else atomic_store(&state, FORGET);
        return true;
    }
    int s = atomic_load(&state);
    if (s == IDLE) return false;
    if (s == ARMED && !strcmp(line, "BUTTON")) {
        atomic_compare_exchange_strong(&state, &s, RECORD);
    } else if (!strcmp(line, "STOP") || !strcmp(line, "BUTTON")) {
        if ((s == RECORD || s == ARMED) && atomic_compare_exchange_strong(&state, &s, CANCEL))
            puts("LAMB STOPPED");
        else puts("LAMB BUSY");
    } else if (!strcmp(line, "TALK") || !strcmp(line, "PING") || !strncmp(line, "CHAT ", 5)) {
        puts("LAMB BUSY");
    } else return false;
    return true;
}

static bool recording(void) {
    return atomic_load(&state) == RECORD && esp_timer_get_time() < record_until;
}

static const char *learn(void) {
    struct {
        wake_pattern_t example[3];
        wake_profile_t profile;
    } *data = calloc(1, sizeof(*data));
    if (!data) return "LAMB LEARN_ERROR memory";
    record_until = esp_timer_get_time() + 30000000;
    const char *result;
    int s = RECORD;
    if (!audio_learn_wake(recording, data->example))
        result = recording() ? "LAMB LEARN_ERROR audio" : "LAMB LEARN_TIMEOUT";
    else if (!wake_choose(data->example, &data->profile))
        result = "LAMB LEARN_ERROR inconsistent";
    else if (!atomic_compare_exchange_strong(&state, &s, SAVE))
        result = "LAMB LEARN_CANCELLED";
    else
        result = persist(&data->profile) ? "LAMB LEARN_SAVED" : "LAMB LEARN_ERROR storage";
    explicit_bzero(data, sizeof(*data));
    free(data);
    return result;
}

void training_run(void) {
    int s = atomic_load(&state);
    const char *result;
    if (s == ARMED) {
        if (esp_timer_get_time() >= arm_until && atomic_compare_exchange_strong(&state, &s, IDLE))
            puts("LAMB LEARN_TIMEOUT");
        return;
    }
    if (s == FORGET)
        result = persist(NULL) ? "LAMB LEARN_FORGOTTEN" : "LAMB LEARN_ERROR storage";
    else if (s == RECORD)
        result = learn();
    else if (s == CANCEL)
        result = "LAMB LEARN_CANCELLED";
    else return;
    if (atomic_exchange(&state, IDLE) == CANCEL) result = "LAMB LEARN_CANCELLED";
    puts(result);
}

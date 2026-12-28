#pragma once
#include <stdbool.h>

void training_init(void);
bool training_busy(void);
// Called by the main task, with physical BOOT edges reported as BUTTON.
bool training_command(const char *line, bool busy);
// Called only by the detector task with exclusive microphone access.
void training_run(void);

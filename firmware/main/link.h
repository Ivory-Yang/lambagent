#pragma once
#include <stdbool.h>
void link_init(void);
void link_online(bool online);
bool link_command(const char *line);
// Call from app_main only. Copies one UTF-8 line, then reports REPLY/FAIL on UART.
void link_send_text(const char *text);

idf_component_register(SRCS "wifi.c" "link.c" PRIV_REQUIRES esp_wifi nvs_flash esp_driver_uart esp_timer esp_netif esp_event esp_http_client EMBED_TXTFILES "ca.pem")

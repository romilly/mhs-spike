/*
 * Device Connect demo for the Raspberry Pi Pico 2 W.
 *
 * Joins Wi-Fi, opens a zenoh-pico session in peer mode listening on DC_LISTEN,
 * and offers:
 *   get_temperature  read the RP2350's on-chip temperature sensor
 *   get_led / set_led  read or switch the on-board LED
 *   get_uptime       seconds since boot
 * and emits `led_changed` when the LED is switched.
 *
 * Point the MCP bridge at it the same way as lazymk4:
 *   ZENOH_CONNECT=tcp/<pico-ip>:7447 DEVICE_CONNECT_DISCOVERY_MODE=d2d
 */
#include <stdio.h>
#include <string.h>

#include "FreeRTOS.h"
#include "dc_pico.h"
#include "hardware/adc.h"
#include "pico/cyw43_arch.h"
#include "pico/stdlib.h"
#include "pico/unique_id.h"
#include "task.h"

#define WIFI_TIMEOUT_MS 30000
#define TEMP_SENSOR_ADC 4 /* ADC input of the on-chip sensor on RP2040 and RP2350A */

static dc_device_t dev;
static char device_id[32];
static volatile bool led_on = false;

static cJSON *get_temperature(const cJSON *params, void *user, const char **error) {
    (void)params;
    (void)user;
    (void)error;
    adc_select_input(TEMP_SENSOR_ADC);
    float volts = adc_read() * 3.3f / 4096.0f;
    float celsius = 27.0f - (volts - 0.706f) / 0.001721f; /* datasheet formula */
    cJSON *r = cJSON_CreateObject();
    cJSON_AddNumberToObject(r, "celsius", (int)(celsius * 10.0f) / 10.0);
    return r;
}

static cJSON *led_state(void) {
    cJSON *r = cJSON_CreateObject();
    cJSON_AddBoolToObject(r, "on", led_on);
    return r;
}

static cJSON *get_led(const cJSON *params, void *user, const char **error) {
    (void)params;
    (void)user;
    (void)error;
    return led_state();
}

static cJSON *set_led(const cJSON *params, void *user, const char **error) {
    (void)user;
    const cJSON *on = cJSON_GetObjectItemCaseSensitive(params, "on");
    if (!cJSON_IsBool(on)) {
        *error = "'on' must be true or false";
        return NULL;
    }
    bool changed = led_on != cJSON_IsTrue(on);
    led_on = cJSON_IsTrue(on);
    cyw43_arch_gpio_put(CYW43_WL_GPIO_LED_PIN, led_on);
    if (changed) {
        dc_emit(&dev, "led_changed", led_state());
    }
    return led_state();
}

static cJSON *get_uptime(const cJSON *params, void *user, const char **error) {
    (void)params;
    (void)user;
    (void)error;
    cJSON *r = cJSON_CreateObject();
    cJSON_AddNumberToObject(r, "seconds", to_ms_since_boot(get_absolute_time()) / 1000);
    return r;
}

static void run_device(void) {
    z_owned_config_t config;
    z_config_default(&config);
    zp_config_insert(z_loan_mut(config), Z_CONFIG_MODE_KEY, "peer");
    zp_config_insert(z_loan_mut(config), Z_CONFIG_LISTEN_KEY, DC_LISTEN);

    z_owned_session_t s;
    if (z_open(&s, z_move(config), NULL) < 0) {
        printf("Unable to open zenoh session\n");
        return;
    }

    if (strlen(DC_DEVICE_ID) > 0) {
        snprintf(device_id, sizeof device_id, "%s", DC_DEVICE_ID);
    } else {
        char uid[2 * PICO_UNIQUE_BOARD_ID_SIZE_BYTES + 1];
        pico_get_unique_board_id_string(uid, sizeof uid);
        snprintf(device_id, sizeof device_id, "pico-%s", uid);
    }

    dc_device_init(&dev, device_id, "pico2w_demo");
    dc_set_description(&dev, "Raspberry Pi Pico 2 W running dc_pico");
    if (strlen(DC_LOCATION) > 0) {
        dc_set_location(&dev, DC_LOCATION);
    }
    dc_set_labels(&dev, "{\"category\": [\"sensor\", \"microcontroller\"]}");
    dc_add_rpc(&dev, "get_temperature", "Read the chip's temperature sensor in degrees Celsius", NULL,
               get_temperature, NULL);
    dc_add_rpc(&dev, "get_led", "Report whether the on-board LED is on", NULL, get_led, NULL);
    dc_add_rpc(&dev, "set_led", "Switch the on-board LED on or off",
               "{\"type\":\"object\",\"properties\":{\"on\":{\"type\":\"boolean\"}},\"required\":[\"on\"]}",
               set_led, NULL);
    dc_add_rpc(&dev, "get_uptime", "Seconds since the board booted", NULL, get_uptime, NULL);
    dc_add_event(&dev, "led_changed", "The on-board LED was switched",
                 "{\"type\":\"object\",\"properties\":{\"on\":{\"type\":\"boolean\"}},\"required\":[\"on\"]}");

    if (dc_start(&dev, z_loan(s)) < 0) {
        printf("dc_start failed\n");
        z_drop(z_move(s));
        return;
    }
    printf("Device Connect device '%s' listening on %s\n", device_id, DC_LISTEN);

    for (;;) {
        dc_poll(&dev);
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}

static void *rtos_malloc(size_t size) { return pvPortMalloc(size); }

static void main_task(void *params) {
    (void)params;
    vTaskDelay(pdMS_TO_TICKS(2000)); /* give USB serial time to attach */

    /* cJSON runs on several tasks; use the FreeRTOS heap, which is thread-safe. */
    cJSON_Hooks hooks = {rtos_malloc, vPortFree};
    cJSON_InitHooks(&hooks);

    adc_init();
    adc_set_temp_sensor_enabled(true);

    if (cyw43_arch_init()) {
        printf("Wi-Fi init failed\n");
        vTaskDelete(NULL);
    }
    cyw43_arch_enable_sta_mode();
    printf("Connecting to Wi-Fi '%s'...\n", WIFI_SSID);
    if (cyw43_arch_wifi_connect_timeout_ms(WIFI_SSID, WIFI_PASSWORD, CYW43_AUTH_WPA2_AES_PSK, WIFI_TIMEOUT_MS) !=
        0) {
        printf("Wi-Fi connection failed\n");
        vTaskDelete(NULL);
    }
    printf("Wi-Fi connected, IP %s\n", ip4addr_ntoa(netif_ip4_addr(&cyw43_state.netif[CYW43_ITF_STA])));

    run_device();
    vTaskDelete(NULL);
}

int main(void) {
    stdio_init_all();
    xTaskCreate(main_task, "dc_main", configMINIMAL_STACK_SIZE * 16, NULL, tskIDLE_PRIORITY + 2UL, NULL);
    vTaskStartScheduler();
    return 0;
}

/*
 * A Device Connect demo device for Linux, built on dc_pico.
 *
 *   dc_linux_demo [-i device_id] [-l listen_endpoint] [-e connect_endpoint]
 *
 * Defaults: device id "c-demo", peer mode listening on tcp/0.0.0.0:7447.
 * It exposes the same kind of RPCs and events as the Pico 2 W demo, minus the
 * hardware, so the library can be tested on a workstation.
 */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "dc_pico.h"

static volatile sig_atomic_t stop = 0;
static void on_signal(int sig) {
    (void)sig;
    stop = 1;
}

static dc_device_t dev;
static int counter = 0;

static cJSON *get_count(const cJSON *params, void *user, const char **error) {
    (void)params;
    (void)user;
    (void)error;
    cJSON *r = cJSON_CreateObject();
    cJSON_AddNumberToObject(r, "count", counter);
    return r;
}

static cJSON *increment(const cJSON *params, void *user, const char **error) {
    (void)user;
    const cJSON *by = cJSON_GetObjectItemCaseSensitive(params, "by");
    int step = 1;
    if (by != NULL) {
        if (!cJSON_IsNumber(by)) {
            *error = "'by' must be a number";
            return NULL;
        }
        step = by->valueint;
    }
    counter += step;
    cJSON *ev = cJSON_CreateObject();
    cJSON_AddNumberToObject(ev, "count", counter);
    dc_emit(&dev, "count_changed", ev);
    return get_count(params, user, error);
}

int main(int argc, char **argv) {
    const char *device_id = "c-demo";
    const char *listen = "tcp/0.0.0.0:7447";
    const char *connect = NULL;
    int opt;
    while ((opt = getopt(argc, argv, "i:l:e:")) != -1) {
        switch (opt) {
            case 'i': device_id = optarg; break;
            case 'l': listen = optarg; break;
            case 'e': connect = optarg; break;
            default:
                fprintf(stderr, "usage: %s [-i device_id] [-l listen] [-e connect]\n", argv[0]);
                return 2;
        }
    }

    z_owned_config_t config;
    z_config_default(&config);
    if (connect) {
        zp_config_insert(z_loan_mut(config), Z_CONFIG_MODE_KEY, "client");
        zp_config_insert(z_loan_mut(config), Z_CONFIG_CONNECT_KEY, connect);
    } else {
        zp_config_insert(z_loan_mut(config), Z_CONFIG_MODE_KEY, "peer");
        zp_config_insert(z_loan_mut(config), Z_CONFIG_LISTEN_KEY, listen);
    }

    z_owned_session_t s;
    if (z_open(&s, z_move(config), NULL) < 0) {
        fprintf(stderr, "Unable to open zenoh session\n");
        return 1;
    }

    dc_device_init(&dev, device_id, "c_demo_counter");
    dc_set_description(&dev, "dc_pico demo counter running on Linux");
    dc_set_location(&dev, "lab/bench");
    dc_set_labels(&dev, "{\"category\": [\"demo\"]}");
    dc_add_rpc(&dev, "get_count", "Return the current count", NULL, get_count, NULL);
    dc_add_rpc(&dev, "increment", "Add `by` (default 1) to the count and return it",
               "{\"type\":\"object\",\"properties\":{\"by\":{\"type\":\"integer\",\"default\":1}},\"required\":[]}",
               increment, NULL);
    dc_add_event(&dev, "count_changed", "The count changed",
                 "{\"type\":\"object\",\"properties\":{\"count\":{\"type\":\"integer\"}},\"required\":[\"count\"]}");

    if (dc_start(&dev, z_loan(s)) < 0) {
        fprintf(stderr, "dc_start failed\n");
        z_drop(z_move(s));
        return 1;
    }
    printf("Device %s running\n", device_id);
    fflush(stdout);

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    while (!stop) {
        dc_poll(&dev);
        usleep(100 * 1000);
    }

    dc_stop(&dev);
    z_drop(z_move(s));
    return 0;
}

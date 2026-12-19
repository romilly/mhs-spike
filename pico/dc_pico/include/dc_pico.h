/*
 * dc_pico: a minimal Device Connect device runtime for zenoh-pico.
 *
 * Lets a microcontroller (for example a Raspberry Pi Pico 2 W) take part in an
 * Arm Device Connect mesh in device-to-device (D2D) mode. It speaks the same
 * wire format as device-connect-edge:
 *
 *   device-connect/<tenant>/<id>/presence     JSON presence, 2 Hz for 10 s, then every 5 s
 *   device-connect/<tenant>/discovery/probe    answered with an immediate presence
 *   device-connect/<tenant>/<id>/cmd           queryable, JSON-RPC 2.0 request/response
 *   device-connect/<tenant>/<id>/event/<name>  JSON-RPC 2.0 notification
 *   device-connect/<tenant>/<id>/heartbeat     {"device_id", "ts"}
 *
 * The application owns the zenoh session. Typical use:
 *
 *   static dc_device_t dev;
 *   dc_device_init(&dev, "pico2w-1", "pico_demo");
 *   dc_add_rpc(&dev, "get_temperature", "Read the die temperature", NULL, get_temp, NULL);
 *   dc_add_event(&dev, "button_pressed", "The button was pressed", NULL);
 *   dc_start(&dev, z_loan(session));
 *   for (;;) { dc_poll(&dev); sleep_ms(100); }
 *
 * RPC handlers run on zenoh-pico's read task, not on the thread that calls
 * dc_poll(). Keep them short and make shared state safe to touch from there.
 */
#ifndef DC_PICO_H
#define DC_PICO_H

#include <stdbool.h>
#include <stddef.h>

#include "cJSON.h"
#include "zenoh-pico.h"

#ifdef __cplusplus
extern "C" {
#endif

#ifndef DC_MAX_RPCS
#define DC_MAX_RPCS 16
#endif
#ifndef DC_MAX_EVENTS
#define DC_MAX_EVENTS 16
#endif

#define DC_DEFAULT_TENANT "default"

/* Timings copied from device_connect_edge.discovery. */
#define DC_BURST_INTERVAL_MS 500
#define DC_BURST_DURATION_MS 10000
#define DC_STEADY_INTERVAL_MS 5000
#define DC_HEARTBEAT_INTERVAL_MS 5000

/*
 * An RPC handler. `params` is the JSON-RPC params object (never NULL; an empty
 * object when the caller sent none). Return a cJSON value for the result; the
 * library takes ownership and frees it. To fail, return NULL and set *error to
 * a static message string.
 */
typedef cJSON *(*dc_rpc_fn)(const cJSON *params, void *user, const char **error);

typedef struct {
    const char *name;
    const char *description;
    const char *params_schema; /* JSON Schema text, or NULL for "no parameters" */
    dc_rpc_fn fn;
    void *user;
} dc_rpc_t;

typedef struct {
    const char *name;
    const char *description;
    const char *payload_schema; /* JSON Schema text, or NULL */
} dc_event_t;

typedef struct {
    const char *device_id;
    const char *device_type;
    const char *tenant;
    const char *description;
    const char *location;
    const char *labels_json; /* device labels as a JSON object, or NULL */

    dc_rpc_t rpcs[DC_MAX_RPCS];
    size_t n_rpcs;
    dc_event_t events[DC_MAX_EVENTS];
    size_t n_events;

    /* Runtime state: managed by the library. */
    const z_loaned_session_t *session;
    z_owned_queryable_t cmd_queryable;
    z_owned_subscriber_t probe_subscriber;
    char *capabilities_json; /* cached, built by dc_start() */
    z_clock_t started;
    unsigned long last_presence_ms;
    unsigned long last_heartbeat_ms;
    unsigned long burst_until_ms;
    volatile bool probe_pending;
    bool running;
} dc_device_t;

/* Set up a device description. Strings are not copied: keep them alive. */
void dc_device_init(dc_device_t *dev, const char *device_id, const char *device_type);

/* Optional descriptive fields. Call before dc_start(). */
void dc_set_description(dc_device_t *dev, const char *description);
void dc_set_location(dc_device_t *dev, const char *location);
void dc_set_labels(dc_device_t *dev, const char *labels_json);
void dc_set_tenant(dc_device_t *dev, const char *tenant);

/* Register an RPC or an event. Return 0 on success, -1 if the table is full. */
int dc_add_rpc(dc_device_t *dev, const char *name, const char *description, const char *params_schema,
               dc_rpc_fn fn, void *user);
int dc_add_event(dc_device_t *dev, const char *name, const char *description, const char *payload_schema);

/* Declare the command queryable and probe subscriber, and announce presence. */
int dc_start(dc_device_t *dev, const z_loaned_session_t *session);

/* Publish presence and heartbeats when they are due. Call at least every 250 ms. */
void dc_poll(dc_device_t *dev);

/*
 * Publish event `name`. `params` must be a JSON object or NULL; the library
 * takes ownership of it. Returns 0 on success.
 */
int dc_emit(dc_device_t *dev, const char *name, cJSON *params);

/* Announce departure and undeclare everything. */
void dc_stop(dc_device_t *dev);

/* Exposed for tests: build the presence JSON. Caller frees with cJSON_free(). */
char *dc_build_presence(dc_device_t *dev, bool departing);

#ifdef __cplusplus
}
#endif

#endif /* DC_PICO_H */

#include "dc_pico.h"

#include <stdio.h>
#include <string.h>

#define KEY_MAX 160

static double wall_seconds(void) {
    _z_time_since_epoch t;
    if (_z_get_time_since_epoch(&t) != _Z_RES_OK) {
        return 0.0;
    }
    return (double)t.secs + (double)t.nanos / 1e9;
}

static unsigned long uptime_ms(dc_device_t *dev) { return z_clock_elapsed_ms(&dev->started); }

static int make_key(char *buf, const dc_device_t *dev, const char *suffix) {
    int n = snprintf(buf, KEY_MAX, "device-connect/%s/%s/%s", dev->tenant, dev->device_id, suffix);
    return (n > 0 && n < KEY_MAX) ? 0 : -1;
}

static int put_json(dc_device_t *dev, const char *key, const char *json) {
    z_view_keyexpr_t ke;
    if (z_view_keyexpr_from_str(&ke, key) < 0) {
        return -1;
    }
    z_owned_bytes_t payload;
    z_bytes_copy_from_str(&payload, json);
    return z_put(dev->session, z_loan(ke), z_move(payload), NULL) < 0 ? -1 : 0;
}

/* Parse a JSON Schema string, falling back to an empty object schema. */
static cJSON *schema_or_default(const char *text) {
    cJSON *schema = text ? cJSON_Parse(text) : NULL;
    if (schema == NULL) {
        schema = cJSON_CreateObject();
        cJSON_AddStringToObject(schema, "type", "object");
        cJSON_AddItemToObject(schema, "properties", cJSON_CreateObject());
        cJSON_AddItemToObject(schema, "required", cJSON_CreateArray());
    }
    return schema;
}

static cJSON *labels_or_null(const char *text) {
    cJSON *labels = text ? cJSON_Parse(text) : NULL;
    return labels ? labels : cJSON_CreateNull();
}

/* Same shape as DeviceCapabilities.model_dump() in device-connect-edge. */
static cJSON *build_capabilities(const dc_device_t *dev) {
    cJSON *caps = cJSON_CreateObject();
    cJSON_AddStringToObject(caps, "description", dev->description ? dev->description : "");

    cJSON *functions = cJSON_AddArrayToObject(caps, "functions");
    for (size_t i = 0; i < dev->n_rpcs; i++) {
        const dc_rpc_t *r = &dev->rpcs[i];
        cJSON *f = cJSON_CreateObject();
        cJSON_AddStringToObject(f, "name", r->name);
        cJSON_AddStringToObject(f, "description", r->description ? r->description : "");
        cJSON_AddItemToObject(f, "parameters", schema_or_default(r->params_schema));
        cJSON_AddNullToObject(f, "labels");
        cJSON_AddArrayToObject(f, "tags");
        cJSON_AddItemToArray(functions, f);
    }

    cJSON *events = cJSON_AddArrayToObject(caps, "events");
    for (size_t i = 0; i < dev->n_events; i++) {
        const dc_event_t *e = &dev->events[i];
        cJSON *ev = cJSON_CreateObject();
        cJSON_AddStringToObject(ev, "name", e->name);
        cJSON_AddStringToObject(ev, "description", e->description ? e->description : "");
        cJSON_AddItemToObject(ev, "payload_schema", schema_or_default(e->payload_schema));
        cJSON_AddNullToObject(ev, "labels");
        cJSON_AddArrayToObject(ev, "tags");
        cJSON_AddItemToArray(events, ev);
    }

    cJSON_AddItemToObject(caps, "labels", labels_or_null(dev->labels_json));
    return caps;
}

void dc_device_init(dc_device_t *dev, const char *device_id, const char *device_type) {
    memset(dev, 0, sizeof(*dev));
    dev->device_id = device_id;
    dev->device_type = device_type;
    dev->tenant = DC_DEFAULT_TENANT;
}

void dc_set_description(dc_device_t *dev, const char *description) { dev->description = description; }
void dc_set_location(dc_device_t *dev, const char *location) { dev->location = location; }
void dc_set_labels(dc_device_t *dev, const char *labels_json) { dev->labels_json = labels_json; }
void dc_set_tenant(dc_device_t *dev, const char *tenant) { dev->tenant = tenant; }

int dc_add_rpc(dc_device_t *dev, const char *name, const char *description, const char *params_schema,
               dc_rpc_fn fn, void *user) {
    if (dev->n_rpcs >= DC_MAX_RPCS) {
        return -1;
    }
    dev->rpcs[dev->n_rpcs++] = (dc_rpc_t){name, description, params_schema, fn, user};
    return 0;
}

int dc_add_event(dc_device_t *dev, const char *name, const char *description, const char *payload_schema) {
    if (dev->n_events >= DC_MAX_EVENTS) {
        return -1;
    }
    dev->events[dev->n_events++] = (dc_event_t){name, description, payload_schema};
    return 0;
}

char *dc_build_presence(dc_device_t *dev, bool departing) {
    cJSON *p = cJSON_CreateObject();
    cJSON_AddStringToObject(p, "device_id", dev->device_id);
    if (departing) {
        cJSON_AddBoolToObject(p, "departing", true);
    } else {
        cJSON *caps = dev->capabilities_json ? cJSON_Parse(dev->capabilities_json) : build_capabilities(dev);
        cJSON_AddItemToObject(p, "capabilities", caps);

        cJSON *identity = cJSON_AddObjectToObject(p, "identity");
        cJSON_AddStringToObject(identity, "device_type", dev->device_type);

        cJSON *status = cJSON_AddObjectToObject(p, "status");
        if (dev->location) {
            cJSON_AddStringToObject(status, "location", dev->location);
        }
        cJSON_AddStringToObject(status, "availability", "idle");
        cJSON_AddNumberToObject(status, "busy_score", 0.0);
        cJSON_AddBoolToObject(status, "online", true);
    }
    cJSON_AddNumberToObject(p, "ts", wall_seconds());
    cJSON_AddBoolToObject(p, "d2d", true);
    char *out = cJSON_PrintUnformatted(p);
    cJSON_Delete(p);
    return out;
}

static void publish_presence(dc_device_t *dev) {
    char key[KEY_MAX];
    if (make_key(key, dev, "presence") < 0) {
        return;
    }
    char *json = dc_build_presence(dev, false);
    if (json) {
        put_json(dev, key, json);
        cJSON_free(json);
    }
}

static void publish_heartbeat(dc_device_t *dev) {
    char key[KEY_MAX];
    if (make_key(key, dev, "heartbeat") < 0) {
        return;
    }
    cJSON *beat = cJSON_CreateObject();
    cJSON_AddStringToObject(beat, "device_id", dev->device_id);
    cJSON_AddNumberToObject(beat, "ts", wall_seconds());
    char *json = cJSON_PrintUnformatted(beat);
    cJSON_Delete(beat);
    if (json) {
        put_json(dev, key, json);
        cJSON_free(json);
    }
}

static cJSON *rpc_error(cJSON *id, int code, const char *message) {
    cJSON *resp = cJSON_CreateObject();
    cJSON_AddStringToObject(resp, "jsonrpc", "2.0");
    cJSON_AddItemToObject(resp, "id", id ? cJSON_Duplicate(id, true) : cJSON_CreateNull());
    cJSON *err = cJSON_AddObjectToObject(resp, "error");
    cJSON_AddNumberToObject(err, "code", code);
    cJSON_AddStringToObject(err, "message", message);
    return resp;
}

/* Handle one JSON-RPC request; returns the response object, or NULL for a notification. */
static cJSON *handle_request(dc_device_t *dev, const char *text) {
    cJSON *req = cJSON_Parse(text);
    if (req == NULL) {
        return rpc_error(NULL, -32700, "Parse error");
    }
    cJSON *id = cJSON_GetObjectItemCaseSensitive(req, "id");
    if (id == NULL) {
        cJSON_Delete(req);
        return NULL;
    }
    cJSON *method = cJSON_GetObjectItemCaseSensitive(req, "method");
    cJSON *params = cJSON_GetObjectItemCaseSensitive(req, "params");
    cJSON *resp = NULL;

    if (!cJSON_IsString(method)) {
        resp = rpc_error(id, -32600, "Invalid request");
        goto done;
    }
    if (params == NULL || !cJSON_IsObject(params)) {
        cJSON_DeleteItemFromObjectCaseSensitive(req, "params");
        params = cJSON_AddObjectToObject(req, "params");
    }
    /* Tracing metadata added by device-connect callers; handlers don't need it. */
    cJSON_DeleteItemFromObjectCaseSensitive(params, "_dc_meta");

    const dc_rpc_t *rpc = NULL;
    for (size_t i = 0; i < dev->n_rpcs; i++) {
        if (strcmp(dev->rpcs[i].name, method->valuestring) == 0) {
            rpc = &dev->rpcs[i];
            break;
        }
    }
    if (rpc == NULL) {
        char msg[96];
        snprintf(msg, sizeof msg, "Unknown method: %s", method->valuestring);
        resp = rpc_error(id, -32601, msg);
        goto done;
    }

    const char *error = NULL;
    cJSON *result = rpc->fn(params, rpc->user, &error);
    if (result == NULL) {
        resp = rpc_error(id, -32000, error ? error : "Handler failed");
        goto done;
    }
    resp = cJSON_CreateObject();
    cJSON_AddStringToObject(resp, "jsonrpc", "2.0");
    cJSON_AddItemToObject(resp, "id", cJSON_Duplicate(id, true));
    cJSON_AddItemToObject(resp, "result", result);

done:
    cJSON_Delete(req);
    return resp;
}

static void on_cmd_query(z_loaned_query_t *query, void *ctx) {
    dc_device_t *dev = (dc_device_t *)ctx;
    z_owned_string_t body;
    const z_loaned_bytes_t *payload = z_query_payload(query);
    if (payload == NULL || z_bytes_to_string(payload, &body) < 0) {
        return;
    }
    /* cJSON needs a NUL-terminated string. */
    size_t len = z_string_len(z_loan(body));
    char *text = (char *)cJSON_malloc(len + 1);
    if (text == NULL) {
        z_drop(z_move(body));
        return;
    }
    memcpy(text, z_string_data(z_loan(body)), len);
    text[len] = '\0';
    z_drop(z_move(body));

    cJSON *resp = handle_request(dev, text);
    cJSON_free(text);
    if (resp == NULL) {
        return;
    }
    char *json = cJSON_PrintUnformatted(resp);
    cJSON_Delete(resp);
    if (json == NULL) {
        return;
    }
    z_owned_bytes_t reply;
    z_bytes_copy_from_str(&reply, json);
    cJSON_free(json);
    z_query_reply(query, z_query_keyexpr(query), z_move(reply), NULL);
}

static void on_probe(z_loaned_sample_t *sample, void *ctx) {
    (void)sample;
    /* Answer from dc_poll() rather than from zenoh's read task. */
    ((dc_device_t *)ctx)->probe_pending = true;
}

int dc_start(dc_device_t *dev, const z_loaned_session_t *session) {
    char key[KEY_MAX];
    dev->session = session;
    dev->capabilities_json = NULL;
    cJSON *caps = build_capabilities(dev);
    dev->capabilities_json = cJSON_PrintUnformatted(caps);
    cJSON_Delete(caps);

    z_view_keyexpr_t ke;
    z_queryable_options_t qopts;
    z_queryable_options_default(&qopts);
    qopts.complete = true;
    z_owned_closure_query_t qcb;
    z_closure(&qcb, on_cmd_query, NULL, dev);
    if (make_key(key, dev, "cmd") < 0 || z_view_keyexpr_from_str(&ke, key) < 0 ||
        z_declare_queryable(session, &dev->cmd_queryable, z_loan(ke), z_move(qcb), &qopts) < 0) {
        return -1;
    }

    int n = snprintf(key, sizeof key, "device-connect/%s/discovery/probe", dev->tenant);
    z_owned_closure_sample_t scb;
    z_closure(&scb, on_probe, NULL, dev);
    if (n <= 0 || n >= (int)sizeof key || z_view_keyexpr_from_str(&ke, key) < 0 ||
        z_declare_subscriber(session, &dev->probe_subscriber, z_loan(ke), z_move(scb), NULL) < 0) {
        z_drop(z_move(dev->cmd_queryable));
        return -1;
    }

    dev->started = z_clock_now();
    dev->burst_until_ms = DC_BURST_DURATION_MS;
    dev->running = true;
    publish_presence(dev);
    publish_heartbeat(dev);
    dev->last_presence_ms = dev->last_heartbeat_ms = 0;
    return 0;
}

void dc_poll(dc_device_t *dev) {
    if (!dev->running) {
        return;
    }
    unsigned long now = uptime_ms(dev);
    unsigned long interval = now < dev->burst_until_ms ? DC_BURST_INTERVAL_MS : DC_STEADY_INTERVAL_MS;
    if (dev->probe_pending || now - dev->last_presence_ms >= interval) {
        dev->probe_pending = false;
        dev->last_presence_ms = now;
        publish_presence(dev);
    }
    if (now - dev->last_heartbeat_ms >= DC_HEARTBEAT_INTERVAL_MS) {
        dev->last_heartbeat_ms = now;
        publish_heartbeat(dev);
    }
}

int dc_emit(dc_device_t *dev, const char *name, cJSON *params) {
    char suffix[96];
    char key[KEY_MAX];
    int n = snprintf(suffix, sizeof suffix, "event/%s", name);
    if (!dev->running || n <= 0 || n >= (int)sizeof suffix || make_key(key, dev, suffix) < 0) {
        cJSON_Delete(params);
        return -1;
    }
    cJSON *note = cJSON_CreateObject();
    cJSON_AddStringToObject(note, "jsonrpc", "2.0");
    cJSON_AddStringToObject(note, "method", name);
    cJSON_AddItemToObject(note, "params", params ? params : cJSON_CreateObject());
    char *json = cJSON_PrintUnformatted(note);
    cJSON_Delete(note);
    if (json == NULL) {
        return -1;
    }
    int rc = put_json(dev, key, json);
    cJSON_free(json);
    return rc;
}

void dc_stop(dc_device_t *dev) {
    if (!dev->running) {
        return;
    }
    char key[KEY_MAX];
    if (make_key(key, dev, "presence") == 0) {
        char *json = dc_build_presence(dev, true);
        if (json) {
            put_json(dev, key, json);
            cJSON_free(json);
        }
    }
    z_drop(z_move(dev->probe_subscriber));
    z_drop(z_move(dev->cmd_queryable));
    cJSON_free(dev->capabilities_json);
    dev->capabilities_json = NULL;
    dev->running = false;
}

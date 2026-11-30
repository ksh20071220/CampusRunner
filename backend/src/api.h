#ifndef CR_API_H
#define CR_API_H
#include "civetweb.h"
#include "cJSON.h"
#include "database.h"
#include <stdint.h>
typedef struct {
    const char *db_path, *admin_token, *allowed_origin;
    /* Optional header set by a trusted local reverse proxy (CF-Connecting-IP or
     * X-Forwarded-For). Honoured only for loopback connections. */
    const char *client_ip_header;
} CrServer;
typedef struct {
    struct mg_connection *conn;
    const struct mg_request_info *info;
    CrServer *server;
    sqlite3 *db;
    cJSON *body;
    int64_t member_id;
    int retry_after_seconds;
    char admin_username[33];
    unsigned char admin_session_hash[32];
    unsigned char token_hash[32];
} CrRequest;
int cr_api_handler(struct mg_connection *conn, void *data);
int cr_reply(CrRequest *r, int status, cJSON *body);
int cr_error(CrRequest *r, int status, const char *code);
int cr_origin_allowed(const CrServer *server, const char *origin);
/* Client address used for rate limits: the socket peer, or the trusted proxy
 * header when the peer is loopback and CR_CLIENT_IP_HEADER is configured. */
const char *cr_client_ip(CrRequest *r, char out[64]);
int cr_json_integer(const cJSON *item, int64_t min, int64_t max, int64_t *value);
const char *cr_json_text(const cJSON *object, const char *key, size_t capacity);
int cr_authenticate(CrRequest *r);
/* Begin a member write and recheck the session under the write lock.
 * Returns zero on success, otherwise an HTTP status (no transaction remains). */
int cr_begin_member_write(CrRequest *r);
int cr_auth_route(CrRequest *r, const char *path, const char *method);
/* Per-member attempt admission; responds on rejection, returns 0 on admission. */
int cr_run_upload_admit(CrRequest *r);
int cr_run_route(CrRequest *r, const char *path, const char *method);
cJSON *cr_member_json(sqlite3_stmt *stmt);
int cr_query_range(CrRequest *r, int64_t *from, int64_t *to);
int cr_query_number(CrRequest *r, const char *name, int default_value, int maximum);
int cr_is_admin(CrRequest *r);
int cr_begin_admin_write(CrRequest *r);
int cr_admin_auth_route(CrRequest *r, const char *path, const char *method);
int cr_create_admin(const char *path, const char *username);
int cr_reset_admin_password(const char *path, const char *username);
int cr_verification_route(CrRequest *r, const char *path, const char *method);
int cr_verification_upload_path(const char *path);
#endif

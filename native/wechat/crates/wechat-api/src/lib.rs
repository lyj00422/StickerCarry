//! The embedded QQ-WX account, sticker and upload API, adapted from agent-wechat.
mod media;
mod stickers;

use anyhow::Result;
use axum::{
    extract::{DefaultBodyLimit, Path, Query, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::sync::Arc;
use wechat_core::{Core, LoginRequest};

#[derive(Clone)]
struct App {
    core: Arc<Core>,
}

pub fn router(core: Arc<Core>) -> Router {
    Router::new()
        .route("/v1/accounts/{a}", get(account))
        .route("/v1/accounts/{a}/login-attempts", post(login))
        .route(
            "/v1/accounts/{a}/login-attempts/{id}",
            get(operation).delete(cancel_login),
        )
        .route("/v1/accounts/{a}/login-attempts/{id}/qr", get(qr))
        .route("/v1/accounts/{a}/auth/logout-local", post(local_logout))
        .layer(DefaultBodyLimit::max(128 * 1024))
        .merge(media::routes())
        .merge(stickers::routes())
        .with_state(App { core })
}

#[derive(Debug)]
struct ApiError(StatusCode, &'static str);
type ApiResult<T> = std::result::Result<T, ApiError>;
impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"error":{"code":self.1}}))).into_response()
    }
}
impl From<anyhow::Error> for ApiError {
    fn from(error: anyhow::Error) -> Self {
        let message = error.to_string();
        for (code, status) in [
            ("stale_contact_request", StatusCode::PRECONDITION_FAILED),
            ("stale_contact_privacy", StatusCode::PRECONDITION_FAILED),
            ("contact_privacy_unresolved", StatusCode::CONFLICT),
            ("contact_privacy_pending", StatusCode::CONFLICT),
            ("contact_flags_unresolved", StatusCode::CONFLICT),
            ("stale_recipient_reference", StatusCode::CONFLICT),
            ("contact_request_not_actionable", StatusCode::CONFLICT),
            ("invalid_contact_input", StatusCode::BAD_REQUEST),
            ("one_contact_change_per_request", StatusCode::BAD_REQUEST),
            ("no_contact_change", StatusCode::BAD_REQUEST),
            ("contact_snapshot_incomplete", StatusCode::CONFLICT),
            ("contact_identity_mismatch", StatusCode::CONFLICT),
            ("invalid_contact_snapshot", StatusCode::CONFLICT),
            ("contact_discovery_rejected", StatusCode::BAD_GATEWAY),
            ("invalid_recipient_reference", StatusCode::BAD_REQUEST),
            ("invalid_contact_request_id", StatusCode::BAD_REQUEST),
            ("invalid_contact_idempotency_key", StatusCode::BAD_REQUEST),
            ("sticker_preparation_not_found", StatusCode::NOT_FOUND),
            ("custom_sticker_not_found", StatusCode::NOT_FOUND),
            ("sticker_revision_mismatch", StatusCode::PRECONDITION_FAILED),
            ("invalid_sticker_id", StatusCode::BAD_REQUEST),
            ("invalid_sticker_pack_id", StatusCode::BAD_REQUEST),
            ("invalid_language", StatusCode::BAD_REQUEST),
            ("invalid_sticker_placement", StatusCode::BAD_REQUEST),
            ("sticker_preparation_not_available", StatusCode::CONFLICT),
            ("sticker_source_message_mismatch", StatusCode::BAD_REQUEST),
            ("invalid_sticker_source", StatusCode::BAD_REQUEST),
            ("sticker_preparation_expired", StatusCode::GONE),
            ("sticker_source_size_limit", StatusCode::PAYLOAD_TOO_LARGE),
            ("source_size_limit", StatusCode::PAYLOAD_TOO_LARGE),
            ("upload_in_use", StatusCode::CONFLICT),
            ("sticker_trim_invalid", StatusCode::BAD_REQUEST),
            ("invalid_sticker_download", StatusCode::BAD_REQUEST),
            ("sticker_pack_not_added", StatusCode::CONFLICT),
            ("sticker_source_unavailable", StatusCode::CONFLICT),
            (
                "unsupported_sticker_send_format",
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
            ),
            ("sticker_pack_detail_rejected", StatusCode::BAD_GATEWAY),
        ] {
            if message == code {
                return Self(status, code);
            }
        }
        if message == "mention_all_forbidden" {
            return Self(StatusCode::FORBIDDEN, "mention_all_forbidden");
        }
        if message == "unsupported_simulator_operation" {
            return Self(
                StatusCode::NOT_IMPLEMENTED,
                "unsupported_simulator_operation",
            );
        }
        for code in [
            "invalid_auto_download_limit",
            "invalid_group_identity",
            "invalid_group_text",
            "invalid_group_members",
            "invalid_group_idempotency_key",
            "invalid_quote_reference",
            "invalid_quote_request",
            "invalid_mentions",
            "invalid_mention_text",
            "mentions_require_group",
            "unsupported_quote_type",
        ] {
            if message == code {
                return Self(StatusCode::BAD_REQUEST, code);
            }
        }
        for code in [
            "ordinary_group_required",
            "ordinary_contact_required",
            "ordinary_thread_required",
            "thread_session_unavailable",
            "thread_pinning_unavailable",
            "contact_snapshot_unavailable",
            "group_contact_unavailable",
            "group_state_incomplete",
            "quote_target_mismatch",
            "quote_target_ambiguous",
            "quote_content_unavailable",
            "quote_sender_unavailable",
            "mention_member_unavailable",
            "mention_group_membership_unavailable",
            "mention_all_permission_unavailable",
        ] {
            if message == code {
                return Self(StatusCode::CONFLICT, code);
            }
        }
        if message == "quote_target_unavailable" {
            return Self(StatusCode::NOT_FOUND, "quote_target_unavailable");
        }
        // Remote message metadata failures are media errors. Never diagnose
        // these as a local profile/schema mismatch through the broad fallback.
        for code in [
            "unsupported_application_media",
            "unsupported_attachment_encryption",
            "unsupported_attachment_transport",
            "media_metadata_invalid",
            "media_metadata_limit",
            "media_metadata_unavailable",
            "media_key_missing",
            "sticker_metadata_invalid",
            "sticker_source_not_allowed",
            "tp_media_source_not_allowed",
        ] {
            if error.chain().any(|cause| cause.to_string() == code) {
                return Self(StatusCode::CONFLICT, code);
            }
        }
        // Admission attaches a stable public code while retaining its typed
        // profile cause. Prefer that code over the general profile fallback.
        for code in [
            "account_database_password_mismatch",
            "profile_database_unavailable",
            "profile_changed_during_login",
            "profile_resource_limit",
            "profile_keys_unavailable",
        ] {
            if message == code {
                return Self(StatusCode::CONFLICT, code);
            }
        }
        for code in ["profile_cipher_unavailable", "profile_io_failed"] {
            if message == code {
                return Self(StatusCode::SERVICE_UNAVAILABLE, code);
            }
        }
        if let Some(profile) = error.downcast_ref::<wechat_profile::ProfileError>() {
            use wechat_profile::ProfileError::*;
            return match profile {
                NotCached => Self(StatusCode::NOT_FOUND, "media_not_cached"),
                CursorExpired => Self(StatusCode::CONFLICT, "cursor_expired"),
                ImageQualityUnavailable => Self(StatusCode::CONFLICT, "image_quality_unavailable"),
                InvalidQuery | InvalidCursor => Self(StatusCode::BAD_REQUEST, "invalid_request"),
                _ => Self(StatusCode::CONFLICT, "profile_unavailable"),
            };
        }
        for code in [
            "official_profile_not_found",
            "official_profile_ambiguous",
            "official_profile_in_use",
            "official_profile_overlaps_store",
            "official_profile_inventory_limit",
            "account_profile_mismatch",
            "profile_database_password_required",
        ] {
            if message == code {
                return Self(StatusCode::CONFLICT, code);
            }
        }
        if message == "official_profile_path_must_be_absolute" {
            return Self(
                StatusCode::BAD_REQUEST,
                "official_profile_path_must_be_absolute",
            );
        }
        for (needle, status, code) in [
            (
                "media_identity_unavailable",
                StatusCode::CONFLICT,
                "media_identity_unavailable",
            ),
            (
                "media_source_changed",
                StatusCode::CONFLICT,
                "media_source_changed",
            ),
            ("message_recalled", StatusCode::GONE, "message_recalled"),
            (
                "recall_identity_mismatch",
                StatusCode::CONFLICT,
                "recall_identity_mismatch",
            ),
            (
                "invalid_recall_server_id",
                StatusCode::BAD_REQUEST,
                "invalid_recall_server_id",
            ),
            (
                "operation_cannot_cancel",
                StatusCode::CONFLICT,
                "operation_cannot_cancel",
            ),
            (
                "recall_target_changed",
                StatusCode::CONFLICT,
                "recall_target_changed",
            ),
            (
                "recall_target_unavailable",
                StatusCode::CONFLICT,
                "recall_target_unavailable",
            ),
            (
                "invalid_recall_request",
                StatusCode::BAD_REQUEST,
                "invalid_recall_request",
            ),
            (
                "unsupported_media_variant",
                StatusCode::CONFLICT,
                "media_variant_unavailable",
            ),
            (
                "media_asset_not_found",
                StatusCode::NOT_FOUND,
                "media_asset_not_found",
            ),
            (
                "media_not_cached",
                StatusCode::NOT_FOUND,
                "media_not_cached",
            ),
            (
                "media_preview_unavailable",
                StatusCode::NOT_FOUND,
                "media_preview_unavailable",
            ),
            (
                "media_not_available",
                StatusCode::CONFLICT,
                "media_not_available",
            ),
            (
                "media_encoder_unavailable",
                StatusCode::SERVICE_UNAVAILABLE,
                "media_encoder_unavailable",
            ),
            (
                "media_metadata_unavailable",
                StatusCode::CONFLICT,
                "media_metadata_unavailable",
            ),
            (
                "unsupported_media",
                StatusCode::CONFLICT,
                "unsupported_media",
            ),
            (
                "account_alias_conflict",
                StatusCode::CONFLICT,
                "account_alias_conflict",
            ),
            (
                "account_identity_mismatch",
                StatusCode::CONFLICT,
                "account_identity_mismatch",
            ),
            (
                "account_database_password_mismatch",
                StatusCode::CONFLICT,
                "account_database_password_mismatch",
            ),
            (
                "account_device_mismatch",
                StatusCode::CONFLICT,
                "account_device_mismatch",
            ),
            (
                "profile_identity_unavailable",
                StatusCode::CONFLICT,
                "profile_identity_unavailable",
            ),
            (
                "pagination_cursor_expired",
                StatusCode::CONFLICT,
                "pagination_cursor_expired",
            ),
            ("invalid_cursor", StatusCode::BAD_REQUEST, "invalid_cursor"),
            (
                "pagination_capacity_exceeded",
                StatusCode::SERVICE_UNAVAILABLE,
                "pagination_capacity_exceeded",
            ),
            (
                "account not found",
                StatusCode::NOT_FOUND,
                "account_not_found",
            ),
            ("no rows", StatusCode::NOT_FOUND, "not_found"),
            (
                "account_sign_out_required",
                StatusCode::CONFLICT,
                "account_sign_out_required",
            ),
            ("auth_required", StatusCode::CONFLICT, "auth_required"),
            (
                "profile_keys_missing",
                StatusCode::CONFLICT,
                "profile_keys_missing",
            ),
            (
                "idempotency_conflict",
                StatusCode::CONFLICT,
                "idempotency_conflict",
            ),
            (
                "idempotency_key_expired",
                StatusCode::CONFLICT,
                "idempotency_key_expired",
            ),
            ("operation_expired", StatusCode::GONE, "operation_expired"),
            (
                "read_state_conflict",
                StatusCode::CONFLICT,
                "read_state_conflict",
            ),
            (
                "event_cursor_expired",
                StatusCode::GONE,
                "event_cursor_expired",
            ),
            (
                "operation_in_progress",
                StatusCode::CONFLICT,
                "operation_in_progress",
            ),
            (
                "login_challenge_unavailable",
                StatusCode::NOT_FOUND,
                "login_challenge_unavailable",
            ),
            (
                "media_job_not_retryable",
                StatusCode::CONFLICT,
                "media_job_not_retryable",
            ),
            (
                "media_queue_full",
                StatusCode::SERVICE_UNAVAILABLE,
                "media_queue_full",
            ),
            ("voice_cancelled", StatusCode::GONE, "voice_cancelled"),
            ("media_cancelled", StatusCode::GONE, "media_cancelled"),
            ("unsupported", StatusCode::CONFLICT, "unsupported_profile"),
            ("not supported", StatusCode::CONFLICT, "unsupported_profile"),
            ("invalid", StatusCode::BAD_REQUEST, "invalid_request"),
        ] {
            if message.to_lowercase().contains(needle) {
                return Self(status, code);
            }
        }
        Self(StatusCode::INTERNAL_SERVER_ERROR, "operation_failed")
    }
}

async fn work<T: Send + 'static>(f: impl FnOnce() -> Result<T> + Send + 'static) -> ApiResult<T> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|_| ApiError(StatusCode::INTERNAL_SERVER_ERROR, "worker_failed"))?
        .map_err(Into::into)
}
fn timed_response(response: impl IntoResponse, timing: wechat_core::ReadTimings) -> Response {
    let mut response = response.into_response();
    response.headers_mut().insert(
        "server-timing",
        timing.server_timing().parse().expect("fixed timing header"),
    );
    response
}

async fn account(State(app): State<App>, Path(a): Path<String>) -> ApiResult<Json<Value>> {
    Ok(Json(app.core.account_status(&a)?))
}

async fn login(
    State(app): State<App>,
    Path(a): Path<String>,
    headers: HeaderMap,
    Json(input): Json<LoginRequest>,
) -> ApiResult<(StatusCode, Json<wechat_store::Operation>)> {
    let key = if headers.contains_key("idempotency-key") {
        Some(idempotency_key(&headers)?)
    } else {
        None
    };
    Ok((
        StatusCode::ACCEPTED,
        Json(app.core.login_keyed(&a, input, key).await?),
    ))
}

async fn operation(
    State(app): State<App>,
    Path((a, id)): Path<(String, String)>,
) -> ApiResult<Json<wechat_store::Operation>> {
    Ok(Json(app.core.store.operation(&a, &id)?))
}

async fn cancel_login(
    State(app): State<App>,
    Path((a, id)): Path<(String, String)>,
) -> ApiResult<Json<wechat_store::Operation>> {
    let operation = app.core.store.operation(&a, &id)?;
    if operation.kind != "login" {
        return Err(ApiError(StatusCode::NOT_FOUND, "operation_not_found"));
    }
    if operation.state == "awaiting_scan" {
        return Ok(Json(app.core.cancel_operation(&a, &id)?));
    }
    Ok(Json(operation))
}

async fn qr(
    State(app): State<App>,
    Path((a, id)): Path<(String, String)>,
    Query(q): Query<QrQuery>,
) -> ApiResult<Response> {
    if q.generation.is_some_and(|expected| {
        app.core
            .store
            .operation(&a, &id)
            .ok()
            .and_then(|op| op.result["qrGeneration"].as_u64())
            .is_none_or(|current| current != expected)
    }) {
        return Err(ApiError(StatusCode::CONFLICT, "login_challenge_superseded"));
    }
    Ok((
        [("content-type", "image/png"), ("cache-control", "no-store")],
        app.core.qr(&a, &id)?,
    )
        .into_response())
}
/// Options for fetching a login QR code.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct QrQuery {
    /// Only return the QR code if it is still this generation. A newer code
    /// fails with `login_challenge_superseded`.
    generation: Option<u64>,
}

async fn local_logout(State(app): State<App>, Path(a): Path<String>) -> ApiResult<Json<Value>> {
    app.core.logout_local(&a)?;
    Ok(Json(
        json!({"state":"logged_out","serverRevocation":"not_requested"}),
    ))
}

fn idempotency_key(headers: &HeaderMap) -> ApiResult<&str> {
    let key = headers
        .get("idempotency-key")
        .and_then(|v| v.to_str().ok())
        .ok_or(ApiError(
            StatusCode::BAD_REQUEST,
            "idempotency_key_required",
        ))?;
    if key.is_empty() || key.len() > 200 || !key.bytes().all(|b| b.is_ascii_graphic() || b == b' ')
    {
        return Err(ApiError(StatusCode::BAD_REQUEST, "invalid_idempotency_key"));
    }
    Ok(key)
}

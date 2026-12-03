//! Resource-oriented local sticker views and owned-media preparation.
use super::*;
use wechat_core::StickerPreparationRequest;

pub(super) fn routes() -> Router<App> {
    Router::new()
        .route("/v1/accounts/{a}/sticker-syncs", post(sync))
        .route("/v1/accounts/{a}/sticker-downloads", post(download))
        .route("/v1/accounts/{a}/sticker-preparations", post(prepare))
        .route(
            "/v1/accounts/{a}/sticker-preparations/{id}",
            get(preparation),
        )
        .route("/v1/accounts/{a}/custom-stickers", get(custom).post(add))
        .route(
            "/v1/accounts/{a}/custom-stickers/{id}",
            get(custom_item).patch(move_item).delete(remove),
        )
        .route(
            "/v1/accounts/{a}/custom-stickers/{id}/preview",
            get(preview),
        )
}

async fn preview(
    State(app): State<App>,
    Path((account, id)): Path<(String, String)>,
) -> ApiResult<Response> {
    let bytes = work(move || app.core.saved_sticker_preview_bytes(&account, &id)).await?;
    Ok(([(axum::http::header::CACHE_CONTROL, "no-store")], bytes).into_response())
}

async fn prepare(
    State(app): State<App>,
    Path(a): Path<String>,
    headers: HeaderMap,
    Json(input): Json<StickerPreparationRequest>,
) -> ApiResult<impl IntoResponse> {
    let key = idempotency_key(&headers)?.to_owned();
    let guard = app.core.lock_account(&a).await?;
    let job = work(move || {
        let _guard = guard;
        app.core.prepare_sticker(&a, &key, input)
    })
    .await?;
    let location = format!(
        "/v1/accounts/{}/sticker-preparations/{}",
        job.account_id, job.id
    );
    Ok((StatusCode::ACCEPTED, [("location", location)], Json(job)))
}
async fn preparation(
    State(app): State<App>,
    Path((a, id)): Path<(String, String)>,
) -> ApiResult<Json<wechat_core::MediaJob>> {
    Ok(Json(app.core.sticker_preparation(&a, &id)?))
}
async fn custom(State(app): State<App>, Path(a): Path<String>) -> ApiResult<impl IntoResponse> {
    let saved = app
        .core
        .read(&a.clone(), move |core| core.saved_stickers(&a))
        .await?;
    Ok(([("etag", format!("\"{}\"", saved.revision))], Json(saved)))
}
async fn custom_item(
    State(app): State<App>,
    Path((a, id)): Path<(String, String)>,
) -> ApiResult<Json<wechat_core::CustomSticker>> {
    // Indexing existing cache bytes writes operational media references, so
    // use the same account gate as the ordinary attachment-list endpoint.
    let guard = app.core.lock_account(&a).await?;
    let item = work(move || {
        let _guard = guard;
        app.core.custom_sticker(&a, &id)
    })
    .await?;
    Ok(Json(item))
}

fn collection_match(headers: &HeaderMap) -> ApiResult<String> {
    let value = headers
        .get("if-match")
        .ok_or(ApiError(
            StatusCode::PRECONDITION_REQUIRED,
            "sticker_revision_required",
        ))?
        .to_str()
        .map_err(|_| ApiError(StatusCode::BAD_REQUEST, "invalid_sticker_revision"))?;
    let revision = value
        .strip_prefix('"')
        .and_then(|s| s.strip_suffix('"'))
        .filter(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
        .ok_or(ApiError(
            StatusCode::BAD_REQUEST,
            "invalid_sticker_revision",
        ))?;
    Ok(revision.to_owned())
}
fn submitted_job(job: wechat_core::MediaJob) -> Response {
    let location = format!("/v1/accounts/{}/jobs/{}", job.account_id, job.id);
    (StatusCode::ACCEPTED, [("location", location)], Json(job)).into_response()
}
async fn add(
    State(app): State<App>,
    Path(a): Path<String>,
    headers: HeaderMap,
    Json(input): Json<wechat_core::AddCustomStickerRequest>,
) -> ApiResult<Response> {
    let key = idempotency_key(&headers)?.to_owned();
    let guard = app.core.lock_account(&a).await?;
    let job = work(move || {
        let _guard = guard;
        app.core.add_custom_sticker(&a, &key, input)
    })
    .await?;
    Ok(submitted_job(job))
}
async fn move_item(
    State(app): State<App>,
    Path((a, id)): Path<(String, String)>,
    headers: HeaderMap,
    Json(input): Json<wechat_core::MoveCustomStickerRequest>,
) -> ApiResult<Response> {
    let key = idempotency_key(&headers)?.to_owned();
    let revision = collection_match(&headers)?;
    let guard = app.core.lock_account(&a).await?;
    let core = app.core.clone();
    let account = a.clone();
    let result = work(move || {
        let _guard = guard;
        core.move_custom_sticker(&account, &key, &id, &revision, input)
    })
    .await;
    mutation_result(app, a, result).await
}
async fn remove(
    State(app): State<App>,
    Path((a, id)): Path<(String, String)>,
    headers: HeaderMap,
) -> ApiResult<Response> {
    let key = idempotency_key(&headers)?.to_owned();
    let revision = collection_match(&headers)?;
    let guard = app.core.lock_account(&a).await?;
    let core = app.core.clone();
    let account = a.clone();
    let result = work(move || {
        let _guard = guard;
        core.remove_custom_sticker(&account, &key, &id, &revision)
    })
    .await;
    mutation_result(app, a, result).await
}

async fn mutation_result(
    app: App,
    account: String,
    result: ApiResult<wechat_core::MediaJob>,
) -> ApiResult<Response> {
    match result {
        Ok(job) => Ok(submitted_job(job)),
        Err(ApiError(StatusCode::PRECONDITION_FAILED, _)) => {
            let saved = app
                .core
                .read(&account.clone(), move |core| core.saved_stickers(&account))
                .await?;
            Ok((StatusCode::PRECONDITION_FAILED, [("etag",format!("\"{}\"",saved.revision))],
                Json(json!({"error":{"code":"sticker_revision_mismatch", "currentRevision":saved.revision}}))).into_response())
        }
        Err(error) => Err(error),
    }
}

async fn sync(
    State(app): State<App>,
    Path(a): Path<String>,
    headers: HeaderMap,
    Json(input): Json<wechat_core::StickerSyncRequest>,
) -> ApiResult<Response> {
    let key = idempotency_key(&headers)?.to_owned();
    let guard = app.core.lock_account(&a).await?;
    let job = work(move || {
        let _guard = guard;
        app.core.sync_stickers(&a, &key, input.scope)
    })
    .await?;
    Ok(submitted_job(job))
}
async fn download(
    State(app): State<App>,
    Path(a): Path<String>,
    headers: HeaderMap,
    Json(input): Json<wechat_core::StickerDownloadRequest>,
) -> ApiResult<Response> {
    let key = idempotency_key(&headers)?.to_owned();
    let guard = app.core.lock_account(&a).await?;
    let job = work(move || {
        let _guard = guard;
        match (input.pack_id, input.sticker_id, input.asset_id) {
            (None, Some(item), None) => app.core.download_custom_sticker(&a, &key, &item),
            _ => anyhow::bail!("invalid_sticker_download"),
        }
    })
    .await?;
    Ok(submitted_job(job))
}

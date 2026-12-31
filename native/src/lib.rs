use std::path::Path;
use std::sync::Arc;

use axum::{
    body::{to_bytes, Body},
    http::Request,
    Router,
};
use pyo3::{exceptions::PyRuntimeError, prelude::*, types::PyBytes};
use tokio::runtime::Runtime;
use tower::ServiceExt;
use wechat_core::{Core, Store};

#[pyclass(module = "_qqwx_native")]
struct Backend {
    runtime: Option<Runtime>,
    core: Arc<Core>,
    router: Router,
}

fn error(code: &'static str) -> PyErr {
    PyRuntimeError::new_err(code)
}

// Only stable stages and numeric codes may cross the desktop boundary.
fn store_error(stage: &'static str, cause: anyhow::Error) -> PyErr {
    let message = cause.to_string();
    let stage = match message.as_str() {
        "cannot prepare storage directory" => "native_store_directory",
        "cannot resolve storage directory" => "native_store_path",
        "cannot open storage lock file" => "native_store_lock",
        "cannot create registry" => "native_registry_create",
        "cannot flush registry" => "native_registry_write",
        "database must be readable and writable; existing files preserved" => {
            "native_registry_access"
        }
        "database family must contain regular files"
        | "database family must be private and stable"
        | "database must be private and stable" => return error("native_registry_files"),
        "unsafe store path" => return error("native_store_unsafe"),
        "explicit store permissions" => return error("native_store_acl"),
        "unrecognized store" => return error("native_store_unknown"),
        text if text.starts_with("cannot validate ") => return error("native_store_validation"),
        text if text.starts_with("cannot open ") && text.contains("back up this file") => {
            return error("native_store_recovery")
        }
        "storage is already owned by another operation" => return error("native_store_busy"),
        "registry must be an owner-only regular file" => {
            return error("native_registry_permissions")
        }
        "unsupported registry schema version" => return error("native_registry_version"),
        "storage key must be an owner-only 32-byte file" => return error("native_key_invalid"),
        _ => stage,
    };
    if let Some(sql) = cause
        .downcast_ref::<rusqlite::Error>()
        .and_then(|e| e.sqlite_error())
    {
        return PyRuntimeError::new_err(format!("{stage}:sqlite_{}", sql.extended_code));
    }
    if let Some(io) = cause.downcast_ref::<std::io::Error>() {
        if let Some(code) = io.raw_os_error() {
            return PyRuntimeError::new_err(format!("{stage}:os_{code}"));
        }
        if stage == "native_store_error" && io.kind() == std::io::ErrorKind::PermissionDenied {
            return error("native_store_permissions");
        }
    }
    error(stage)
}

#[cfg(windows)]
fn prepare_default_store(root: &Path) -> anyhow::Result<()> {
    let Some(local) = std::env::var_os("LOCALAPPDATA") else {
        return Ok(());
    };
    let parent = Path::new(&local).join("QQ-WX-Bridge");
    if root != parent.join("wechat-embedded") {
        return Ok(());
    }
    for directory in [&parent as &Path, root] {
        let meta = match std::fs::symlink_metadata(directory) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
            result => result?,
        };
        anyhow::ensure!(
            meta.is_dir() && !wechat_platform::is_link(&meta),
            "unsafe store path"
        );
    }
    if wechat_platform::private_path(root)? {
        return Ok(());
    }
    // SetSecurityInfo can propagate inherited permissions. Only repair an empty
    // directory or a recognized app store, never an arbitrary data directory.
    // A first launch can stop after acquiring the lease, before creating SQLite.
    // Keep the file in place: Store::open still has to take the exclusive lock.
    let registry = root.join("registry.sqlite");
    if registry.is_file() {
        anyhow::ensure!(
            wechat_platform::owned_path(&registry)?,
            "unrecognized store"
        );
    } else {
        for entry in std::fs::read_dir(root)? {
            let entry = entry?;
            anyhow::ensure!(
                entry.file_name() == "owner.lock"
                    && entry.file_type()?.is_file()
                    && entry.metadata()?.len() == 0
                    && wechat_platform::owned_path(&entry.path())?,
                "unrecognized store"
            );
        }
    }
    anyhow::ensure!(
        wechat_platform::protect_inherited_directory(root)?,
        "explicit store permissions"
    );
    Ok(())
}

#[pymethods]
impl Backend {
    #[new]
    fn new(py: Python<'_>, data_dir: String, account: String) -> PyResult<Self> {
        py.detach(move || {
            let runtime = tokio::runtime::Builder::new_multi_thread()
                .worker_threads(2)
                .enable_all()
                .build()
                .map_err(|_| error("native_runtime_error"))?;
            let (core, router) = runtime.block_on(async {
                #[cfg(windows)]
                prepare_default_store(Path::new(&data_dir))
                    .map_err(|e| store_error("native_store_repair", e))?;
                let store = Arc::new(
                    Store::open(Path::new(&data_dir))
                        .map_err(|e| store_error("native_store_error", e))?,
                );
                let core = Core::new(store.clone(), None)
                    .map_err(|e| store_error("native_core_error", e))?;
                if !store
                    .accounts()
                    .map_err(|e| store_error("native_accounts_error", e))?
                    .iter()
                    .any(|existing| existing.id == account)
                {
                    core.create_account(&account)
                        .map_err(|e| store_error("native_account_error", e))?;
                }
                core.start_workers()
                    .map_err(|_| error("native_runtime_error"))?;
                let router = wechat_api::router(core.clone());
                Ok::<_, PyErr>((core, router))
            })?;
            Ok(Self {
                runtime: Some(runtime),
                core,
                router,
            })
        })
    }

    #[pyo3(signature = (method, path, body, mime, key, limit, if_match=None))]
    #[allow(clippy::too_many_arguments)]
    fn request<'py>(
        &self,
        py: Python<'py>,
        method: String,
        path: String,
        body: Vec<u8>,
        mime: Option<String>,
        key: Option<String>,
        limit: usize,
        if_match: Option<String>,
    ) -> PyResult<(u16, Bound<'py, PyBytes>)> {
        let (status, data) = py.detach(move || {
            let mut request = Request::builder().method(method.as_str()).uri(path);
            if let Some(mime) = mime {
                request = request.header("Content-Type", mime);
            }
            if let Some(key) = key {
                request = request.header("Idempotency-Key", key);
            }
            if let Some(if_match) = if_match {
                request = request.header("If-Match", if_match);
            }
            let request = request
                .body(Body::from(body))
                .map_err(|_| error("invalid_native_request"))?;
            self.runtime
                .as_ref()
                .expect("runtime owned by backend")
                .block_on(async {
                    let response = self
                        .router
                        .clone()
                        .oneshot(request)
                        .await
                        .map_err(|_| error("native_request_failed"))?;
                    let status = response.status().as_u16();
                    if !(200..300).contains(&status) {
                        let body = to_bytes(response.into_body(), 4096)
                            .await
                            .unwrap_or_default();
                        return Ok((status, body));
                    }
                    let body = to_bytes(response.into_body(), limit)
                        .await
                        .map_err(|_| error("media_size_limit"))?;
                    Ok::<_, PyErr>((status, body))
                })
        })?;
        Ok((status, PyBytes::new(py, &data)))
    }
}

impl Drop for Backend {
    fn drop(&mut self) {
        if let Some(runtime) = self.runtime.take() {
            runtime.block_on(self.core.shutdown_gracefully());
            runtime.shutdown_timeout(std::time::Duration::from_secs(2));
        }
    }
}

#[pymodule]
fn _qqwx_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<Backend>()
}

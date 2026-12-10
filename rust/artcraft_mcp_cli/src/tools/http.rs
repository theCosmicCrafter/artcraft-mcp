use anyhow::{anyhow, Result};
use serde::Serialize;
use serde_json::Value;

use crate::client::ArtCraftClient;

const DEFAULT_JSON_TIMEOUT_MS: u64 = 30_000;
const DEFAULT_UPLOAD_TIMEOUT_MS: u64 = 600_000;
const DEFAULT_DOWNLOAD_TIMEOUT_MS: u64 = 600_000;
const MAX_CONNECT_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(10);

fn configured_timeout(env_name: &str, default_ms: u64) -> std::time::Duration {
    let milliseconds = std::env::var(env_name)
        .ok()
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|value| *value > 0)
        .unwrap_or(default_ms);
    std::time::Duration::from_millis(milliseconds)
}

fn client_with_timeout(total_timeout: std::time::Duration) -> Result<reqwest::Client> {
    Ok(reqwest::Client::builder()
        .connect_timeout(total_timeout.min(MAX_CONNECT_TIMEOUT))
        .timeout(total_timeout)
        .build()?)
}

pub(crate) fn json_http_client() -> Result<reqwest::Client> {
    client_with_timeout(configured_timeout(
        "ARTCRAFT_HTTP_TIMEOUT_MS",
        DEFAULT_JSON_TIMEOUT_MS,
    ))
}

pub(crate) fn upload_http_client() -> Result<reqwest::Client> {
    client_with_timeout(configured_timeout(
        "ARTCRAFT_HTTP_UPLOAD_TIMEOUT_MS",
        DEFAULT_UPLOAD_TIMEOUT_MS,
    ))
}

pub(crate) fn download_http_client() -> Result<reqwest::Client> {
    client_with_timeout(configured_timeout(
        "ARTCRAFT_HTTP_DOWNLOAD_TIMEOUT_MS",
        DEFAULT_DOWNLOAD_TIMEOUT_MS,
    ))
}

fn send_error(error: reqwest::Error) -> anyhow::Error {
    if error.is_timeout() {
        anyhow!("upstream HTTP request timed out: {}", error)
    } else {
        error.into()
    }
}

async fn json_response(response: reqwest::Response) -> Result<Value> {
    let status = response.status();
    let body = response.text().await.unwrap_or_default();
    if !status.is_success() {
        let truncated: String = body.chars().take(500).collect();
        return Err(anyhow!("HTTP error: {} {}", status, truncated.trim()));
    }
    if body.trim().is_empty() {
        return Ok(Value::Null);
    }
    Ok(serde_json::from_str(&body)?)
}

pub async fn raw_json_get(url: &str, client: &ArtCraftClient) -> Result<Value> {
    let request = json_http_client()?.get(url).header("Accept", "application/json");
    let response = client.apply_auth(request).send().await.map_err(send_error)?;
    json_response(response).await
}

/// Fetch a public JSON endpoint without attaching ArtCraft credentials.
pub(crate) async fn public_json_get(url: &str, user_agent: &str) -> Result<Value> {
    let request = json_http_client()?
        .get(url)
        .header("Accept", "application/json")
        .header("User-Agent", user_agent);
    let response = request.send().await.map_err(send_error)?;
    json_response(response).await
}

pub async fn raw_json_post(url: &str, body: Value, client: &ArtCraftClient) -> Result<Value> {
    let request = json_http_client()?
        .post(url)
        .header("Content-Type", "application/json")
        .header("Accept", "application/json")
        .json(&body);
    let response = client.apply_auth(request).send().await.map_err(send_error)?;
    json_response(response).await
}

fn delete_retry_delay() -> std::time::Duration {
    let milliseconds = std::env::var("ARTCRAFT_HTTP_DELETE_RETRY_DELAY_MS")
        .ok()
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|value| *value > 0)
        .unwrap_or(5_000);
    std::time::Duration::from_millis(milliseconds)
}

pub async fn raw_json_delete(url: &str, body: Value, client: &ArtCraftClient) -> Result<Value> {
    // HTTP DELETE is idempotent by contract. The hosted upstream occasionally
    // drops requests while rate-limiting or draining media workers, so retry
    // only transport timeouts; explicit upstream statuses still surface once.
    for attempt in 0..3 {
        let request = json_http_client()?
            .delete(url)
            .header("Content-Type", "application/json")
            .header("Accept", "application/json")
            .json(&body);
        match client.apply_auth(request).send().await {
            Ok(response) => return json_response(response).await,
            Err(error) => {
                let is_timeout = error.is_timeout();
                let error = send_error(error);
                if !is_timeout || attempt == 2 {
                    return Err(error);
                }
                tokio::time::sleep(delete_retry_delay() * (attempt + 1)).await;
            }
        }
    }
    unreachable!("delete retry loop always returns")
}

pub async fn raw_json_put(url: &str, body: Value, client: &ArtCraftClient) -> Result<Value> {
    let request = json_http_client()?
        .put(url)
        .header("Content-Type", "application/json")
        .header("Accept", "application/json")
        .json(&body);
    let response = client.apply_auth(request).send().await.map_err(send_error)?;
    json_response(response).await
}

pub async fn raw_delete(url: &str, client: &ArtCraftClient) -> Result<Value> {
    for attempt in 0..3 {
        let request = json_http_client()?
            .delete(url)
            .header("Accept", "application/json");
        match client.apply_auth(request).send().await {
            Ok(response) => return json_response(response).await,
            Err(error) => {
                let is_timeout = error.is_timeout();
                let error = send_error(error);
                if !is_timeout || attempt == 2 {
                    return Err(error);
                }
                tokio::time::sleep(delete_retry_delay() * (attempt + 1)).await;
            }
        }
    }
    unreachable!("delete retry loop always returns")
}

/// Typed JSON POST used for upstream `artcraft_api_defs` request types while
/// retaining control of the auth header (the upstream generated client helper
/// is still cookie-only).
pub async fn typed_json_post<Req: Serialize>(
    route_path: &str,
    body: Req,
    client: &ArtCraftClient,
) -> Result<Value> {
    let url = client.absolute_url(route_path);
    let request = json_http_client()?
        .post(url)
        .header("Content-Type", "application/json")
        .header("Accept", "application/json")
        .json(&body);
    let response = client.apply_auth(request).send().await.map_err(send_error)?;
    json_response(response).await
}

pub async fn raw_multipart_post(
    url: &str,
    file_path: &str,
    text_fields: &[(&str, String)],
    client: &ArtCraftClient,
) -> Result<Value> {
    raw_multipart_post_named_file(url, file_path, "file", text_fields, client).await
}

pub async fn raw_multipart_post_named_file(
    url: &str,
    file_path: &str,
    file_field_name: &str,
    text_fields: &[(&str, String)],
    client: &ArtCraftClient,
) -> Result<Value> {
    let file = tokio::fs::File::open(file_path).await?;
    let length = file.metadata().await?.len();
    let filename = std::path::Path::new(file_path)
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("upload.bin")
        .to_string();

    let mut form = reqwest::multipart::Form::new();
    for (name, value) in text_fields {
        form = form.text((*name).to_string(), value.clone());
    }
    form = form.part(
        file_field_name.to_string(),
        reqwest::multipart::Part::stream_with_length(file, length).file_name(filename),
    );

    let request = upload_http_client()?
        .post(url)
        .header("Accept", "application/json")
        .multipart(form);
    let response = client.apply_auth(request).send().await.map_err(send_error)?;
    json_response(response).await
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use tokio::net::TcpListener;

    use super::*;

    static ENV_LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

    #[tokio::test]
    async fn delete_requests_retry_timeout_and_eventually_succeed() {
        let _env_guard = ENV_LOCK.lock().await;
        std::env::set_var("ARTCRAFT_HTTP_TIMEOUT_MS", "75");
        std::env::set_var("ARTCRAFT_HTTP_DELETE_RETRY_DELAY_MS", "1");
        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .expect("bind retry test server");
        let address = listener.local_addr().expect("local address");
        let server = tokio::spawn(async move {
            let (_first, _) = listener.accept().await.expect("accept hanging connection");
            tokio::time::sleep(Duration::from_millis(120)).await;
            let (mut second, _) = listener.accept().await.expect("accept retry connection");
            use tokio::io::{AsyncReadExt, AsyncWriteExt};
            let mut request_bytes = [0_u8; 2048];
            let _ = second.read(&mut request_bytes).await;
            second
                .write_all(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\nconnection: close\r\n\r\n{}")
                .await
                .expect("write retry response");
        });
        let client = ArtCraftClient::new(None);
        let url = format!("http://{}/delete-eventually", address);

        let outcome = raw_json_delete(&url, serde_json::json!({"set_delete": true}), &client).await;

        assert!(outcome.is_ok(), "idempotent delete should retry a transient timeout: {outcome:?}");
        server.abort();
        std::env::remove_var("ARTCRAFT_HTTP_TIMEOUT_MS");
        std::env::remove_var("ARTCRAFT_HTTP_DELETE_RETRY_DELAY_MS");
    }

    #[tokio::test]
    async fn json_requests_do_not_hang_when_upstream_never_responds() {
        let _env_guard = ENV_LOCK.lock().await;
        std::env::set_var("ARTCRAFT_HTTP_TIMEOUT_MS", "100");
        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .expect("bind hanging test server");
        let address = listener.local_addr().expect("local address");
        let hanging_server = tokio::spawn(async move {
            let (_socket, _) = listener.accept().await.expect("accept connection");
            tokio::time::sleep(Duration::from_secs(30)).await;
        });
        let client = ArtCraftClient::new(None);
        let url = format!("http://{}/never-responds", address);

        let outcome = tokio::time::timeout(
            Duration::from_millis(500),
            raw_json_get(&url, &client),
        )
        .await
        .expect("request must honor its configured timeout");

        let error = outcome.expect_err("a non-responsive upstream must fail explicitly");
        assert!(
            error.to_string().contains("timed out") || error.to_string().contains("timeout"),
            "expected timeout error, got: {}",
            error
        );
        hanging_server.abort();
        std::env::remove_var("ARTCRAFT_HTTP_TIMEOUT_MS");
    }
}

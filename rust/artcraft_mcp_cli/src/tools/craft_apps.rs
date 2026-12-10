use std::sync::OnceLock;
use std::time::{Duration, Instant};

use anyhow::{anyhow, Result};
use chrono::{SecondsFormat, Utc};
use serde_json::{json, Map, Value};
use tokio::sync::Mutex;
use tokio::task::JoinSet;

use crate::client::ArtCraftClient;
use crate::tools::http::{public_json_get, raw_json_get};
use crate::types::{Tool, ToolContent};

const GITHUB_CACHE_TTL: Duration = Duration::from_secs(30 * 60);
const GITHUB_USER_AGENT: &str = "artcraft-mcp/2.0";

/// `(app key, display name, GitHub repo)` matching the upstream release
/// polling defaults. The direct fallback is used only when the backend cache
/// endpoint is unavailable.
const CRAFT_APPS: &[(&str, &str, &str)] = &[
    ("photocraft", "PhotoCraft", "storytold/photocraft"),
    ("vectorcraft", "VectorCraft", "storytold/vectorcraft"),
    ("filmcraft", "FilmCraft", "storytold/filmcraft"),
    ("lightcraft", "LightCraft", "storytold/lightcraft"),
    ("pdfcraft", "PdfCraft", "storytold/pdfcraft"),
    ("effectcraft", "EffectCraft", "storytold/effectcraft"),
    ("designcraft", "DesignCraft", "storytold/designcraft"),
    ("wordcraft", "WordCraft", "storytold/wordcraft"),
    ("deckcraft", "DeckCraft", "storytold/deckcraft"),
    ("gridcraft", "GridCraft", "storytold/gridcraft"),
    ("craft-anything", "Craft Anything", "storytold/craft-anything"),
    ("cadcraft", "CADCraft", "storytold/cadcraft"),
    ("soundcraft", "SoundCraft", "storytold/soundcraft"),
    ("figcraft", "FigCraft", "storytold/figcraft"),
    ("texturecraft", "TextureCraft", "storytold/texturecraft"),
    ("materialcraft", "MaterialCraft", "storytold/materialcraft"),
    ("artcraft-launcher", "ArtCraft Launcher", "storytold/craft-launcher"),
];

type GithubReleaseCache = Mutex<Option<(Instant, Value)>>;
static GITHUB_RELEASE_CACHE: OnceLock<GithubReleaseCache> = OnceLock::new();

pub fn tools() -> Vec<Tool> {
    vec![Tool {
        name: "artcraft_get_craft_apps_release_info".into(),
        description: "Get the latest Craft app release information from the public ArtCraft backend cache, with a direct public-GitHub fallback if that cache endpoint is unavailable: app versions, release assets, repository/app renames, and launcher notices. Public and free.".into(),
        input_schema: Some(json!({"type":"object","properties":{}})),
    }]
}

pub async fn get_craft_apps_release_info(
    _arguments: Value,
    client: &ArtCraftClient,
) -> Result<Vec<ToolContent>> {
    let response = match raw_json_get(&client.absolute_url("/v1/craft_apps/release_info"), client).await {
        Ok(response) => response,
        Err(upstream_error) => match github_fallback_release_info().await {
            Ok(mut fallback) => {
                fallback["_upstream_error"] = json!(upstream_error.to_string());
                fallback
            }
            Err(fallback_error) => {
                return Err(anyhow!(
                    "{}; direct GitHub release fallback also failed: {}",
                    upstream_error,
                    fallback_error
                ))
            }
        },
    };
    let empty = Vec::new();
    let apps = response
        .pointer("/release_info/apps")
        .and_then(|v| v.as_object());
    let mut lines = Vec::new();
    if let Some(apps) = apps {
        for (key, app) in apps {
            let name = app.get("name").and_then(|v| v.as_str()).unwrap_or(key);
            let version = app
                .pointer("/latest_release/version")
                .and_then(|v| v.as_str())
                .unwrap_or("no release fetched");
            let tag = app
                .pointer("/latest_release/tag")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let published = app
                .pointer("/latest_release/published_at")
                .and_then(|v| v.as_str())
                .unwrap_or("unknown date");
            let assets = app
                .pointer("/latest_release/assets")
                .and_then(|v| v.as_array())
                .unwrap_or(&empty)
                .len();
            lines.push(format!(
                "  - {} ({}): {} {} — published {}, {} assets",
                name, key, version, tag, published, assets
            ));
        }
    }
    lines.sort();
    let fetched = response
        .pointer("/release_info/last_fetched")
        .and_then(|v| v.as_str())
        .unwrap_or("not fully fetched yet");
    let source = response
        .get("fetch_source")
        .and_then(|v| v.as_str())
        .unwrap_or("ArtCraft backend cache");
    let mut text = if lines.is_empty() {
        format!(
            "No Craft app release entries are currently available from {}. Cache last fully fetched: {}",
            source,
            fetched
        )
    } else {
        format!(
            "Craft app release info ({}; cache last fully fetched: {}):\n{}",
            source,
            fetched,
            lines.join("\n")
        )
    };
    if let Some(upstream_error) = response.get("_upstream_error").and_then(|v| v.as_str()) {
        text.push_str(&format!("\nBackend cache endpoint error that triggered fallback: {}", upstream_error));
    }
    if let Some(warnings) = response.get("_fetch_warnings").and_then(|v| v.as_array()) {
        if !warnings.is_empty() {
            text.push_str(&format!("\nPartial fallback warnings: {}", warnings.iter().filter_map(|v| v.as_str()).collect::<Vec<_>>().join("; ")));
        }
    }
    Ok(vec![ToolContent {
        content_type: "text".into(),
        text,
    }])
}

async fn github_fallback_release_info() -> Result<Value> {
    let cache = GITHUB_RELEASE_CACHE.get_or_init(|| Mutex::new(None));
    let mut guard = cache.lock().await;
    if let Some((fetched_at, cached)) = guard.as_ref() {
        if fetched_at.elapsed() < GITHUB_CACHE_TTL {
            return Ok(cached.clone());
        }
    }

    let fetched = fetch_github_release_info().await?;
    *guard = Some((Instant::now(), fetched.clone()));
    Ok(fetched)
}

async fn fetch_github_release_info() -> Result<Value> {
    let fetched_at = Utc::now().to_rfc3339_opts(SecondsFormat::Secs, true);
    let mut join_set = JoinSet::new();
    for &(key, name, repo) in CRAFT_APPS {
        let fetched_at = fetched_at.clone();
        join_set.spawn(async move {
            let url = format!("https://api.github.com/repos/{}/releases/latest", repo);
            let release = public_json_get(&url, GITHUB_USER_AGENT).await?;
            Ok::<(String, Value), anyhow::Error>((
                key.to_string(),
                craft_app_release_from_github(name, repo, &release, &fetched_at),
            ))
        });
    }

    let mut apps = Map::new();
    let mut warnings = Vec::new();
    while let Some(joined) = join_set.join_next().await {
        match joined {
            Ok(Ok((key, app))) => {
                apps.insert(key, app);
            }
            Ok(Err(error)) => warnings.push(error.to_string()),
            Err(error) => warnings.push(format!("release fetch task failed: {}", error)),
        }
    }

    if apps.is_empty() {
        return Err(anyhow!(
            "every GitHub release lookup failed: {}",
            warnings.join("; ")
        ));
    }

    let mut response = json!({
        "success": true,
        "fetch_source": "direct public GitHub fallback",
        "release_info": {
            "apps": Value::Object(apps),
            "last_fetched": fetched_at,
        },
        "app_renames": [],
        "repo_renames": [],
        "important_notices": {
            "announcements": [],
            "alerts": []
        }
    });
    if !warnings.is_empty() {
        response["_fetch_warnings"] = json!(warnings);
    }
    Ok(response)
}

fn craft_app_release_from_github(
    display_name: &str,
    repo: &str,
    release: &Value,
    fetched_at: &str,
) -> Value {
    let tag = release
        .get("tag_name")
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let version = tag.strip_prefix('v').unwrap_or(tag);
    let empty_assets = Vec::new();
    let assets = release
        .get("assets")
        .and_then(|v| v.as_array())
        .unwrap_or(&empty_assets)
        .iter()
        .map(|asset| {
            let sha256 = asset
                .get("digest")
                .and_then(|v| v.as_str())
                .and_then(|digest| digest.strip_prefix("sha256:"));
            json!({
                "name": asset.get("name").and_then(|v| v.as_str()).unwrap_or(""),
                "size_bytes": asset.get("size").and_then(|v| v.as_u64()).unwrap_or(0),
                "download_url": asset.get("browser_download_url").and_then(|v| v.as_str()).unwrap_or(""),
                "sha256": sha256,
            })
        })
        .collect::<Vec<_>>();
    let notes = release
        .get("body")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .chars()
        .take(65_536)
        .collect::<String>();

    json!({
        "name": display_name,
        "repo": repo,
        "latest_release": {
            "tag": tag,
            "version": version,
            "name": release.get("name").and_then(|v| v.as_str()).unwrap_or(tag),
            "published_at": release.get("published_at").and_then(|v| v.as_str()),
            "html_url": release.get("html_url").and_then(|v| v.as_str()).unwrap_or(""),
            "prerelease": release.get("prerelease").and_then(|v| v.as_bool()).unwrap_or(false),
            "notes_markdown": notes,
            "assets": assets,
        },
        "app_last_fetched": fetched_at,
    })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn github_release_mapping_preserves_release_and_asset_metadata() {
        let release = json!({
            "tag_name": "v0.5.0",
            "name": "PhotoCraft v0.5.0",
            "published_at": "2026-01-02T03:04:05Z",
            "html_url": "https://github.com/storytold/photocraft/releases/tag/v0.5.0",
            "prerelease": false,
            "body": "release notes",
            "assets": [{
                "name": "photocraft-0.5.0-windows-x64.msi",
                "size": 12345,
                "browser_download_url": "https://github.com/storytold/photocraft/releases/download/v0.5.0/photocraft-0.5.0-windows-x64.msi",
                "digest": "sha256:abc123"
            }]
        });

        let mapped = craft_app_release_from_github(
            "PhotoCraft",
            "storytold/photocraft",
            &release,
            "2026-01-03T00:00:00Z",
        );

        assert_eq!(mapped["name"], json!("PhotoCraft"));
        assert_eq!(mapped["repo"], json!("storytold/photocraft"));
        assert_eq!(mapped["latest_release"]["version"], json!("0.5.0"));
        assert_eq!(mapped["latest_release"]["tag"], json!("v0.5.0"));
        assert_eq!(mapped["latest_release"]["assets"][0]["size_bytes"], json!(12345));
        assert_eq!(mapped["latest_release"]["assets"][0]["sha256"], json!("abc123"));
        assert_eq!(mapped["app_last_fetched"], json!("2026-01-03T00:00:00Z"));
    }
}

use std::collections::HashSet;

use anyhow::{anyhow, Result};
use serde_json::{json, Value};

use crate::client::ArtCraftClient;
use crate::tools::http::{raw_json_delete, raw_json_get};
use crate::types::{Tool, ToolContent};

pub fn tools() -> Vec<Tool> {
    vec![
        Tool {
            name: "artcraft_list_weights".to_string(),
            description: "List available model weights (LoRAs).".to_string(),
            input_schema: Some(json!({"type":"object","properties":{"cursor":{"type":"string"},"limit":{"type":"integer"}}})),
        },
        Tool {
            name: "artcraft_search_weights".to_string(),
            description: "Search model weights by keyword. Uses upstream indexed search when available and falls back to scanning the public weight catalog because the upstream indexed endpoint is retired.".to_string(),
            input_schema: Some(json!({"type":"object","properties":{"query":{"type":"string","minLength":1},"weight_category":{"type":"string","enum":["image_generation","workflow_config","voice_conversion","text_to_speech","vocoder"],"description":"Optional category narrow; makes the fallback catalog scan faster and more complete"}},"required":["query"]})),
        },
        Tool {
            name: "artcraft_get_weight".to_string(),
            description: "Get details of a specific weight.".to_string(),
            input_schema: Some(json!({"type":"object","properties":{"weight_token":{"type":"string"}},"required":["weight_token"]})),
        },
        Tool {
            name: "artcraft_delete_weight".to_string(),
            description: "Delete a model weight.".to_string(),
            input_schema: Some(json!({"type":"object","properties":{"weight_token":{"type":"string"}},"required":["weight_token"]})),
        },
    ]
}

// The list route accepts at least 1000 rows per page. Large pages reduce the
// retired-search fallback from ~85 sequential voice-catalog requests to ~9.
const WEIGHT_SEARCH_FALLBACK_PAGE_SIZE: u64 = 1000;
const WEIGHT_SEARCH_FALLBACK_MAX_PAGES_PER_CATEGORY: usize = 120;
const WEIGHT_SEARCH_RESULT_TARGET: usize = 25;

fn weight_lines(values: &[Value]) -> Vec<String> {
    values
        .iter()
        .map(|item| {
            let token = item
                .get("weight_token")
                .or_else(|| item.get("token"))
                .and_then(|v| v.as_str())
                .unwrap_or("?");
            let title = item
                .get("title")
                .and_then(|v| v.as_str())
                .unwrap_or("(untitled)");
            let category = item
                .get("weight_category")
                .and_then(|v| v.as_str())
                .unwrap_or("?");
            let weight_type = item
                .get("weight_type")
                .and_then(|v| v.as_str())
                .unwrap_or("?");
            format!("  - {} | {} | {} / {}", token, title, category, weight_type)
        })
        .collect()
}

pub async fn list_weights(arguments: Value, client: &ArtCraftClient) -> Result<Vec<ToolContent>> {
    let limit = arguments["limit"].as_u64().unwrap_or(25);
    let mut url = client.absolute_url(&format!("/v1/weights/list?page_size={}", limit));
    if let Some(cursor) = arguments["cursor"].as_str() {
        url.push_str(&format!("&cursor={}", urlencoding::encode(cursor)));
    }
    let response = raw_json_get(&url, client).await?;

    let weights = response
        .get("results")
        .and_then(|v| v.as_array())
        .map(|arr| weight_lines(arr))
        .unwrap_or_default();

    let text = if weights.is_empty() {
        "No weights found.".to_string()
    } else {
        format!("Found {} weights:\n{}", weights.len(), weights.join("\n"))
    };

    Ok(vec![ToolContent {
        content_type: "text".to_string(),
        text,
    }])
}

pub async fn search_weights(arguments: Value, client: &ArtCraftClient) -> Result<Vec<ToolContent>> {
    let query = arguments["query"]
        .as_str()
        .ok_or_else(|| anyhow!("query is required"))?;
    if query.trim().is_empty() {
        return Err(anyhow!("query must not be empty"));
    }

    let url = client.absolute_url(&format!(
        "/v1/weights/search?search_term={}",
        urlencoding::encode(query)
    ));
    let response = raw_json_get(&url, client).await?;

    let direct_weights = response
        .get("weights")
        .and_then(|v| v.as_array())
        .map(|arr| weight_lines(arr))
        .unwrap_or_default();

    let text = if !direct_weights.is_empty() {
        format!(
            "Found {} results for '{}':\n{}",
            direct_weights.len(),
            query,
            direct_weights.join("\n")
        )
    } else {
        let fallback = search_weights_by_scanning_public_list(
            query,
            arguments["weight_category"].as_str(),
            client,
        )
        .await?;
        if fallback.matches.is_empty() {
            format!(
                "No weights found matching '{}' after scanning {} public catalog entries{}. The upstream Elasticsearch weight-search endpoint is retired, so this is a local list scan rather than full indexed search.",
                query,
                fallback.scanned,
                if fallback.complete { "" } else { " before the bounded fallback scan completed" }
            )
        } else {
            let total_matches = fallback.matches.len();
            let shown = fallback
                .matches
                .iter()
                .take(WEIGHT_SEARCH_RESULT_TARGET)
                .cloned()
                .collect::<Vec<_>>();
            let hidden = total_matches.saturating_sub(shown.len());
            let mut text = format!(
                "Found {}{} results for '{}' by scanning {} public catalog entries{} (upstream indexed weight search is retired):\n{}",
                if fallback.complete { "" } else { "at least " },
                total_matches,
                query,
                fallback.scanned,
                if fallback.complete { "" } else { " before the bounded fallback scan completed" },
                shown.join("\n")
            );
            if hidden > 0 {
                text.push_str(&format!("\n  … {} additional matches omitted", hidden));
            }
            text
        }
    };

    Ok(vec![ToolContent {
        content_type: "text".to_string(),
        text,
    }])
}

struct WeightScanFallbackResult {
    matches: Vec<String>,
    scanned: usize,
    complete: bool,
}

async fn search_weights_by_scanning_public_list(
    query: &str,
    category_filter: Option<&str>,
    client: &ArtCraftClient,
) -> Result<WeightScanFallbackResult> {
    if let Some(category) = category_filter {
        let scan = scan_weight_category(query, category, client).await?;
        return Ok(WeightScanFallbackResult {
            matches: scan.matches,
            scanned: scan.scanned,
            complete: scan.complete,
        });
    }

    let (image, workflow, voice_conversion, text_to_speech, vocoder) = tokio::try_join!(
        scan_weight_category(query, "image_generation", client),
        scan_weight_category(query, "workflow_config", client),
        scan_weight_category(query, "voice_conversion", client),
        scan_weight_category(query, "text_to_speech", client),
        scan_weight_category(query, "vocoder", client),
    )?;
    let scans = [image, workflow, voice_conversion, text_to_speech, vocoder];
    let scanned = scans.iter().map(|scan| scan.scanned).sum();
    let complete = scans.iter().all(|scan| scan.complete);
    let mut matches: Vec<String> = scans
        .into_iter()
        .flat_map(|scan| scan.matches)
        .collect();
    matches.sort();
    matches.dedup();
    Ok(WeightScanFallbackResult {
        matches,
        scanned,
        complete,
    })
}

struct CategoryScanResult {
    matches: Vec<String>,
    scanned: usize,
    complete: bool,
}

async fn scan_weight_category(
    query: &str,
    category: &str,
    client: &ArtCraftClient,
) -> Result<CategoryScanResult> {
    let mut matches = Vec::new();
    let mut scanned = 0usize;
    let mut complete = false;
    let mut seen_cursors = HashSet::new();
    let mut cursor: Option<String> = None;

    for _ in 0..WEIGHT_SEARCH_FALLBACK_MAX_PAGES_PER_CATEGORY {
        let mut url = client.absolute_url(&format!(
            "/v1/weights/list?page_size={}&weight_category={}",
            WEIGHT_SEARCH_FALLBACK_PAGE_SIZE,
            category
        ));
        if let Some(cursor) = cursor.as_deref() {
            url.push_str(&format!("&cursor={}", urlencoding::encode(cursor)));
        }
        let response = raw_json_get(&url, client).await?;
        let empty = Vec::new();
        let weights = response
            .get("results")
            .and_then(|v| v.as_array())
            .unwrap_or(&empty);
        scanned += weights.len();
        matches.extend(
            weights
                .iter()
                .filter(|weight| weight_matches_query(weight, query))
                .map(|weight| {
                    weight_lines(std::slice::from_ref(weight))
                        .into_iter()
                        .next()
                        .unwrap_or_default()
                }),
        );

        let next = response
            .pointer("/pagination/maybe_next")
            .and_then(|v| v.as_str())
            .map(str::to_string);
        match next {
            None => {
                complete = true;
                break;
            }
            Some(next) if !weights.is_empty() && seen_cursors.insert(next.clone()) => {
                cursor = Some(next);
            }
            Some(_) => {
                // Empty pages or repeated cursors mean the upstream pagination
                // contract is broken; report incomplete coverage honestly.
                break;
            }
        }
    }

    Ok(CategoryScanResult {
        matches,
        scanned,
        complete,
    })
}

fn weight_matches_query(weight: &Value, query: &str) -> bool {
    let terms = query
        .split_whitespace()
        .map(str::to_lowercase)
        .collect::<Vec<_>>();
    if terms.is_empty() {
        return false;
    }
    let direct_fields = [
        "title",
        "maybe_url_slug",
        "weight_type",
        "weight_category",
        "creator_username",
        "creator_display_name",
    ];
    let haystack = direct_fields
        .iter()
        .filter_map(|field| weight.get(*field).and_then(|v| v.as_str()))
        .chain(
            ["username", "display_name"]
                .iter()
                .filter_map(|field| weight.pointer(&format!("/creator/{}", field)).and_then(|v| v.as_str())),
        )
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase();
    terms.iter().all(|term| haystack.contains(term))
}

pub async fn get_weight(arguments: Value, client: &ArtCraftClient) -> Result<Vec<ToolContent>> {
    let token_str = arguments["weight_token"]
        .as_str()
        .ok_or_else(|| anyhow!("weight_token is required"))?;

    let url = client.absolute_url(&format!("/v1/weights/weight/{}", token_str));
    let response = raw_json_get(&url, client).await?;

    let title = response
        .get("title")
        .and_then(|v| v.as_str())
        .unwrap_or("?");
    let token = response
        .get("weight_token")
        .and_then(|v| v.as_str())
        .unwrap_or(token_str);

    Ok(vec![ToolContent {
        content_type: "text".to_string(),
        text: format!("Weight:\n  Token: {}\n  Title: {}", token, title),
    }])
}

pub async fn delete_weight(arguments: Value, client: &ArtCraftClient) -> Result<Vec<ToolContent>> {
    let token_str = arguments["weight_token"]
        .as_str()
        .ok_or_else(|| anyhow!("weight_token is required"))?;

    let url = client.absolute_url(&format!("/v1/weights/weight/{}", token_str));
    raw_json_delete(&url, json!({ "set_delete": true, "as_mod": false }), client).await?;

    Ok(vec![ToolContent {
        content_type: "text".to_string(),
        text: format!("Weight {} deleted successfully.", token_str),
    }])
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::weight_matches_query;

    #[test]
    fn local_weight_fallback_matches_title_slug_and_creator_case_insensitively() {
        let weight = json!({
            "title": "Flux Watercolor Style",
            "maybe_url_slug": "flux-watercolor",
            "creator_username": "ExampleCreator",
            "creator": {"username": "examplecreator", "display_name": "Example Creator"}
        });

        assert!(weight_matches_query(&weight, "watercolor"));
        assert!(weight_matches_query(&weight, "FLUX"));
        assert!(weight_matches_query(&weight, "example creator"));
        assert!(weight_matches_query(&weight, "watercolor flux"));
        assert!(weight_matches_query(&weight, "creator flux"));
        assert!(!weight_matches_query(&weight, "unrelated"));
    }
}

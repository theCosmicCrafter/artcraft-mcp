use anyhow::{anyhow, Result};
use serde_json::{json, Value};

use artcraft_api_defs::prompts::create_prompt::CreatePromptRequest;

use crate::client::ArtCraftClient;
use crate::tools::http::{raw_json_get, typed_json_post};
use crate::types::{Tool, ToolContent};

pub fn tools() -> Vec<Tool> {
    vec![
        Tool {
            name: "artcraft_create_prompt".to_string(),
            description: "Create a prompt object to associate with future generations.".to_string(),
            input_schema: Some(json!({
                "type": "object",
                "properties": {
                    "text": { "type": "string" }
                },
                "required": ["text"]
            })),
        },
        Tool {
            name: "artcraft_get_prompt".to_string(),
            description: "Retrieve a prompt object by token.".to_string(),
            input_schema: Some(json!({
                "type": "object",
                "properties": {
                    "prompt_token": { "type": "string" }
                },
                "required": ["prompt_token"]
            })),
        },
    ]
}

pub async fn create_prompt(arguments: Value, client: &ArtCraftClient) -> Result<Vec<ToolContent>> {
    let text = arguments["text"]
        .as_str()
        .ok_or_else(|| anyhow!("text is required"))?;

    let request = CreatePromptRequest {
        uuid_idempotency_token: uuid::Uuid::new_v4().to_string(),
        positive_prompt: Some(text.to_string()),
        negative_prompt: None,
        model_type: None,
        generation_provider: None,
        maybe_generation_mode: None,
        maybe_aspect_ratio: None,
        maybe_resolution: None,
        maybe_batch_count: None,
        maybe_generate_audio: None,
        maybe_duration_seconds: None,
    };

    let response = typed_json_post("/v1/prompts/create", request, client).await?;

    Ok(vec![ToolContent {
        content_type: "text".to_string(),
        text: format!(
            "Prompt created successfully.\nToken: {}\nText: {}",
            response
                .get("prompt_token")
                .and_then(|v| v.as_str())
                .unwrap_or("?"),
            text
        ),
    }])
}

pub async fn get_prompt(arguments: Value, client: &ArtCraftClient) -> Result<Vec<ToolContent>> {
    let prompt_token = arguments["prompt_token"]
        .as_str()
        .ok_or_else(|| anyhow!("prompt_token is required"))?;

    let api_hostname = client.api_host.to_api_hostname_and_scheme();
    let url = format!("{}/v1/prompts/{}", api_hostname, prompt_token);
    let response = raw_json_get(&url, client).await?;

    Ok(vec![ToolContent {
        content_type: "text".to_string(),
        text: format_prompt_response(&response),
    }])
}

fn format_prompt_response(response: &Value) -> String {
    let prompt = response.get("prompt").unwrap_or(response);
    let text = prompt
        .get("maybe_positive_prompt")
        .or_else(|| prompt.get("positive_prompt"))
        .and_then(|v| v.as_str())
        .unwrap_or("?");
    let token = prompt
        .get("token")
        .or_else(|| prompt.get("prompt_token"))
        .and_then(|v| v.as_str())
        .unwrap_or("?");
    let negative = prompt
        .get("maybe_negative_prompt")
        .and_then(|v| v.as_str())
        .unwrap_or("");

    let mut output = format!("Prompt:\n  Token: {}\n  Text: {}", token, text);
    if !negative.is_empty() {
        output.push_str(&format!("\n  Negative prompt: {}", negative));
    }
    output
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    #[test]
    fn prompt_response_parser_reads_live_nested_prompt_shape() {
        let response = json!({
            "success": true,
            "prompt": {
                "token": "prompt_test123",
                "maybe_positive_prompt": "a useful positive prompt",
                "maybe_negative_prompt": "avoid artifacts"
            }
        });
        let text = super::format_prompt_response(&response);
        assert!(text.contains("Token: prompt_test123"));
        assert!(text.contains("Text: a useful positive prompt"));
        assert!(text.contains("Negative prompt: avoid artifacts"));
    }
}

//! Strict tool-argument validation for the Artcraft MCP security boundary.
//!
//! This module intentionally validates the schema subset used by the local
//! tool catalog and rejects unknown top-level properties as a server security
//! policy, even when a schema omits `additionalProperties`.

use serde_json::Value;
use thiserror::Error;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum ValidationError {
    #[error("arguments must be a JSON object")]
    NotObject,
    #[error("missing required argument `{0}`")]
    MissingRequired(String),
    #[error("unknown argument `{0}`")]
    UnknownField(String),
    #[error("argument `{path}` must be {expected}")]
    WrongType { path: String, expected: &'static str },
    #[error("argument `{path}` must be one of {expected}")]
    InvalidEnum { path: String, expected: String },
    #[error("argument `{path}` violates schema constraint: {reason}")]
    Constraint { path: String, reason: String },
}

pub fn validate_tool_arguments(schema: &Value, arguments: &Value) -> Result<(), ValidationError> {
    if !arguments.is_object() {
        return Err(ValidationError::NotObject);
    }
    validate_object(schema, arguments, "")
}

fn validate_object(schema: &Value, arguments: &Value, prefix: &str) -> Result<(), ValidationError> {
    let object = arguments.as_object().ok_or(ValidationError::NotObject)?;
    let empty = serde_json::Map::new();
    let properties = schema
        .get("properties")
        .and_then(Value::as_object)
        .unwrap_or(&empty);

    for required in schema
        .get("required")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
    {
        if !object.contains_key(required) {
            return Err(ValidationError::MissingRequired(join_path(prefix, required)));
        }
    }

    for key in object.keys() {
        if !properties.contains_key(key) {
            return Err(ValidationError::UnknownField(join_path(prefix, key)));
        }
    }

    for (key, value) in object {
        if let Some(property_schema) = properties.get(key) {
            validate_value(property_schema, value, &join_path(prefix, key))?;
        }
    }
    Ok(())
}

fn validate_value(schema: &Value, value: &Value, path: &str) -> Result<(), ValidationError> {
    if let Some(expected) = effective_type(schema) {
        let valid = match expected {
            "string" => value.is_string(),
            "integer" => value.as_i64().is_some() || value.as_u64().is_some(),
            "number" => value.is_number(),
            "boolean" => value.is_boolean(),
            "object" => value.is_object(),
            "array" => value.is_array(),
            "null" => value.is_null(),
            _ => true,
        };
        if !valid {
            return Err(ValidationError::WrongType { path: path.to_string(), expected });
        }
    }

    if let Some(variants) = schema.get("enum").and_then(Value::as_array) {
        if !variants.iter().any(|variant| variant == value) {
            return Err(ValidationError::InvalidEnum {
                path: path.to_string(),
                expected: variants
                    .iter()
                    .map(|variant| variant.to_string())
                    .collect::<Vec<_>>()
                    .join(", "),
            });
        }
    }

    if let Some(text) = value.as_str() {
        let length = text.chars().count() as u64;
        if let Some(minimum) = schema.get("minLength").and_then(Value::as_u64) {
            if length < minimum {
                return Err(ValidationError::Constraint {
                    path: path.to_string(),
                    reason: format!("string length {length} is below minLength {minimum}"),
                });
            }
        }
        if let Some(maximum) = schema.get("maxLength").and_then(Value::as_u64) {
            if length > maximum {
                return Err(ValidationError::Constraint {
                    path: path.to_string(),
                    reason: format!("string length {length} exceeds maxLength {maximum}"),
                });
            }
        }
    }

    if let Some(number) = value.as_f64() {
        if let Some(minimum) = schema.get("minimum").and_then(Value::as_f64) {
            if number < minimum {
                return Err(ValidationError::Constraint {
                    path: path.to_string(),
                    reason: format!("value {number} is below minimum {minimum}"),
                });
            }
        }
        if let Some(maximum) = schema.get("maximum").and_then(Value::as_f64) {
            if number > maximum {
                return Err(ValidationError::Constraint {
                    path: path.to_string(),
                    reason: format!("value {number} exceeds maximum {maximum}"),
                });
            }
        }
    }

    if value.is_object() && effective_type(schema) == Some("object") {
        validate_object(schema, value, path)?;
    }

    if let Some(items) = value.as_array().filter(|_| effective_type(schema) == Some("array")) {
        if let Some(minimum) = schema.get("minItems").and_then(Value::as_u64) {
            if (items.len() as u64) < minimum {
                return Err(ValidationError::Constraint {
                    path: path.to_string(),
                    reason: format!("array length {} is below minItems {minimum}", items.len()),
                });
            }
        }
        if let Some(maximum) = schema.get("maxItems").and_then(Value::as_u64) {
            if (items.len() as u64) > maximum {
                return Err(ValidationError::Constraint {
                    path: path.to_string(),
                    reason: format!("array length {} exceeds maxItems {maximum}", items.len()),
                });
            }
        }
        if let Some(item_schema) = schema.get("items") {
            for (index, item) in items.iter().enumerate() {
                validate_value(item_schema, item, &format!("{path}[{index}]"))?;
            }
        }
    }

    Ok(())
}

fn effective_type(schema: &Value) -> Option<&'static str> {
    if let Some(kind) = schema.get("type").and_then(Value::as_str) {
        return static_type(kind);
    }
    for union_key in ["anyOf", "oneOf"] {
        if let Some(variants) = schema.get(union_key).and_then(Value::as_array) {
            for variant in variants {
                if let Some(kind) = variant.get("type").and_then(Value::as_str) {
                    if kind != "string" {
                        return static_type(kind);
                    }
                }
            }
            if variants.iter().any(|variant| variant.get("type").and_then(Value::as_str) == Some("string")) {
                return Some("string");
            }
        }
    }
    None
}

fn static_type(kind: &str) -> Option<&'static str> {
    match kind {
        "string" => Some("string"),
        "integer" => Some("integer"),
        "number" => Some("number"),
        "boolean" => Some("boolean"),
        "object" => Some("object"),
        "array" => Some("array"),
        "null" => Some("null"),
        _ => None,
    }
}

fn join_path(prefix: &str, key: &str) -> String {
    if prefix.is_empty() {
        key.to_string()
    } else {
        format!("{prefix}.{key}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn schema() -> Value {
        json!({
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "minLength": 2},
                "width": {"type": "integer", "minimum": 1, "maximum": 4096},
                "mode": {"type": "string", "enum": ["fast", "quality"]},
                "nested": {
                    "type": "object",
                    "properties": {"enabled": {"type": "boolean"}},
                    "required": ["enabled"]
                },
                "tokens": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 2}
            },
            "required": ["prompt", "width"]
        })
    }

    #[test]
    fn accepts_valid_arguments() {
        let args = json!({"prompt":"ok","width":1024,"mode":"fast","nested":{"enabled":true}});
        assert!(validate_tool_arguments(&schema(), &args).is_ok());
    }

    #[test]
    fn rejects_non_object_arguments() {
        assert_eq!(validate_tool_arguments(&schema(), &json!([])), Err(ValidationError::NotObject));
    }

    #[test]
    fn rejects_missing_required_argument() {
        let args = json!({"width":1024});
        assert_eq!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::MissingRequired("prompt".into()))
        );
    }

    #[test]
    fn rejects_unknown_top_level_argument() {
        let args = json!({"prompt":"ok","width":1024,"evil":true});
        assert_eq!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::UnknownField("evil".into()))
        );
    }

    #[test]
    fn rejects_wrong_primitive_type_after_coercion() {
        let args = json!({"prompt":"ok","width":"1024"});
        assert_eq!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::WrongType { path: "width".into(), expected: "integer" })
        );
    }

    #[test]
    fn rejects_enum_violation() {
        let args = json!({"prompt":"ok","width":1024,"mode":"ultra"});
        assert!(matches!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::InvalidEnum { path, .. }) if path == "mode"
        ));
    }

    #[test]
    fn rejects_numeric_constraint_violation() {
        let args = json!({"prompt":"ok","width":0});
        assert!(matches!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::Constraint { path, .. }) if path == "width"
        ));
    }

    #[test]
    fn rejects_nested_missing_required_argument() {
        let args = json!({"prompt":"ok","width":1024,"nested":{}});
        assert_eq!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::MissingRequired("nested.enabled".into()))
        );
    }
    #[test]
    fn rejects_array_cardinality_violations() {
        let mut args = json!({"prompt":"ok","width":1024,"tokens":[]});
        assert!(matches!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::Constraint { path, .. }) if path == "tokens"
        ));
        args = json!({"prompt":"ok","width":1024,"tokens":["a","b","c"]});
        assert!(matches!(
            validate_tool_arguments(&schema(), &args),
            Err(ValidationError::Constraint { path, .. }) if path == "tokens"
        ));
    }

}

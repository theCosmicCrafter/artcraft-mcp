//! ModernBERT/Von ONNX artifact loading and inference plumbing.
//!
//! This module deliberately treats the ONNX artifact as optional production
//! infrastructure: invalid or unavailable artifacts return errors to the
//! caller. Inference faults and circuit timeouts fail closed rather than
//! silently exposing an unreviewed lexical candidate set.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use serde::Deserialize;
use tokenizers::{PaddingParams, PaddingStrategy, Tokenizer, TruncationParams, TruncationStrategy};

use super::{
    CONFIDENCE_MARGIN_THRESHOLD, RouteDecision, RouterBackend, ScoredTool, ToolSummary,
    TOP1_CONFIDENCE_THRESHOLD, graph,
};

const NOUL_GUARD_THRESHOLD: f32 = 0.5;

#[derive(Debug, thiserror::Error)]
pub enum OnnxRouterError {
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),
    #[error("invalid ONNX router manifest: {0}")]
    InvalidManifest(String),
    #[error("tokenizer error: {0}")]
    Tokenizer(String),
    #[error("ONNX Runtime error: {0}")]
    Ort(#[from] ort::Error),
    #[error("ONNX Runtime dynamic library error: {0}")]
    DynamicLibrary(String),
    #[error("inference lock poisoned")]
    LockPoisoned,
}

#[derive(Clone, Debug, Deserialize)]
pub struct OnnxArtifactManifest {
    pub onnx: String,
    pub tokenizer: String,
    pub inputs: Vec<String>,
    pub outputs: Vec<String>,
    pub autoregressive: bool,
    pub uses_token_type_ids: bool,
    pub temperature: Option<f32>,
    pub noul_threshold: Option<f32>,
    pub choice_positive_only: Option<bool>,
    pub label_count: usize,
    pub id_to_label: Vec<String>,
    pub out_of_scope_index: usize,
    pub max_length: usize,
}

impl OnnxArtifactManifest {
    pub fn from_json(text: &str) -> Result<Self, OnnxRouterError> {
        let manifest: Self = serde_json::from_str(text)
            .map_err(|error| OnnxRouterError::InvalidManifest(error.to_string()))?;
        manifest.validate()?;
        Ok(manifest)
    }

    fn validate(&self) -> Result<(), OnnxRouterError> {
        if self.autoregressive {
            return Err(OnnxRouterError::InvalidManifest("autoregressive artifacts are not supported".into()));
        }
        if self.uses_token_type_ids {
            return Err(OnnxRouterError::InvalidManifest(
                "ModernBERT artifacts must not require token_type_ids".into(),
            ));
        }
        if self.inputs != ["input_ids", "attention_mask"] {
            return Err(OnnxRouterError::InvalidManifest(
                "inputs must be exactly [input_ids, attention_mask]".into(),
            ));
        }
        if self.outputs != ["choice_logits", "noul_logits"] {
            return Err(OnnxRouterError::InvalidManifest(
                "outputs must be exactly [choice_logits, noul_logits]".into(),
            ));
        }
        if self.label_count == 0 || self.label_count != self.id_to_label.len() {
            return Err(OnnxRouterError::InvalidManifest(
                "label_count must match id_to_label".into(),
            ));
        }
        if self.out_of_scope_index >= self.id_to_label.len() {
            return Err(OnnxRouterError::InvalidManifest(
                "out_of_scope_index is outside id_to_label".into(),
            ));
        }
        if self.id_to_label[self.out_of_scope_index] != "__out_of_scope__" {
            return Err(OnnxRouterError::InvalidManifest(
                "out_of_scope_index must point at __out_of_scope__".into(),
            ));
        }
        if self.max_length == 0 {
            return Err(OnnxRouterError::InvalidManifest("max_length must be positive".into()));
        }
        if let Some(temperature) = self.temperature {
            if !temperature.is_finite() || temperature <= 0.0 {
                return Err(OnnxRouterError::InvalidManifest(
                    "temperature must be finite and positive".into(),
                ));
            }
        }
        if let Some(threshold) = self.noul_threshold {
            if !threshold.is_finite() || !(0.0..1.0).contains(&threshold) {
                return Err(OnnxRouterError::InvalidManifest(
                    "noul_threshold must be finite and within [0, 1)".into(),
                ));
            }
        }
        Ok(())
    }

    fn temperature(&self) -> f32 {
        self.temperature.unwrap_or(1.0)
    }

    fn noul_threshold(&self) -> f32 {
        self.noul_threshold.unwrap_or(NOUL_GUARD_THRESHOLD)
    }
}

pub struct OnnxRouter {
    manifest: OnnxArtifactManifest,
    tokenizer: Tokenizer,
    session: Mutex<ort::session::Session>,
    _environment: Arc<ort::environment::Environment>,
}

impl OnnxRouter {
    pub fn load_from_manifest(manifest_path: &Path) -> Result<Option<Self>, OnnxRouterError> {
        if !manifest_path.exists() {
            return Ok(None);
        }
        let text = std::fs::read_to_string(manifest_path)?;
        let manifest = OnnxArtifactManifest::from_json(&text)?;
        let manifest_dir = manifest_path.parent().unwrap_or_else(|| Path::new("."));
        let onnx_path = resolve_artifact_path(manifest_dir, &manifest.onnx);
        let tokenizer_path = resolve_artifact_path(manifest_dir, &manifest.tokenizer);
        if !onnx_path.exists() {
            return Err(OnnxRouterError::Io(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!("ONNX model not found at {}", onnx_path.display()),
            )));
        }
        if !tokenizer_path.exists() {
            return Err(OnnxRouterError::Io(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!("tokenizer not found at {}", tokenizer_path.display()),
            )));
        }

        let mut tokenizer = Tokenizer::from_file(&tokenizer_path)
            .map_err(|error| OnnxRouterError::Tokenizer(error.to_string()))?;
        tokenizer
            .with_truncation(Some(TruncationParams {
                max_length: manifest.max_length,
                strategy: TruncationStrategy::LongestFirst,
                stride: 0,
                direction: tokenizers::TruncationDirection::Right,
            }))
            .map_err(|error| OnnxRouterError::Tokenizer(error.to_string()))?;
        tokenizer.with_padding(None);

        let environment = shared_environment(manifest_dir)?;
        let providers = execution_providers()?;
        let mut builder = ort::session::Session::builder(&environment)?
            .with_optimization_level(ort::session::builder::GraphOptimizationLevel::All)
            .map_err(|error| OnnxRouterError::Ort(error.into()))?
            // Variable-length INT8 CPU inference scales with token count. Use up
            // to eight intra-op threads so realistic multi-clause routing queries
            // stay inside the latency target instead of falling back insecurely.
            .with_intra_threads(configured_intra_threads())
            .map_err(|error| OnnxRouterError::Ort(error.into()))?;
        if !providers.is_empty() {
            builder = builder
                .with_execution_providers(providers)
                .map_err(|error| OnnxRouterError::Ort(error.into()))?;
        }
        let session = builder.commit_from_file(&onnx_path)?;
        let static_sequence_length = session
            .inputs()
            .iter()
            .find(|input| input.name() == "input_ids")
            .and_then(|input| match input.dtype() {
                ort::value::ValueType::Tensor { shape, .. } if shape.len() == 2 && shape[1] > 0 => {
                    Some(shape[1] as usize)
                }
                _ => None,
            });
        // The checkpoint contract is finite-context even when the exported
        // graph uses a dynamic sequence dimension. Always truncate to the
        // trained length; padding is only needed for legacy fixed-shape graphs.
        tokenizer
            .with_truncation(Some(TruncationParams {
                max_length: manifest.max_length,
                strategy: TruncationStrategy::LongestFirst,
                stride: 0,
                direction: tokenizers::TruncationDirection::Right,
            }))
            .map_err(|error| OnnxRouterError::Tokenizer(error.to_string()))?;
        if let Some(length) = static_sequence_length {
            let pad_id = tokenizer.token_to_id("[PAD]").unwrap_or(0);
            tokenizer.with_padding(Some(PaddingParams {
                strategy: PaddingStrategy::Fixed(length),
                pad_id,
                ..PaddingParams::default()
            }));
        }

        Ok(Some(Self {
            manifest,
            tokenizer,
            session: Mutex::new(session),
            _environment: environment,
        }))
    }

    pub fn route(
        &self,
        query: &str,
        summaries: &[ToolSummary],
        top_k: usize,
        graph: Option<&graph::SemanticGraph>,
    ) -> Result<RouteDecision, OnnxRouterError> {
        let started = Instant::now();
        let encoding = self
            .tokenizer
            .encode(query, true)
            .map_err(|error| OnnxRouterError::Tokenizer(error.to_string()))?;
        let length = encoding.get_ids().len();
        let input_ids: Vec<i64> = encoding.get_ids().iter().map(|id| i64::from(*id)).collect();
        let attention_mask: Vec<i64> = encoding
            .get_attention_mask()
            .iter()
            .map(|mask| i64::from(*mask))
            .collect();
        let input_ids = ort::value::Tensor::from_array((vec![1_i64, length as i64], input_ids))?;
        let attention_mask = ort::value::Tensor::from_array((vec![1_i64, length as i64], attention_mask))?;

        let (choice_logits, noul_logit) = {
            let mut session = self.session.lock().map_err(|_| OnnxRouterError::LockPoisoned)?;
            let outputs = session.run(ort::inputs![
                "input_ids" => input_ids,
                "attention_mask" => attention_mask,
            ])?;
            let choice_value = outputs.get("choice_logits").ok_or_else(|| {
                OnnxRouterError::InvalidManifest("model output choice_logits is missing".into())
            })?;
            let (choice_shape, choice_data) = choice_value.try_extract_tensor::<f32>()?;
            if choice_shape.len() != 2
                || choice_shape[0] != 1
                || choice_shape[1] != self.manifest.id_to_label.len() as i64
                || choice_data.len() < self.manifest.id_to_label.len()
            {
                return Err(OnnxRouterError::InvalidManifest(format!(
                    "choice_logits shape {} does not match {} labels",
                    choice_shape,
                    self.manifest.id_to_label.len()
                )));
            }
            let noul_value = outputs.get("noul_logits").ok_or_else(|| {
                OnnxRouterError::InvalidManifest("model output noul_logits is missing".into())
            })?;
            let (noul_shape, noul_data) = noul_value.try_extract_tensor::<f32>()?;
            let valid_noul_shape = (noul_shape.len() == 1 && noul_shape[0] == 1)
                || (noul_shape.len() == 2 && noul_shape[0] == 1 && noul_shape[1] == 1);
            if !valid_noul_shape || noul_data.is_empty() {
                return Err(OnnxRouterError::InvalidManifest(format!(
                    "noul_logits shape {} is not a single batch score",
                    noul_shape
                )));
            }
            (choice_data[..self.manifest.id_to_label.len()].to_vec(), noul_data[0])
        };

        let mut decision = decision_from_logits(
            &choice_logits,
            noul_logit,
            &self.manifest,
            summaries,
            top_k,
            graph,
        );
        decision.latency = started.elapsed();
        Ok(decision)
    }
}

pub(crate) fn resolve_artifact_path(manifest_dir: &Path, raw: &str) -> PathBuf {
    let raw_path = PathBuf::from(raw);
    if raw_path.is_absolute() {
        return raw_path;
    }
    if raw_path.exists() {
        return raw_path;
    }
    let beside_manifest = manifest_dir.join(&raw_path);
    if beside_manifest.exists() {
        return beside_manifest;
    }
    if let Some(file_name) = raw_path.file_name() {
        let sibling = manifest_dir.join(file_name);
        if sibling.exists() {
            return sibling;
        }
        return sibling;
    }
    beside_manifest
}


pub(crate) fn configured_intra_threads() -> usize {
    std::env::var("ARTCRAFT_MCP_SYSTEM1_INTRA_THREADS")
        .ok()
        .and_then(|value| value.parse::<usize>().ok())
        .filter(|value| *value > 0)
        .unwrap_or_else(|| {
            std::thread::available_parallelism()
                .map(|count| count.get().min(8))
                .unwrap_or(4)
        })
}

pub(crate) fn shared_environment(
    manifest_dir: &Path,
) -> Result<Arc<ort::environment::Environment>, OnnxRouterError> {
    static SHARED_ENVIRONMENT: Mutex<Option<Arc<ort::environment::Environment>>> = Mutex::new(None);
    let mut guard = SHARED_ENVIRONMENT
        .lock()
        .map_err(|_error| OnnxRouterError::LockPoisoned)?;
    if let Some(environment) = guard.as_ref() {
        return Ok(Arc::clone(environment));
    }
    let library_path = runtime_library_path(manifest_dir);
    let builder = ort::init_from(&library_path).map_err(|error| OnnxRouterError::DynamicLibrary(error.to_string()))?;
    let environment = builder.build()?;
    let environment = Arc::new(environment);
    *guard = Some(Arc::clone(&environment));
    Ok(environment)
}

pub(crate) fn runtime_library_path(manifest_dir: &Path) -> PathBuf {
    for variable in ["ORT_DYLIB_PATH", "ARTCRAFT_ONNXRUNTIME_DLL"] {
        if let Ok(value) = std::env::var(variable) {
            if !value.trim().is_empty() {
                return PathBuf::from(value);
            }
        }
    }
    let library_name = format!("{}onnxruntime{}", std::env::consts::DLL_PREFIX, std::env::consts::DLL_SUFFIX);
    if let Ok(executable) = std::env::current_exe() {
        if let Some(directory) = executable.parent() {
            let adjacent = directory.join(&library_name);
            if adjacent.exists() {
                return adjacent;
            }
        }
    }
    let beside_manifest = manifest_dir.join(&library_name);
    if beside_manifest.exists() {
        return beside_manifest;
    }
    for ancestor in manifest_dir.ancestors().take(5) {
        let beside_binary = ancestor.join("bin").join(&library_name);
        if beside_binary.exists() {
            return beside_binary;
        }
    }
    PathBuf::from(library_name)
}

pub(crate) fn execution_providers() -> Result<Vec<ort::ep::ExecutionProviderDispatch>, OnnxRouterError> {
    execution_providers_for("ARTCRAFT_MCP_SYSTEM1_ONNX_PROVIDER")
}

pub(crate) fn execution_providers_for(
    variable: &str,
) -> Result<Vec<ort::ep::ExecutionProviderDispatch>, OnnxRouterError> {
    let provider = std::env::var(variable)
        .unwrap_or_else(|_| "cpu".to_string())
        .to_lowercase();
    match provider.as_str() {
        "" | "cpu" => Ok(vec![ort::ep::CPU::default().build()]),
        #[cfg(feature = "system1-onnx-cuda")]
        "cuda" => Ok(vec![ort::ep::CUDA::default().build()]),
        #[cfg(not(feature = "system1-onnx-cuda"))]
        "cuda" => Err(OnnxRouterError::InvalidManifest(
            "CUDA provider requested but the system1-onnx-cuda cargo feature is disabled".into(),
        )),
        #[cfg(feature = "system1-onnx-rocm")]
        "rocm" => Ok(vec![ort::ep::ROCm::default().build()]),
        #[cfg(not(feature = "system1-onnx-rocm"))]
        "rocm" => Err(OnnxRouterError::InvalidManifest(
            "ROCm provider requested but the system1-onnx-rocm cargo feature is disabled".into(),
        )),
        #[cfg(feature = "system1-onnx-coreml")]
        "coreml" | "mps" => Ok(vec![ort::ep::CoreML::default().build()]),
        #[cfg(not(feature = "system1-onnx-coreml"))]
        "coreml" | "mps" => Err(OnnxRouterError::InvalidManifest(
            "CoreML/MPS provider requested but the system1-onnx-coreml cargo feature is disabled".into(),
        )),
        #[cfg(feature = "system1-onnx-directml")]
        "directml" | "dml" => Ok(vec![ort::ep::DirectML::default().build()]),
        #[cfg(not(feature = "system1-onnx-directml"))]
        "directml" | "dml" => Err(OnnxRouterError::InvalidManifest(
            "DirectML provider requested but the system1-onnx-directml cargo feature is disabled".into(),
        )),
        other => Err(OnnxRouterError::InvalidManifest(format!(
            "unknown ONNX execution provider '{other}'"
        ))),
    }
}

pub fn softmax_with_temperature(logits: &[f32], temperature: f32) -> Vec<f32> {
    if logits.is_empty() {
        return Vec::new();
    }
    let scaled: Vec<f32> = logits.iter().map(|logit| *logit / temperature).collect();
    let maximum = scaled.iter().copied().fold(f32::NEG_INFINITY, f32::max);
    let denominator: f32 = scaled.iter().map(|logit| (*logit - maximum).exp()).sum();
    scaled.iter().map(|logit| (*logit - maximum).exp() / denominator).collect()
}

pub fn decision_from_logits(
    choice_logits: &[f32],
    noul_logit: f32,
    manifest: &OnnxArtifactManifest,
    summaries: &[ToolSummary],
    top_k: usize,
    graph: Option<&graph::SemanticGraph>,
) -> RouteDecision {
    let started = Instant::now();
    let choice_positive_only = manifest.choice_positive_only.unwrap_or(false);
    let mut adjusted_choice_logits;
    let effective_choice_logits = if choice_positive_only {
        adjusted_choice_logits = choice_logits.to_vec();
        if let Some(logit) = adjusted_choice_logits.get_mut(manifest.out_of_scope_index) {
            // Positive-only Choice is trained exclusively on tool rows. Its
            // reserved out-of-scope logit is therefore meaningless and must be
            // masked; Noul alone decides rejection.
            *logit = f32::NEG_INFINITY;
        }
        adjusted_choice_logits.as_slice()
    } else {
        choice_logits
    };
    let probabilities = softmax_with_temperature(effective_choice_logits, manifest.temperature());
    let (best_index, top1) = probabilities
        .iter()
        .enumerate()
        .max_by(|left, right| left.1.total_cmp(right.1))
        .map(|(index, probability)| (index, *probability))
        .unwrap_or((manifest.out_of_scope_index, 0.0));
    let second = probabilities
        .iter()
        .enumerate()
        .filter(|(index, _)| *index != best_index)
        .map(|(_, probability)| *probability)
        .fold(0.0_f32, f32::max);
    let margin = (top1 - second).max(0.0);
    let guardrail_rejected = sigmoid(noul_logit) >= manifest.noul_threshold();

    // Noul is an independent injection/out-of-scope veto. A confident Choice
    // label must not override it: mixed malicious instructions intentionally
    // contain a valid tool intent precisely to produce that confident label.
    if guardrail_rejected
        || (!choice_positive_only && best_index == manifest.out_of_scope_index && top1 >= TOP1_CONFIDENCE_THRESHOLD)
    {
        return RouteDecision {
            candidates: Vec::new(),
            top1_confidence: top1,
            confidence_margin: margin,
            fallback: false,
            backend: RouterBackend::ModernBertOnnx,
            latency: started.elapsed(),
        };
    }
    if !choice_positive_only && best_index == manifest.out_of_scope_index {
        return RouteDecision {
            candidates: Vec::new(),
            top1_confidence: top1,
            confidence_margin: margin,
            fallback: true,
            backend: RouterBackend::ModernBertOnnx,
            latency: started.elapsed(),
        };
    }

    let mut scored: Vec<(f32, &ToolSummary)> = probabilities
        .iter()
        .enumerate()
        .filter(|(index, _)| *index != manifest.out_of_scope_index)
        .filter_map(|(index, probability)| {
            let label = manifest.id_to_label.get(index)?;
            summaries
                .iter()
                .find(|summary| summary.name == *label)
                .map(|summary| (*probability, summary))
        })
        .collect();
    scored.sort_by(|left, right| right.0.total_cmp(&left.0).then(left.1.name.cmp(&right.1.name)));
    scored.truncate(top_k);

    if margin < CONFIDENCE_MARGIN_THRESHOLD {
        if let (Some(graph), Some((top_probability, top_summary))) = (graph, scored.first().copied()) {
            let mut existing: std::collections::HashSet<&str> = scored
                .iter()
                .map(|(_, summary)| summary.name.as_str())
                .collect();
            for neighbor in graph.neighbors(&top_summary.name) {
                if existing.contains(neighbor.as_str()) {
                    continue;
                }
                if let Some(summary) = summaries.iter().find(|summary| summary.name == *neighbor) {
                    scored.push((top_probability * 0.5, summary));
                    existing.insert(neighbor.as_str());
                }
            }
        }
    }

    let candidates = scored
        .into_iter()
        .map(|(probability, summary)| ScoredTool {
            name: summary.name.clone(),
            probability,
            summary: summary.summary.clone(),
        })
        .collect();
    RouteDecision {
        candidates,
        top1_confidence: top1,
        confidence_margin: margin,
        fallback: top1 < TOP1_CONFIDENCE_THRESHOLD,
        backend: RouterBackend::ModernBertOnnx,
        latency: started.elapsed(),
    }
}

fn sigmoid(value: f32) -> f32 {
    1.0 / (1.0 + (-value).exp())
}

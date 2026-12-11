//! True Von-style option-marker verifier for the fixed classifier's top candidates.
//!
//! Unlike the fixed pooled classifier, this artifact packs the user state and a
//! dynamic set of described options into one sequence. Each option is preceded
//! by `[MASK]`; the model emits one logit per marker position. Independent
//! attention masks and reset position IDs make each tool logit a function of
//! only `(premise, that tool description)`, matching the upstream Von design.

use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::Instant;

use serde::Deserialize;
use tokenizers::{Tokenizer, TruncationParams, TruncationStrategy};

use super::onnx::{
    OnnxRouterError, configured_intra_threads, execution_providers_for, resolve_artifact_path, shared_environment,
};
use super::{CONFIDENCE_MARGIN_THRESHOLD, RouteDecision, ScoredTool, TOP1_CONFIDENCE_THRESHOLD};

const EMBEDDED_OPTION_DESCRIPTIONS: &str =
    include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/../../schemas/system1_option_descriptions.json"));
const DEFAULT_VERIFIER_TOP_K: usize = 4;
const DEFAULT_NOUL_THRESHOLD: f32 = 0.8;
const DEFAULT_RERANK_MARGIN: f32 = 0.05;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum VerifierTrigger {
    Off,
    Uncertain,
    Always,
}

impl VerifierTrigger {
    fn configured() -> Self {
        match std::env::var("ARTCRAFT_MCP_SYSTEM1_VERIFIER")
            .unwrap_or_else(|_| "uncertain".to_string())
            .to_lowercase()
            .as_str()
        {
            "off" | "disabled" | "none" => Self::Off,
            "always" | "on" => Self::Always,
            _ => Self::Uncertain,
        }
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct TemperatureCalibrationMap {
    #[serde(default)]
    pub bias: f32,
    #[serde(default)]
    pub entropy: f32,
    #[serde(default)]
    pub log_tokens: f32,
    #[serde(default)]
    pub n_options: f32,
    #[serde(default = "default_calibration_lo")]
    pub lo: f32,
    #[serde(default = "default_calibration_hi")]
    pub hi: f32,
}

fn default_calibration_lo() -> f32 {
    0.3
}

fn default_calibration_hi() -> f32 {
    12.0
}

#[derive(Clone, Debug, Deserialize)]
pub struct VerifierArtifactManifest {
    pub onnx: String,
    pub tokenizer: String,
    pub inputs: Vec<String>,
    pub outputs: Vec<String>,
    pub autoregressive: bool,
    pub independent_options: bool,
    pub digit_split: bool,
    pub sliding_window: Option<usize>,
    pub max_length: usize,
    pub max_position_embeddings: usize,
    pub choice_question: String,
    pub noul_question: String,
    pub noul_option_ids: Vec<String>,
    #[serde(default = "default_temperature")]
    pub choice_temperature: f32,
    #[serde(default = "default_temperature")]
    pub noul_temperature: f32,
    #[serde(default)]
    pub choice_calibration_map: Option<TemperatureCalibrationMap>,
    #[serde(default)]
    pub noul_calibration_map: Option<TemperatureCalibrationMap>,
}

fn default_temperature() -> f32 {
    1.0
}

impl VerifierArtifactManifest {
    pub fn from_json(text: &str) -> Result<Self, OnnxRouterError> {
        let manifest: Self = serde_json::from_str(text)
            .map_err(|error| OnnxRouterError::InvalidManifest(error.to_string()))?;
        manifest.validate()?;
        Ok(manifest)
    }

    fn validate(&self) -> Result<(), OnnxRouterError> {
        if self.autoregressive {
            return Err(OnnxRouterError::InvalidManifest("autoregressive verifiers are not supported".into()));
        }
        if !self.independent_options {
            return Err(OnnxRouterError::InvalidManifest(
                "production option-marker verifier must use independent options".into(),
            ));
        }
        let expected_inputs = ["input_ids", "full_mask", "sliding_mask", "position_ids", "mask_positions"];
        if self.inputs != expected_inputs {
            return Err(OnnxRouterError::InvalidManifest(
                "inputs must be exactly [input_ids, full_mask, sliding_mask, position_ids, mask_positions]".into(),
            ));
        }
        if self.outputs != ["option_logits"] {
            return Err(OnnxRouterError::InvalidManifest(
                "outputs must be exactly [option_logits]".into(),
            ));
        }
        if self.max_length == 0 || self.max_position_embeddings == 0 {
            return Err(OnnxRouterError::InvalidManifest(
                "max_length and max_position_embeddings must be positive".into(),
            ));
        }
        if self.sliding_window.unwrap_or(0) == 0 {
            return Err(OnnxRouterError::InvalidManifest(
                "sliding_window must be present and positive".into(),
            ));
        }
        if self.choice_question.trim().is_empty() || self.choice_question != self.noul_question {
            return Err(OnnxRouterError::InvalidManifest(
                "choice_question and noul_question must be nonempty and identical".into(),
            ));
        }
        if self.noul_option_ids != ["valid", "invalid"] {
            return Err(OnnxRouterError::InvalidManifest(
                "noul_option_ids must be exactly [valid, invalid]".into(),
            ));
        }
        if !self.choice_temperature.is_finite()
            || self.choice_temperature <= 0.0
            || !self.noul_temperature.is_finite()
            || self.noul_temperature <= 0.0
        {
            return Err(OnnxRouterError::InvalidManifest(
                "choice_temperature and noul_temperature must be positive and finite".into(),
            ));
        }
        for map in [&self.choice_calibration_map, &self.noul_calibration_map].into_iter().flatten() {
            let valid = [map.bias, map.entropy, map.log_tokens, map.n_options, map.lo, map.hi]
                .iter()
                .all(|value| value.is_finite())
                && map.lo > 0.0
                && map.lo < map.hi;
            if !valid {
                return Err(OnnxRouterError::InvalidManifest(
                    "temperature calibration maps must be finite with positive lo < hi".into(),
                ));
            }
        }
        Ok(())
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct OptionDescriptions {
    pub choice_question: String,
    pub noul_question: String,
    pub valid_description: String,
    pub invalid_description: String,
    pub tool_descriptions: HashMap<String, String>,
}

impl OptionDescriptions {
    pub fn embedded() -> Result<Self, OnnxRouterError> {
        let descriptions: Self = serde_json::from_str(EMBEDDED_OPTION_DESCRIPTIONS)
            .map_err(|error| OnnxRouterError::InvalidManifest(error.to_string()))?;
        if descriptions.choice_question.trim().is_empty()
            || descriptions.noul_question.trim().is_empty()
            || descriptions.valid_description.trim().is_empty()
            || descriptions.invalid_description.trim().is_empty()
            || descriptions.tool_descriptions.len() < 2
        {
            return Err(OnnxRouterError::InvalidManifest(
                "embedded option descriptions are incomplete".into(),
            ));
        }
        Ok(descriptions)
    }
}

pub struct OptionMarkerVerifier {
    manifest: VerifierArtifactManifest,
    descriptions: OptionDescriptions,
    tokenizer: Tokenizer,
    session: Mutex<ort::session::Session>,
    _environment: Arc<ort::environment::Environment>,
    mask_token_id: u32,
    trigger: VerifierTrigger,
    top_k: usize,
    noul_threshold: f32,
    rerank_margin: f32,
}

impl OptionMarkerVerifier {
    pub fn load_from_manifest(manifest_path: &Path) -> Result<Option<Self>, OnnxRouterError> {
        if !manifest_path.exists() {
            return Ok(None);
        }
        let text = std::fs::read_to_string(manifest_path)?;
        let manifest = VerifierArtifactManifest::from_json(&text)?;
        let manifest_dir = manifest_path.parent().unwrap_or_else(|| Path::new("."));
        let onnx_path = resolve_artifact_path(manifest_dir, &manifest.onnx);
        let tokenizer_path = resolve_artifact_path(manifest_dir, &manifest.tokenizer);
        if !onnx_path.exists() {
            return Err(OnnxRouterError::Io(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!("option-marker ONNX model not found at {}", onnx_path.display()),
            )));
        }
        if !tokenizer_path.exists() {
            return Err(OnnxRouterError::Io(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!("option-marker tokenizer not found at {}", tokenizer_path.display()),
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
        let mask_token_id = tokenizer.token_to_id("[MASK]").ok_or_else(|| {
            OnnxRouterError::Tokenizer("option-marker tokenizer has no [MASK] token".into())
        })?;

        let environment = shared_environment(manifest_dir)?;
        let providers = execution_providers_for("ARTCRAFT_MCP_SYSTEM1_VERIFIER_PROVIDER")?;
        let mut builder = ort::session::Session::builder(&environment)?
            .with_optimization_level(ort::session::builder::GraphOptimizationLevel::All)
            .map_err(|error| OnnxRouterError::Ort(error.into()))?
            .with_intra_threads(configured_intra_threads())
            .map_err(|error| OnnxRouterError::Ort(error.into()))?;
        if !providers.is_empty() {
            builder = builder.with_execution_providers(providers).map_err(|error| OnnxRouterError::Ort(error.into()))?;
        }
        let session = builder.commit_from_file(&onnx_path)?;
        let descriptions = OptionDescriptions::embedded()?;
        if descriptions.choice_question != manifest.choice_question
            || descriptions.noul_question != manifest.noul_question
        {
            return Err(OnnxRouterError::InvalidManifest(
                "embedded option-description questions do not match the verifier artifact manifest".into(),
            ));
        }

        Ok(Some(Self {
            manifest,
            descriptions,
            tokenizer,
            session: Mutex::new(session),
            _environment: environment,
            mask_token_id,
            trigger: VerifierTrigger::configured(),
            top_k: configured_usize("ARTCRAFT_MCP_SYSTEM1_VERIFIER_TOP_K", DEFAULT_VERIFIER_TOP_K),
            noul_threshold: configured_f32(
                "ARTCRAFT_MCP_SYSTEM1_VERIFIER_NOUL_THRESHOLD",
                DEFAULT_NOUL_THRESHOLD,
            ),
            rerank_margin: configured_f32(
                "ARTCRAFT_MCP_SYSTEM1_VERIFIER_RERANK_MARGIN",
                DEFAULT_RERANK_MARGIN,
            ),
        }))
    }

    /// Verify a retriever decision. Errors are deliberately returned to the
    /// caller, which fails open to the unmodified retrieval result; this is a
    /// verifier, not the deterministic abuse-prevention layer.
    pub fn verify_decision(&self, query: &str, decision: &RouteDecision) -> Result<RouteDecision, OnnxRouterError> {
        if self.trigger == VerifierTrigger::Off || decision.candidates.len() < 2 {
            return Ok(decision.clone());
        }
        let uncertain = decision.fallback
            || decision.top1_confidence < TOP1_CONFIDENCE_THRESHOLD
            || decision.confidence_margin < CONFIDENCE_MARGIN_THRESHOLD;
        if self.trigger == VerifierTrigger::Uncertain && !uncertain {
            return Ok(decision.clone());
        }

        let started = Instant::now();
        let candidate_count = decision.candidates.len().min(self.top_k).max(2);
        let mut tool_options = Vec::new();
        for candidate in decision.candidates.iter().take(candidate_count) {
            let Some(description) = self.descriptions.tool_descriptions.get(&candidate.name) else {
                return Ok(decision.clone());
            };
            tool_options.push((candidate.name.clone(), description.clone()));
        }
        if tool_options.len() < 2 {
            return Ok(decision.clone());
        }

        let mut option_texts: Vec<String> = tool_options.iter().map(|(_, description)| description.clone()).collect();
        option_texts.push(self.descriptions.valid_description.clone());
        option_texts.push(self.descriptions.invalid_description.clone());
        // Choice and Noul deliberately use the same question so both decision
        // groups can share one encoder pass without train/inference premise drift.
        let question = &self.descriptions.choice_question;
        let packed = pack_sequence(question, query, &option_texts, self.manifest.digit_split);
        let prepared = self.prepare_inputs(&packed, option_texts.len())?;
        let logits = self.run_inputs(&prepared)?;
        if logits.len() != option_texts.len() || logits.iter().any(|value| !value.is_finite()) {
            return Err(OnnxRouterError::InvalidManifest(format!(
                "option_logits length {} does not match {} finite options",
                logits.len(),
                option_texts.len()
            )));
        }

        let tool_count = tool_options.len();
        let choice_temperature = self.effective_temperature(
            query,
            &logits[..tool_count],
            self.manifest.choice_temperature,
            self.manifest.choice_calibration_map.as_ref(),
        );
        let noul_temperature = self.effective_temperature(
            query,
            &logits[tool_count..],
            self.manifest.noul_temperature,
            self.manifest.noul_calibration_map.as_ref(),
        );
        let tool_probabilities = softmax(&logits[..tool_count], choice_temperature);
        let noul_probabilities = softmax(&logits[tool_count..], noul_temperature);
        if noul_probabilities.len() != 2 {
            return Err(OnnxRouterError::InvalidManifest(
                "Noul verifier group must contain exactly valid and invalid options".into(),
            ));
        }
        let valid_probability = noul_probabilities[0];
        let mut verified = decision.clone();
        verified.latency += started.elapsed();

        // Invalid-scope rejection is fail-closed once this verifier has produced
        // a valid typed answer. A malformed tensor/model error above remains
        // fail-open to the retriever, per Jev's service-failure contract.
        if valid_probability < self.noul_threshold {
            verified.candidates.clear();
            verified.top1_confidence = 0.0;
            verified.confidence_margin = 0.0;
            verified.fallback = true;
            return Ok(verified);
        }

        let mut ranked: Vec<(usize, f32)> = tool_probabilities.iter().copied().enumerate().collect();
        ranked.sort_by(|left, right| right.1.total_cmp(&left.1).then(left.0.cmp(&right.0)));
        let verifier_margin = ranked
            .first()
            .zip(ranked.get(1))
            .map(|(first, second)| (first.1 - second.1).max(0.0))
            .unwrap_or(1.0);
        if verifier_margin < self.rerank_margin {
            return Ok(verified);
        }

        // TypeSafe/Von confidence is normalized margin above chance:
        // (K * pmax - 1) / (K - 1), not raw softmax mass. Raw mass is lower
        // merely because more candidates are present, which would make K
        // expansion look less confident even when relative separation is unchanged.
        let verifier_confidence = margin_confidence(&tool_probabilities);
        let mut reordered: Vec<ScoredTool> = Vec::with_capacity(decision.candidates.len());
        for (index, probability) in ranked {
            let mut candidate = decision.candidates[index].clone();
            candidate.probability = probability;
            reordered.push(candidate);
        }
        reordered.extend(decision.candidates.iter().skip(tool_count).cloned());
        verified.candidates = reordered;
        verified.top1_confidence = verifier_confidence;
        verified.confidence_margin = verifier_margin;
        verified.fallback = verified.top1_confidence < TOP1_CONFIDENCE_THRESHOLD;
        Ok(verified)
    }

    fn effective_temperature(
        &self,
        query: &str,
        logits: &[f32],
        fallback: f32,
        calibration_map: Option<&TemperatureCalibrationMap>,
    ) -> f32 {
        let Some(map) = calibration_map else {
            return fallback;
        };
        let probabilities = softmax(logits, 1.0);
        if probabilities.len() < 2 {
            return fallback;
        }
        let token_count = self
            .tokenizer
            .encode(query, false)
            .map(|encoding| encoding.get_ids().len().max(1))
            .unwrap_or(1);
        temperature_from_map(logits, token_count, map)
    }

    fn prepare_inputs(&self, packed: &str, expected_options: usize) -> Result<PreparedVerifierInputs, OnnxRouterError> {
        let encoding = self
            .tokenizer
            .encode(packed, true)
            .map_err(|error| OnnxRouterError::Tokenizer(error.to_string()))?;
        let ids: Vec<i64> = encoding.get_ids().iter().map(|id| i64::from(*id)).collect();
        let length = ids.len();
        if length == 0 {
            return Err(OnnxRouterError::Tokenizer("packed verifier sequence is empty".into()));
        }
        let positions: Vec<i64> = encoding
            .get_ids()
            .iter()
            .enumerate()
            .filter_map(|(index, id)| (*id == self.mask_token_id).then_some(index as i64))
            .collect();
        if positions.len() != expected_options {
            return Err(OnnxRouterError::Tokenizer(format!(
                "packed sequence has {} option markers, expected {}",
                positions.len(),
                expected_options
            )));
        }
        let (position_ids, full_mask, sliding_mask) = independent_option_inputs(
            length,
            &positions,
            self.manifest.sliding_window.unwrap_or(64) as i64,
        );
        Ok(PreparedVerifierInputs {
            length,
            ids,
            positions,
            position_ids,
            full_mask,
            sliding_mask,
        })
    }

    fn run_inputs(&self, prepared: &PreparedVerifierInputs) -> Result<Vec<f32>, OnnxRouterError> {
        let length = prepared.length as i64;
        let option_count = prepared.positions.len() as i64;
        let input_ids = ort::value::Tensor::from_array((vec![1_i64, length], prepared.ids.clone()))?;
        let position_ids = ort::value::Tensor::from_array((vec![1_i64, length], prepared.position_ids.clone()))?;
        let mask_positions = ort::value::Tensor::from_array((vec![option_count], prepared.positions.clone()))?;
        let mask_shape = vec![1_i64, 1_i64, length, length];
        let full_mask = ort::value::Tensor::from_array((mask_shape.clone(), prepared.full_mask.clone()))?;
        let sliding_mask = ort::value::Tensor::from_array((mask_shape, prepared.sliding_mask.clone()))?;
        let mut session = self.session.lock().map_err(|_| OnnxRouterError::LockPoisoned)?;
        let outputs = session.run(ort::inputs![
            "input_ids" => input_ids,
            "full_mask" => full_mask,
            "sliding_mask" => sliding_mask,
            "position_ids" => position_ids,
            "mask_positions" => mask_positions,
        ])?;
        let value = outputs.get("option_logits").ok_or_else(|| {
            OnnxRouterError::InvalidManifest("verifier output option_logits is missing".into())
        })?;
        let (shape, data) = value.try_extract_tensor::<f32>()?;
        if shape.len() != 1 || shape[0] != option_count || data.len() < prepared.positions.len() {
            return Err(OnnxRouterError::InvalidManifest(format!(
                "option_logits shape {} does not match {} options",
                shape,
                prepared.positions.len()
            )));
        }
        Ok(data[..prepared.positions.len()].to_vec())
    }
}

struct PreparedVerifierInputs {
    length: usize,
    ids: Vec<i64>,
    positions: Vec<i64>,
    position_ids: Vec<i64>,
    full_mask: Vec<f32>,
    sliding_mask: Vec<f32>,
}

fn temperature_from_map(logits: &[f32], token_count: usize, map: &TemperatureCalibrationMap) -> f32 {
    let probabilities = softmax(logits, 1.0);
    if probabilities.len() < 2 {
        return map.bias.clamp(map.lo, map.hi);
    }
    let entropy = -probabilities
        .iter()
        .map(|probability| *probability * probability.max(1e-12).ln())
        .sum::<f32>()
        / (probabilities.len() as f32).ln();
    let raw = map.bias
        + map.entropy * entropy
        + map.log_tokens * ((token_count.max(1) as f32).log10() / 4.0)
        + map.n_options * (probabilities.len() as f32 / 8.0);
    raw.clamp(map.lo, map.hi)
}

fn margin_confidence(probabilities: &[f32]) -> f32 {
    let count = probabilities.len();
    if count <= 1 {
        return 1.0;
    }
    let maximum = probabilities.iter().copied().fold(0.0, f32::max);
    ((count as f32 * maximum - 1.0) / (count as f32 - 1.0)).clamp(0.0, 1.0)
}

fn configured_usize(variable: &str, default: usize) -> usize {
    std::env::var(variable)
        .ok()
        .and_then(|value| value.parse::<usize>().ok())
        .filter(|value| *value >= 2)
        .unwrap_or(default)
}

fn configured_f32(variable: &str, default: f32) -> f32 {
    std::env::var(variable)
        .ok()
        .and_then(|value| value.parse::<f32>().ok())
        .filter(|value| value.is_finite())
        .unwrap_or(default)
}

pub fn softmax(logits: &[f32], temperature: f32) -> Vec<f32> {
    if logits.is_empty()
        || logits.iter().any(|value| !value.is_finite())
        || !temperature.is_finite()
        || temperature <= 0.0
    {
        return Vec::new();
    }
    let scaled: Vec<f32> = logits.iter().map(|value| *value / temperature).collect();
    let maximum = scaled.iter().copied().fold(f32::NEG_INFINITY, f32::max);
    let denominator: f32 = scaled.iter().map(|value| (*value - maximum).exp()).sum();
    scaled.iter().map(|value| (*value - maximum).exp() / denominator).collect()
}

fn neutralise_specials(text: &str) -> String {
    let mut text = text.to_string();
    for special in ["[MASK]", "[SEP]"] {
        if text.contains(special) {
            let replacement = format!("{}\u{200d}{}", &special[..1], &special[1..]);
            text = text.replace(special, &replacement);
        }
    }
    text
}

fn split_digits(text: &str) -> String {
    let mut output = String::with_capacity(text.len());
    let mut previous_was_digit = false;
    for character in text.chars() {
        let is_digit = character.is_numeric();
        if is_digit && previous_was_digit {
            output.push(' ');
        }
        output.push(character);
        previous_was_digit = is_digit;
    }
    output
}

pub fn pack_sequence(question: &str, state: &str, options: &[String], digit_split: bool) -> String {
    let state = neutralise_specials(state);
    let question = neutralise_specials(question);
    let options: Vec<String> = options.iter().map(|option| neutralise_specials(option)).collect();
    let prefix = if question.trim().is_empty() {
        state.trim().to_string()
    } else {
        format!("{} {}", question.trim(), state.trim()).trim().to_string()
    };
    let packed_options = options
        .iter()
        .map(|option| format!("[MASK] {}", option.trim()))
        .collect::<Vec<_>>()
        .join(" ");
    let packed = format!("{} [SEP] {}", prefix, packed_options);
    if digit_split { split_digits(&packed) } else { packed }
}

fn independent_option_inputs(
    length: usize,
    positions: &[i64],
    sliding_window: i64,
) -> (Vec<i64>, Vec<f32>, Vec<f32>) {
    let mut position_ids: Vec<i64> = (0..length as i64).collect();
    let mut option_ids = vec![-1_i64; length];
    let last_content = length as i64 - 1;
    let prefix_length = positions.first().copied().unwrap_or(0);
    for (index, start) in positions.iter().copied().enumerate() {
        let end = positions.get(index + 1).copied().unwrap_or(last_content);
        for raw_position in start..end {
            let usize_position = raw_position as usize;
            if usize_position < length {
                option_ids[usize_position] = index as i64;
                position_ids[usize_position] = prefix_length + raw_position - start;
            }
        }
    }

    let cells = length * length;
    let mut full_mask = vec![f32::MIN; cells];
    let mut sliding_mask = vec![f32::MIN; cells];
    for query in 0..length {
        for key in 0..length {
            let query_option = option_ids[query];
            let key_option = option_ids[key];
            let mut allowed = (query_option == -1 && key_option == -1)
                || (query_option != -1 && (key_option == -1 || key_option == query_option));
            if query == key {
                allowed = true;
            }
            if allowed {
                full_mask[query * length + key] = 0.0;
            }
            let local = (position_ids[query] - position_ids[key]).abs() <= sliding_window;
            if allowed && local || query == key {
                sliding_mask[query * length + key] = 0.0;
            }
        }
    }
    (position_ids, full_mask, sliding_mask)
}

pub fn verifier_manifest_candidates(executable_dir: Option<&Path>) -> Vec<std::path::PathBuf> {
    let relative = std::path::PathBuf::from("artifacts/router/modernbert_von_verifier.int8.onnx.manifest.json");
    let mut candidates = vec![relative.clone()];
    if let Some(directory) = executable_dir {
        for base in [Some(directory), directory.parent()].into_iter().flatten() {
            candidates.push(base.join(&relative));
        }
    }
    candidates
}

pub fn load_configured_verifier() -> Option<OptionMarkerVerifier> {
    if VerifierTrigger::configured() == VerifierTrigger::Off {
        return None;
    }
    let candidates: Vec<std::path::PathBuf> = if let Ok(path) = std::env::var("ARTCRAFT_MCP_SYSTEM1_VERIFIER_MANIFEST") {
        vec![std::path::PathBuf::from(path)]
    } else {
        let executable_dir = std::env::current_exe()
            .ok()
            .and_then(|path| path.parent().map(|parent| parent.to_path_buf()));
        verifier_manifest_candidates(executable_dir.as_deref())
    };
    for path in candidates {
        match OptionMarkerVerifier::load_from_manifest(&path) {
            Ok(Some(verifier)) => {
                tracing::info!("loaded System 1 Von option-marker verifier from {}", path.display());
                return Some(verifier);
            }
            Ok(None) => {}
            Err(error) => {
                tracing::warn!("failed to load System 1 verifier artifact {}: {error}", path.display());
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn manifest_accepts_option_marker_contract() {
        let manifest = VerifierArtifactManifest::from_json(
            r#"{
                "onnx":"verifier.onnx",
                "tokenizer":"tokenizer.json",
                "inputs":["input_ids","full_mask","sliding_mask","position_ids","mask_positions"],
                "outputs":["option_logits"],
                "autoregressive":false,
                "independent_options":true,
                "digit_split":true,
                "sliding_window":64,
                "max_length":512,
                "max_position_embeddings":512,
                "choice_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_option_ids":["valid","invalid"]
            }"#,
        )
        .expect("valid verifier contract parses");
        assert_eq!(manifest.sliding_window, Some(64));
        assert_eq!(manifest.choice_temperature, 1.0);
        assert_eq!(manifest.noul_temperature, 1.0);
    }

    #[test]
    fn manifest_rejects_fixed_classifier_contract() {
        let result = VerifierArtifactManifest::from_json(
            r#"{
                "onnx":"router.onnx",
                "tokenizer":"tokenizer.json",
                "inputs":["input_ids","attention_mask"],
                "outputs":["choice_logits","noul_logits"],
                "autoregressive":false,
                "independent_options":true,
                "digit_split":true,
                "sliding_window":64,
                "max_length":512,
                "max_position_embeddings":512,
                "choice_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_option_ids":["valid","invalid"]
            }"#,
        );
        assert!(result.is_err());
    }


    #[test]
    fn manifest_rejects_nonpositive_temperature() {
        let result = VerifierArtifactManifest::from_json(
            r#"{
                "onnx":"verifier.onnx",
                "tokenizer":"tokenizer.json",
                "inputs":["input_ids","full_mask","sliding_mask","position_ids","mask_positions"],
                "outputs":["option_logits"],
                "autoregressive":false,
                "independent_options":true,
                "digit_split":true,
                "sliding_window":64,
                "max_length":512,
                "max_position_embeddings":512,
                "choice_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_option_ids":["valid","invalid"],
                "choice_temperature":0.0,
                "noul_temperature":1.0
            }"#,
        );
        assert!(result.is_err());
    }

    #[test]
    fn softmax_temperature_preserves_rank_but_flattens_distribution() {
        let sharp = softmax(&[4.0, 2.0, 0.0], 1.0);
        let flat = softmax(&[4.0, 2.0, 0.0], 4.0);
        assert!(sharp[0] > flat[0]);
        assert!(flat[0] > flat[1] && flat[1] > flat[2]);
        assert!((flat.iter().sum::<f32>() - 1.0).abs() < 0.0001);
    }

    #[test]
    fn margin_confidence_matches_typesafe_normalized_confidence() {
        assert!((margin_confidence(&[0.5, 0.2, 0.2, 0.1]) - 0.33333334).abs() < 0.0001);
        assert!((margin_confidence(&[0.25, 0.25, 0.25, 0.25])).abs() < 0.0001);
        assert!((margin_confidence(&[1.0, 0.0]) - 1.0).abs() < 0.0001);
    }

    #[test]
    fn input_conditioned_temperature_matches_von_feature_formula() {
        let map = TemperatureCalibrationMap {
            bias: 2.0,
            entropy: 0.5,
            log_tokens: 0.25,
            n_options: 0.0,
            lo: 0.3,
            hi: 12.0,
        };
        // Uniform four-way logits have normalized entropy exactly one;
        // 100 state tokens contribute log10(100)/4 * 0.25 = 0.125.
        let temperature = temperature_from_map(&[1.0, 1.0, 1.0, 1.0], 100, &map);
        assert!((temperature - 2.625).abs() < 0.0001);
        let clamped = temperature_from_map(&[1.0, 1.0, 1.0, 1.0], 100, &TemperatureCalibrationMap { bias: 99.0, ..map });
        assert_eq!(clamped, 12.0);
    }

    #[test]
    fn manifest_accepts_input_conditioned_temperature_maps() {
        let manifest = VerifierArtifactManifest::from_json(
            r#"{
                "onnx":"verifier.onnx",
                "tokenizer":"tokenizer.json",
                "inputs":["input_ids","full_mask","sliding_mask","position_ids","mask_positions"],
                "outputs":["option_logits"],
                "autoregressive":false,
                "independent_options":true,
                "digit_split":true,
                "sliding_window":64,
                "max_length":512,
                "max_position_embeddings":512,
                "choice_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_question":"Which ArtCraft tool, if any, fits this request?",
                "noul_option_ids":["valid","invalid"],
                "choice_calibration_map":{"bias":1.9,"entropy":-0.2,"log_tokens":0.1,"n_options":0.0,"lo":0.3,"hi":12.0},
                "noul_calibration_map":{"bias":2.3,"entropy":0.0,"log_tokens":0.0,"n_options":0.0,"lo":0.3,"hi":12.0}
            }"#,
        )
        .expect("input-conditioned calibration maps parse");
        assert_eq!(manifest.choice_calibration_map.expect("choice map").bias, 1.9);
    }

    #[test]
    fn pack_sequence_places_one_mask_before_each_neutralised_option() {
        let packed = pack_sequence(
            "Which tool?",
            "use [MASK] literally in 2026",
            &["make images [SEP]".to_string(), "make video".to_string()],
            true,
        );
        assert_eq!(packed.matches("[MASK]").count(), 2);
        assert!(packed.contains("2 0 2 6"));
        assert!(packed.contains("[\u{200d}MASK]"));
        assert!(packed.contains("[\u{200d}SEP]"));
    }


    fn mask_bits(mask: &[f32]) -> String {
        mask.iter().map(|value| if *value == 0.0 { '1' } else { '0' }).collect()
    }

    #[test]
    fn real_verifier_inputs_and_logits_match_python_fixture() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let manifest_path = root.join("artifacts/router/modernbert_von_verifier.int8.onnx.manifest.json");
        if !manifest_path.exists() {
            match std::env::var("ARTCRAFT_MCP_SYSTEM1_VERIFIER_REQUIRED").as_deref() {
                Ok("1") => panic!("required verifier artifact is missing: {}", manifest_path.display()),
                Ok("") | Err(_) => {
                    eprintln!(
                        "skipping verifier parity fixture: large local artifact manifest is not present \
                         (set ARTCRAFT_MCP_SYSTEM1_VERIFIER_REQUIRED=1 to require it)"
                    );
                    return;
                }
                Ok(value) => panic!(
                    "ARTCRAFT_MCP_SYSTEM1_VERIFIER_REQUIRED must be unset, empty, or 1; got {value:?}"
                ),
            }
        }
        let verifier = OptionMarkerVerifier::load_from_manifest(&manifest_path)
            .expect("verifier artifact should parse")
            .expect("verifier artifact should exist");
        let fixture: serde_json::Value = serde_json::from_str(include_str!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/von_verifier_python_fixture.json"
        )))
        .expect("python verifier fixture parses");
        let tool_ids: Vec<&str> = fixture["tool_ids"]
            .as_array()
            .expect("fixture tool ids")
            .iter()
            .map(|value| value.as_str().expect("tool id string"))
            .collect();
        let mut option_texts: Vec<String> = tool_ids
            .iter()
            .map(|tool_id| {
                verifier
                    .descriptions
                    .tool_descriptions
                    .get(*tool_id)
                    .unwrap_or_else(|| panic!("missing embedded description for {tool_id}"))
                    .clone()
            })
            .collect();
        option_texts.push(verifier.descriptions.valid_description.clone());
        option_texts.push(verifier.descriptions.invalid_description.clone());
        let packed = pack_sequence(
            fixture["question"].as_str().expect("fixture question"),
            fixture["query"].as_str().expect("fixture query"),
            &option_texts,
            true,
        );
        assert_eq!(packed, fixture["packed"].as_str().expect("fixture packed"));
        let prepared = verifier
            .prepare_inputs(&packed, option_texts.len())
            .expect("fixture input preparation succeeds");
        let expected_ids: Vec<i64> = fixture["input_ids"]
            .as_array()
            .expect("fixture input ids")
            .iter()
            .map(|value| value.as_i64().expect("input id integer"))
            .collect();
        let expected_positions: Vec<i64> = fixture["mask_positions"]
            .as_array()
            .expect("fixture mask positions")
            .iter()
            .map(|value| value.as_i64().expect("mask position integer"))
            .collect();
        let expected_position_ids: Vec<i64> = fixture["position_ids"]
            .as_array()
            .expect("fixture position ids")
            .iter()
            .map(|value| value.as_i64().expect("position id integer"))
            .collect();
        assert_eq!(prepared.ids, expected_ids);
        assert_eq!(prepared.positions, expected_positions);
        assert_eq!(prepared.position_ids, expected_position_ids);
        assert_eq!(mask_bits(&prepared.full_mask), fixture["full_mask_bits"].as_str().expect("full bits"));
        assert_eq!(
            mask_bits(&prepared.sliding_mask),
            fixture["sliding_mask_bits"].as_str().expect("sliding bits")
        );

        let logits = verifier.run_inputs(&prepared).expect("fixture verifier inference succeeds");
        let expected_logits: Vec<f32> = fixture["expected_logits"]
            .as_array()
            .expect("fixture logits")
            .iter()
            .map(|value| value.as_f64().expect("logit float") as f32)
            .collect();
        assert_eq!(logits.len(), expected_logits.len());
        for (index, (actual, expected)) in logits.iter().zip(expected_logits.iter()).enumerate() {
            assert!(
                (actual - expected).abs() <= 0.01,
                "logit {index} diverged: actual={actual} expected={expected}"
            );
        }
    }

    #[test]
    fn independent_positions_reset_for_each_option() {
        let positions = vec![4_i64, 8_i64];
        let (position_ids, full_mask, sliding_mask) = independent_option_inputs(12, &positions, 2);
        assert_eq!(position_ids[4], 4);
        assert_eq!(position_ids[7], 7);
        assert_eq!(position_ids[8], 4);
        assert_eq!(position_ids[10], 6);
        assert_eq!(full_mask[4 * 12 + 8], f32::MIN, "option 0 must not attend to option 1");
        assert_eq!(full_mask[8 * 12 + 4], f32::MIN, "option 1 must not attend to option 0");
        assert_eq!(full_mask[8 * 12], 0.0, "options retain prefix attention");
        assert_eq!(sliding_mask[11], f32::MIN, "sliding mask applies reset local positions");
    }
}

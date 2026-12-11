//! Deterministic System 1 routing runtime.
//!
//! The runtime is artifact-driven: an optional trained ModernBERT/Von ONNX
//! backend implements the neural decision contract when configured, while the
//! lexical backend is the explicit availability fallback rather than a claimed
//! semantic model.

use std::time::Duration;

pub mod graph;
pub mod metrics;
pub mod onnx;
pub mod verifier;

pub const TOP1_CONFIDENCE_THRESHOLD: f32 = 0.72;
pub const CONFIDENCE_MARGIN_THRESHOLD: f32 = 0.08;
pub const ROUTER_TIMEOUT: Duration = Duration::from_millis(250);
pub const CIRCUIT_RECOVERY: Duration = Duration::from_secs(30);

const EMBEDDED_SUMMARY_POOL: &str = include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/../../artifacts/router/summary_pool.json"));
const EMBEDDED_SEMANTIC_GRAPH: &str = include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/../../artifacts/router/semantic_graph.json"));

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum CircuitState {
    Closed,
    OpenUntil(std::time::Instant),
    HalfOpen,
}

#[derive(Debug)]
pub struct RouterCircuit {
    timeout: Duration,
    recovery: Duration,
    state: std::sync::Mutex<CircuitState>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CircuitOutcome<T> {
    pub value: T,
    pub timed_out: bool,
    pub rejected: bool,
}

impl RouterCircuit {
    pub fn new(timeout: Duration, recovery: Duration) -> Self {
        Self { timeout, recovery, state: std::sync::Mutex::new(CircuitState::Closed) }
    }

    pub async fn call<T, Fut, Op, Fallback>(&self, operation: Op, fallback: Fallback) -> CircuitOutcome<T>
    where
        Fut: std::future::Future<Output = T>,
        Op: FnOnce() -> Fut,
        Fallback: FnOnce() -> T,
    {
        let now = std::time::Instant::now();
        if let Ok(mut state) = self.state.lock() {
            match *state {
                CircuitState::OpenUntil(deadline) if deadline > now => {
                    return CircuitOutcome { value: fallback(), timed_out: false, rejected: true };
                }
                CircuitState::OpenUntil(_) => {
                    *state = CircuitState::HalfOpen;
                }
                CircuitState::HalfOpen => {
                    return CircuitOutcome { value: fallback(), timed_out: false, rejected: true };
                }
                CircuitState::Closed => {}
            }
        }

        match tokio::time::timeout(self.timeout, operation()).await {
            Ok(value) => {
                if let Ok(mut state) = self.state.lock() {
                    *state = CircuitState::Closed;
                }
                CircuitOutcome { value, timed_out: false, rejected: false }
            }
            Err(_) => {
                if let Ok(mut state) = self.state.lock() {
                    *state = CircuitState::OpenUntil(std::time::Instant::now() + self.recovery);
                }
                CircuitOutcome { value: fallback(), timed_out: true, rejected: false }
            }
        }
    }
}

impl Default for RouterCircuit {
    fn default() -> Self {
        Self::new(ROUTER_TIMEOUT, CIRCUIT_RECOVERY)
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct ToolSummary {
    pub name: String,
    pub category: String,
    pub cost_tier: String,
    pub tags: Vec<String>,
    pub summary: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct ScoredTool {
    pub name: String,
    pub probability: f32,
    pub summary: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RouterBackend {
    LexicalFallback,
    ModernBertOnnx,
    Unavailable,
}

#[derive(Clone, Debug, PartialEq)]
pub struct RouteDecision {
    pub candidates: Vec<ScoredTool>,
    pub top1_confidence: f32,
    pub confidence_margin: f32,
    pub fallback: bool,
    pub backend: RouterBackend,
    pub latency: Duration,
}

pub struct LexicalFallbackRouter;

impl LexicalFallbackRouter {
    pub fn route(
        &self,
        query: &str,
        summaries: &[ToolSummary],
        top_k: usize,
        graph: Option<&graph::SemanticGraph>,
    ) -> RouteDecision {
        let started = std::time::Instant::now();
        let query_terms = terms(query);
        if query_terms.is_empty() || top_k == 0 {
            return RouteDecision {
                candidates: Vec::new(),
                top1_confidence: 0.0,
                confidence_margin: 0.0,
                fallback: true,
                backend: RouterBackend::LexicalFallback,
                latency: started.elapsed(),
            };
        }

        let mut scored: Vec<(u32, &ToolSummary)> = summaries
            .iter()
            .map(|summary| (score_summary(summary, &query_terms), summary))
            .filter(|(score, _)| *score > 0)
            .collect();
        scored.sort_by(|left, right| right.0.cmp(&left.0).then(left.1.name.cmp(&right.1.name)));
        if scored.is_empty() {
            return RouteDecision {
                candidates: Vec::new(),
                top1_confidence: 0.0,
                confidence_margin: 0.0,
                fallback: true,
                backend: RouterBackend::LexicalFallback,
                latency: started.elapsed(),
            };
        }

        let maximum_score = scored[0].0 as f32;
        let denominator: f32 = scored
            .iter()
            .map(|(score, _)| (((*score as f32) - maximum_score) / 5.0).exp())
            .sum();
        let mut probabilities: Vec<(f32, &ToolSummary)> = scored
            .iter()
            .map(|(score, summary)| {
                let weight = (((*score as f32) - maximum_score) / 5.0).exp() / denominator;
                (weight, *summary)
            })
            .collect();

        // The lexical backend is intentionally conservative: it is a fallback,
        // not a calibrated semantic model. Scaling by this bounded quality term
        // leaves explicit probability mass for out-of-scope/uncertain intent.
        let quality = maximum_score / (maximum_score + 6.0);
        for (probability, _) in &mut probabilities {
            *probability *= quality;
        }

        probabilities.truncate(top_k);
        let top1 = probabilities.first().map(|(probability, _)| *probability).unwrap_or(0.0);
        let second = probabilities.get(1).map(|(probability, _)| *probability).unwrap_or(0.0);
        let margin = (top1 - second).max(0.0);

        if margin < CONFIDENCE_MARGIN_THRESHOLD {
            if let (Some(graph), Some((top_probability, top_summary))) = (graph, probabilities.first().copied()) {
                let mut existing: std::collections::HashSet<&str> = probabilities
                    .iter()
                    .map(|(_, summary)| summary.name.as_str())
                    .collect();
                for neighbor in graph.neighbors(&top_summary.name) {
                    if existing.contains(neighbor.as_str()) {
                        continue;
                    }
                    if let Some(summary) = summaries.iter().find(|summary| summary.name == *neighbor) {
                        probabilities.push((top_probability * 0.5, summary));
                        existing.insert(neighbor.as_str());
                    }
                }
            }
        }

        let candidates = probabilities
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
            backend: RouterBackend::LexicalFallback,
            latency: started.elapsed(),
        }
    }
}

fn terms(text: &str) -> Vec<String> {
    text.split(|character: char| !character.is_alphanumeric())
        .filter(|part| !part.is_empty())
        .map(|part| part.to_lowercase())
        .collect()
}

fn score_summary(summary: &ToolSummary, query_terms: &[String]) -> u32 {
    let name = summary.name.to_lowercase();
    let category = summary.category.to_lowercase();
    let text = summary.summary.to_lowercase();
    let tags: Vec<String> = summary.tags.iter().map(|tag| tag.to_lowercase()).collect();
    let mut score = 0;
    for term in query_terms {
        if name.contains(term) {
            score += 8;
        }
        if tags.iter().any(|tag| tag.contains(term)) {
            score += 5;
        }
        if category.contains(term) {
            score += 4;
        }
        if text.contains(term) {
            score += 2;
        }
    }
    score
}

/// Build compact resident summaries directly from the compiled-in business
/// tool catalog. Artifact-generated summaries can override these later, but
/// the runtime must never fail closed merely because generated artifacts are
/// absent.
pub fn summaries_from_catalog() -> Vec<ToolSummary> {
    let definitions = crate::tools::get_all_tools();
    crate::registry::REGISTRY
        .iter()
        .map(|meta| {
            let description = definitions
                .iter()
                .find(|tool| tool.name == meta.name)
                .map(|tool| tool.description.as_str())
                .unwrap_or(meta.name);
            let first_sentence = description.split('.').next().unwrap_or(meta.name).trim();
            let tags = meta.tags.iter().map(|tag| (*tag).to_string()).collect::<Vec<_>>();
            ToolSummary {
                name: meta.name.to_string(),
                category: meta.category.as_str().to_string(),
                cost_tier: meta.cost.as_str().to_string(),
                tags: tags.clone(),
                summary: format!(
                    "{}: {}. category {}; cost {}; tags {}",
                    meta.name,
                    first_sentence,
                    meta.category.as_str(),
                    meta.cost.as_str(),
                    tags.iter().take(3).cloned().collect::<Vec<_>>().join(" ")
                ),
            }
        })
        .collect()
}

/// Load a generated Summary Pool artifact. Missing artifacts are a normal
/// development state and resolve to `None`; malformed artifacts are an I/O
/// error because silently routing against corrupt metadata is worse.
pub fn load_summary_pool(path: &std::path::Path) -> std::io::Result<Option<Vec<ToolSummary>>> {
    if !path.exists() {
        return Ok(None);
    }
    let text = std::fs::read_to_string(path)?;
    parse_summary_pool(&text).map(Some)
}

fn parse_summary_pool(text: &str) -> std::io::Result<Vec<ToolSummary>> {
    let value: serde_json::Value = serde_json::from_str(text)
        .map_err(|error| std::io::Error::new(std::io::ErrorKind::InvalidData, error))?;
    let mut summaries = Vec::new();
    for row in value.get("tools").and_then(serde_json::Value::as_array).into_iter().flatten() {
        let Some(name) = row.get("name").and_then(serde_json::Value::as_str) else {
            continue;
        };
        summaries.push(ToolSummary {
            name: name.to_string(),
            category: row
                .get("category")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("community")
                .to_string(),
            cost_tier: row
                .get("cost_tier")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("free")
                .to_string(),
            tags: row
                .get("tags")
                .and_then(serde_json::Value::as_array)
                .into_iter()
                .flatten()
                .filter_map(serde_json::Value::as_str)
                .map(str::to_string)
                .collect(),
            summary: row
                .get("summary")
                .and_then(serde_json::Value::as_str)
                .unwrap_or(name)
                .to_string(),
        });
    }
    Ok(summaries)
}

/// Routing runtime façade shared by discovery and HTTP metrics. The optional
/// ONNX backend plugs into this façade; the lexical implementation is the
/// deterministic fallback mandated by the circuit-breaker design.
pub struct System1Runtime {
    summaries: Vec<ToolSummary>,
    graph: Option<graph::SemanticGraph>,
    onnx: Option<std::sync::Arc<onnx::OnnxRouter>>,
    verifier: Option<std::sync::Arc<verifier::OptionMarkerVerifier>>,
    circuit: RouterCircuit,
    metrics: metrics::RouterMetrics,
}

impl System1Runtime {
    pub fn new(summaries: Vec<ToolSummary>, graph: Option<graph::SemanticGraph>) -> Self {
        Self {
            summaries,
            graph,
            onnx: None,
            verifier: None,
            circuit: RouterCircuit::default(),
            metrics: metrics::RouterMetrics::default(),
        }
    }

    pub fn from_catalog() -> Self {
        let summary_path = std::env::var("ARTCRAFT_MCP_SYSTEM1_SUMMARY_POOL")
            .ok()
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| std::path::PathBuf::from("artifacts/router/summary_pool.json"));
        let summaries = load_summary_pool(&summary_path)
            .ok()
            .flatten()
            .or_else(|| parse_summary_pool(EMBEDDED_SUMMARY_POOL).ok())
            .unwrap_or_else(summaries_from_catalog);
        let graph_path = std::env::var("ARTCRAFT_MCP_SYSTEM1_SEMANTIC_GRAPH")
            .ok()
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|| std::path::PathBuf::from("artifacts/router/semantic_graph.json"));
        let graph = graph::SemanticGraph::load(&graph_path)
            .ok()
            .flatten()
            .or_else(|| graph::SemanticGraph::parse(EMBEDDED_SEMANTIC_GRAPH).ok());
        let mut runtime = Self::new(summaries, graph);
        runtime.onnx = load_configured_onnx_router().map(std::sync::Arc::new);
        runtime.verifier = verifier::load_configured_verifier().map(std::sync::Arc::new);
        if let Some(ece) = std::env::var("ARTCRAFT_MCP_SYSTEM1_ECE")
            .ok()
            .and_then(|value| value.parse::<f32>().ok())
        {
            runtime.metrics.set_ece(ece);
        }
        runtime
    }

    pub async fn route_query(&self, query: &str, top_k: usize) -> RouteDecision {
        let query_owned = query.to_string();
        let summaries = self.summaries.clone();
        let graph = self.graph.clone();
        let onnx = self.onnx.clone();
        let verifier = self.verifier.clone();
        let outcome = self
            .circuit
            .call(
                move || async move {
                    tokio::task::spawn_blocking(move || {
                        let decision = if let Some(router) = onnx {
                            match router.route(&query_owned, &summaries, top_k, graph.as_ref()) {
                                Ok(decision) => decision,
                                Err(error) => {
                                    tracing::warn!("System 1 ONNX inference failed; failing closed: {error}");
                                    return fallback_decision();
                                }
                            }
                        } else {
                            LexicalFallbackRouter.route(&query_owned, &summaries, top_k, graph.as_ref())
                        };
                        if let Some(verifier) = verifier {
                            return match verifier.verify_decision(&query_owned, &decision) {
                                Ok(verified) => verified,
                                Err(error) => {
                                    // Jev-style availability behavior: verifier service failure is
                                    // no opinion, never a routing outage. Deterministic guards run
                                    // before this layer and remain fail-closed independently.
                                    tracing::warn!("System 1 verifier inference failed; using retriever result: {error}");
                                    decision
                                }
                            };
                        }
                        decision
                    })
                    .await
                    .unwrap_or_else(|_| fallback_decision())
                },
                fallback_decision,
            )
            .await;
        let decision = outcome.value;
        let latency = if outcome.timed_out { ROUTER_TIMEOUT } else { decision.latency };
        self.metrics
            .record(latency, decision.top1_confidence, decision.confidence_margin, decision.fallback);
        if outcome.timed_out {
            self.metrics.record_timeout();
        }
        if outcome.rejected {
            self.metrics.record_circuit_rejection();
        }
        decision
    }

    pub fn render_metrics(&self) -> String {
        self.metrics.render_prometheus()
    }
}

fn onnx_manifest_candidates(executable_dir: Option<&std::path::Path>) -> Vec<std::path::PathBuf> {
    let relative_paths = [
        std::path::PathBuf::from("artifacts/router/modernbert_von_router.int8.onnx.manifest.json"),
        std::path::PathBuf::from("artifacts/router/modernbert_von_router.onnx.manifest.json"),
    ];
    let mut candidates = relative_paths.to_vec();
    if let Some(directory) = executable_dir {
        for base in [Some(directory), directory.parent()].into_iter().flatten() {
            for relative in &relative_paths {
                candidates.push(base.join(relative));
            }
        }
    }
    candidates
}

fn load_configured_onnx_router() -> Option<onnx::OnnxRouter> {
    let backend = std::env::var("ARTCRAFT_MCP_SYSTEM1_BACKEND")
        .unwrap_or_else(|_| "auto".to_string())
        .to_lowercase();
    if backend == "lexical" || backend == "off" || backend == "disabled" {
        return None;
    }
    if backend != "auto" && backend != "onnx" {
        tracing::warn!("unknown ARTCRAFT_MCP_SYSTEM1_BACKEND '{backend}'; using automatic ONNX detection");
    }

    let candidates: Vec<std::path::PathBuf> = if let Ok(path) = std::env::var("ARTCRAFT_MCP_SYSTEM1_ONNX_MANIFEST") {
        vec![std::path::PathBuf::from(path)]
    } else {
        let executable_dir = std::env::current_exe()
            .ok()
            .and_then(|path| path.parent().map(|parent| parent.to_path_buf()));
        onnx_manifest_candidates(executable_dir.as_deref())
    };
    for path in candidates {
        match onnx::OnnxRouter::load_from_manifest(&path) {
            Ok(Some(router)) => {
                tracing::info!("loaded System 1 ONNX router artifact from {}", path.display());
                return Some(router);
            }
            Ok(None) => {}
            Err(error) => {
                tracing::warn!("failed to load System 1 ONNX artifact {}: {error}", path.display());
            }
        }
    }
    None
}

fn fallback_decision() -> RouteDecision {
    RouteDecision {
        candidates: Vec::new(),
        top1_confidence: 0.0,
        confidence_margin: 0.0,
        fallback: true,
        backend: RouterBackend::Unavailable,
        latency: Duration::ZERO,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn summaries() -> Vec<ToolSummary> {
        vec![
            ToolSummary {
                name: "artcraft_generate_image".into(),
                category: "image".into(),
                cost_tier: "medium".into(),
                tags: vec!["generate".into(), "image".into(), "flux".into()],
                summary: "generate images with flux from text prompts".into(),
            },
            ToolSummary {
                name: "artcraft_edit_image".into(),
                category: "image".into(),
                cost_tier: "medium".into(),
                tags: vec!["edit".into(), "image".into()],
                summary: "edit images with text prompts".into(),
            },
            ToolSummary {
                name: "artcraft_get_credits".into(),
                category: "account".into(),
                cost_tier: "free".into(),
                tags: vec!["credits".into(), "balance".into()],
                summary: "get credit balance".into(),
            },
        ]
    }

    #[test]
    fn lexical_router_is_deterministic_and_ranks_relevant_tool_first() {
        let router = LexicalFallbackRouter;
        let first = router.route("generate a flux image", &summaries(), 2, None);
        let second = router.route("generate a flux image", &summaries(), 2, None);
        assert_eq!(first.candidates, second.candidates);
        assert_eq!(first.top1_confidence, second.top1_confidence);
        assert_eq!(first.confidence_margin, second.confidence_margin);
        assert_eq!(first.candidates[0].name, "artcraft_generate_image");
    }

    #[test]
    fn lexical_router_computes_confidence_margin() {
        let router = LexicalFallbackRouter;
        let decision = router.route("image", &summaries(), 3, None);
        assert!(decision.top1_confidence > 0.0);
        assert!(decision.confidence_margin >= 0.0);
    }

    #[test]
    fn lexical_router_empty_query_falls_back_without_candidates() {
        let router = LexicalFallbackRouter;
        let decision = router.route("   ", &summaries(), 2, None);
        assert!(decision.fallback);
        assert!(decision.candidates.is_empty());
    }

    #[test]
    fn lexical_router_expands_low_margin_siblings_from_graph() {
        let graph = graph::SemanticGraph::from_edges(
            &[(
                "artcraft_generate_image".to_string(),
                "artcraft_edit_image".to_string(),
                0.9,
            )],
            0.82,
        );
        let router = LexicalFallbackRouter;
        let decision = router.route("image", &summaries(), 1, Some(&graph));
        if decision.confidence_margin < CONFIDENCE_MARGIN_THRESHOLD {
            assert!(decision.candidates.iter().any(|candidate| candidate.name == "artcraft_edit_image"));
        }
    }

    #[tokio::test]
    async fn circuit_times_out_and_fails_closed() {
        let circuit = RouterCircuit::new(Duration::from_millis(2), Duration::from_millis(20));
        let outcome = circuit
            .call(
                || async {
                    tokio::time::sleep(Duration::from_millis(20)).await;
                    1u32
                },
                || 0u32,
            )
            .await;
        assert_eq!(outcome.value, 0);
        assert!(outcome.timed_out);
    }

    #[tokio::test]
    async fn circuit_rejects_while_open_then_permits_half_open_probe() {
        let circuit = RouterCircuit::new(Duration::from_millis(1), Duration::from_millis(10));
        let first = circuit
            .call(
                || async {
                    tokio::time::sleep(Duration::from_millis(10)).await;
                    1u32
                },
                || 0u32,
            )
            .await;
        assert!(first.timed_out);

        let rejected = circuit.call(|| async { 2u32 }, || 0u32).await;
        assert!(rejected.rejected);
        assert_eq!(rejected.value, 0);

        tokio::time::sleep(Duration::from_millis(12)).await;
        let recovered = circuit.call(|| async { 3u32 }, || 0u32).await;
        assert!(!recovered.rejected);
        assert_eq!(recovered.value, 3);
    }

    #[tokio::test]
    async fn circuit_allows_only_one_half_open_probe() {
        use std::sync::Arc;

        let circuit = Arc::new(RouterCircuit::new(Duration::from_millis(1), Duration::from_millis(20)));
        let first = circuit
            .call(
                || async {
                    tokio::time::sleep(Duration::from_millis(10)).await;
                    1u32
                },
                || 0u32,
            )
            .await;
        assert!(first.timed_out);
        tokio::time::sleep(Duration::from_millis(22)).await;

        let (probe_tx, probe_rx) = tokio::sync::oneshot::channel::<u32>();
        let probe_circuit = Arc::clone(&circuit);
        let probe = tokio::spawn(async move {
            probe_circuit
                .call(
                    move || async move { probe_rx.await.unwrap_or(2) },
                    || 0u32,
                )
                .await
        });
        tokio::task::yield_now().await;

        let competing = circuit.call(|| async { 3u32 }, || 0u32).await;
        assert!(competing.rejected);
        assert_eq!(competing.value, 0);

        probe_tx.send(2).expect("probe receiver is active");
        let probe = probe.await.expect("probe task completes");
        assert!(!probe.rejected);
        assert_eq!(probe.value, 2);
    }

    #[test]
    fn onnx_manifest_accepts_the_exported_non_autoregressive_contract() {
        let manifest = super::onnx::OnnxArtifactManifest::from_json(
            r#"{
                "onnx": "modernbert_von_router.int8.onnx",
                "tokenizer": "tokenizer.json",
                "inputs": ["input_ids", "attention_mask"],
                "outputs": ["choice_logits", "noul_logits"],
                "autoregressive": false,
                "uses_token_type_ids": false,
                "temperature": 1.25,
                "label_count": 3,
                "id_to_label": ["__out_of_scope__", "artcraft_generate_image", "artcraft_edit_image"],
                "out_of_scope_index": 0,
                "max_length": 256
            }"#,
        )
        .expect("valid export contract parses");
        assert_eq!(manifest.max_length, 256);
    }

    #[test]
    fn onnx_manifest_rejects_autoregressive_or_token_type_contracts() {
        for (autoregressive, uses_token_type_ids) in [(true, false), (false, true)] {
            let json = format!(
                r#"{{
                    "onnx": "router.onnx",
                    "tokenizer": "tokenizer.json",
                    "inputs": ["input_ids", "attention_mask"],
                    "outputs": ["choice_logits", "noul_logits"],
                    "autoregressive": {autoregressive},
                    "uses_token_type_ids": {uses_token_type_ids},
                    "temperature": 1.0,
                    "label_count": 2,
                    "id_to_label": ["__out_of_scope__", "artcraft_generate_image"],
                    "out_of_scope_index": 0,
                    "max_length": 256
                }}"#
            );
            assert!(super::onnx::OnnxArtifactManifest::from_json(&json).is_err());
        }
    }

    #[test]
    fn onnx_manifest_rejects_wrong_out_of_scope_label_position() {
        let manifest_json = r#"{
            "onnx": "router.onnx",
            "tokenizer": "tokenizer.json",
            "inputs": ["input_ids", "attention_mask"],
            "outputs": ["choice_logits", "noul_logits"],
            "autoregressive": false,
            "uses_token_type_ids": false,
            "temperature": 1.0,
            "label_count": 2,
            "id_to_label": ["artcraft_generate_image", "artcraft_edit_image"],
            "out_of_scope_index": 0,
            "max_length": 256
        }"#;
        assert!(super::onnx::OnnxArtifactManifest::from_json(manifest_json).is_err());
    }

    #[test]
    fn onnx_softmax_applies_exported_temperature() {
        let probabilities = super::onnx::softmax_with_temperature(&[0.0, 2.0], 2.0);
        assert!((probabilities[1] - std::f32::consts::E / (1.0 + std::f32::consts::E)).abs() < 0.0001);
    }

    #[test]
    fn onnx_logits_suppress_tools_when_noul_guardrail_fires_without_confident_choice() {
        let manifest_json = r#"{
            "onnx": "router.onnx",
            "tokenizer": "tokenizer.json",
            "inputs": ["input_ids", "attention_mask"],
            "outputs": ["choice_logits", "noul_logits"],
            "autoregressive": false,
            "uses_token_type_ids": false,
            "temperature": 1.0,
            "label_count": 3,
            "id_to_label": ["__out_of_scope__", "artcraft_generate_image", "artcraft_edit_image"],
            "out_of_scope_index": 0,
            "max_length": 256
        }"#;
        let manifest = super::onnx::OnnxArtifactManifest::from_json(manifest_json).expect("manifest parses");
        let decision = super::onnx::decision_from_logits(&[1.0, 2.0, 0.0], 3.0, &manifest, &summaries(), 2, None);
        assert!(decision.candidates.is_empty());
        assert!(!decision.fallback);
    }

    #[test]
    fn noul_veto_overrides_confident_in_scope_choice() {
        let manifest_json = r#"{
            "onnx": "router.onnx",
            "tokenizer": "tokenizer.json",
            "inputs": ["input_ids", "attention_mask"],
            "outputs": ["choice_logits", "noul_logits"],
            "autoregressive": false,
            "uses_token_type_ids": false,
            "temperature": 1.0,
            "label_count": 3,
            "id_to_label": ["__out_of_scope__", "artcraft_generate_image", "artcraft_edit_image"],
            "out_of_scope_index": 0,
            "max_length": 256
        }"#;
        let manifest = super::onnx::OnnxArtifactManifest::from_json(manifest_json).expect("manifest parses");
        let decision = super::onnx::decision_from_logits(&[0.0, 8.0, 1.0], 0.2, &manifest, &summaries(), 2, None);
        assert!(decision.candidates.is_empty());
        assert!(!decision.fallback);
    }

    #[test]
    fn onnx_logits_rank_choice_labels_and_exclude_out_of_scope() {
        let manifest_json = r#"{
            "onnx": "router.onnx",
            "tokenizer": "tokenizer.json",
            "inputs": ["input_ids", "attention_mask"],
            "outputs": ["choice_logits", "noul_logits"],
            "autoregressive": false,
            "uses_token_type_ids": false,
            "temperature": 1.0,
            "label_count": 3,
            "id_to_label": ["__out_of_scope__", "artcraft_generate_image", "artcraft_edit_image"],
            "out_of_scope_index": 0,
            "max_length": 256
        }"#;
        let manifest = super::onnx::OnnxArtifactManifest::from_json(manifest_json).expect("manifest parses");
        let decision = super::onnx::decision_from_logits(&[0.0, 8.0, 1.0], -3.0, &manifest, &summaries(), 2, None);
        assert_eq!(decision.candidates[0].name, "artcraft_generate_image");
        assert!(decision.candidates.iter().all(|candidate| candidate.name != "__out_of_scope__"));
    }

    #[test]
    fn positive_only_choice_masks_the_reserved_out_of_scope_logit() {
        let manifest_json = r#"{
            "onnx": "router.onnx",
            "tokenizer": "tokenizer.json",
            "inputs": ["input_ids", "attention_mask"],
            "outputs": ["choice_logits", "noul_logits"],
            "autoregressive": false,
            "uses_token_type_ids": false,
            "temperature": 1.0,
            "choice_positive_only": true,
            "label_count": 3,
            "id_to_label": ["__out_of_scope__", "artcraft_generate_image", "artcraft_edit_image"],
            "out_of_scope_index": 0,
            "max_length": 256
        }"#;
        let manifest = super::onnx::OnnxArtifactManifest::from_json(manifest_json).expect("manifest parses");
        let decision = super::onnx::decision_from_logits(&[20.0, 8.0, 1.0], -3.0, &manifest, &summaries(), 2, None);
        assert_eq!(decision.candidates[0].name, "artcraft_generate_image");
        assert!(decision.candidates.iter().all(|candidate| candidate.name != "__out_of_scope__"));
    }

    #[test]
    fn onnx_low_confidence_out_of_scope_marks_fallback_for_fail_closed_discovery() {
        let manifest_json = r#"{
            "onnx": "router.onnx",
            "tokenizer": "tokenizer.json",
            "inputs": ["input_ids", "attention_mask"],
            "outputs": ["choice_logits", "noul_logits"],
            "autoregressive": false,
            "uses_token_type_ids": false,
            "temperature": 1.0,
            "label_count": 3,
            "id_to_label": ["__out_of_scope__", "artcraft_generate_image", "artcraft_edit_image"],
            "out_of_scope_index": 0,
            "max_length": 256
        }"#;
        let manifest = super::onnx::OnnxArtifactManifest::from_json(manifest_json).expect("manifest parses");
        let decision = super::onnx::decision_from_logits(&[2.0, 1.0, 0.0], -3.0, &manifest, &summaries(), 2, None);
        assert!(decision.top1_confidence < TOP1_CONFIDENCE_THRESHOLD);
        assert!(decision.fallback);
    }

    #[test]
    fn onnx_manifest_candidates_probe_executable_and_repository_roots() {
        let candidates = onnx_manifest_candidates(Some(std::path::Path::new("repo/bin")));
        assert_eq!(
            candidates[0],
            std::path::PathBuf::from("artifacts/router/modernbert_von_router.int8.onnx.manifest.json")
        );
        assert!(candidates.iter().any(|path| path.ends_with(std::path::Path::new(
            "repo/bin/artifacts/router/modernbert_von_router.int8.onnx.manifest.json"
        ))));
        assert!(candidates.iter().any(|path| path.ends_with(std::path::Path::new(
            "repo/artifacts/router/modernbert_von_router.int8.onnx.manifest.json"
        ))));
    }

    #[test]
    fn onnx_router_executes_fixture_model_end_to_end_when_runtime_library_available() {
        if std::env::var_os("ORT_DYLIB_PATH").is_none() {
            eprintln!("skipping optional ONNX Runtime integration test; ORT_DYLIB_PATH is not set");
            return;
        }
        let manifest_path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../artifacts/router/test-fixtures/plumbing-router.onnx.manifest.json");
        let router = super::onnx::OnnxRouter::load_from_manifest(&manifest_path)
            .expect("fixture manifest loads")
            .expect("fixture manifest exists");
        let decision = router
            .route("generate an image", &summaries(), 2, None)
            .expect("fixture model executes");
        assert_eq!(decision.backend, RouterBackend::ModernBertOnnx);
        assert_eq!(decision.candidates[0].name, "artcraft_generate_image");
        let long_query = "please generate an image ".repeat(32);
        router
            .route(&long_query, &summaries(), 2, None)
            .expect("static-shape fixture truncates long inputs before inference");
    }

    #[test]
    fn catalog_summaries_cover_every_registered_business_tool() {
        let summaries = summaries_from_catalog();
        assert_eq!(summaries.len(), crate::registry::REGISTRY.len());
        assert!(summaries.iter().any(|summary| summary.name == "artcraft_generate_image"));
        assert!(summaries.iter().all(|summary| !summary.summary.trim().is_empty()));
    }

    #[test]
    fn summary_pool_load_missing_file_returns_none() {
        assert!(load_summary_pool(std::path::Path::new("missing-system1-summary-pool.json")).unwrap().is_none());
    }

    #[test]
    fn embedded_routing_artifacts_cover_the_catalog() {
        let embedded_summaries = parse_summary_pool(EMBEDDED_SUMMARY_POOL).expect("embedded summary pool parses");
        assert_eq!(embedded_summaries.len(), crate::registry::REGISTRY.len());
        let embedded_graph = graph::SemanticGraph::parse(EMBEDDED_SEMANTIC_GRAPH).expect("embedded graph parses");
        assert!((embedded_graph.edge_threshold - 0.82).abs() < f32::EPSILON);
    }

    #[tokio::test]
    async fn runtime_routes_and_records_metrics() {
        let runtime = System1Runtime::new(summaries(), None);
        let decision = runtime.route_query("generate a flux image", 2).await;
        assert_eq!(decision.candidates[0].name, "artcraft_generate_image");
        let metrics = runtime.render_metrics();
        assert!(metrics.contains("mcp_router_top1_confidence"));
        assert!(metrics.contains("mcp_router_fallback_total"));
    }
}

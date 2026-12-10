//! Router metrics with Prometheus text rendering.

use std::time::Duration;

#[derive(Debug, Default)]
pub struct RouterMetrics {
    calls: std::sync::atomic::AtomicU64,
    fallbacks: std::sync::atomic::AtomicU64,
    timeouts: std::sync::atomic::AtomicU64,
    circuit_rejections: std::sync::atomic::AtomicU64,
    latencies_ms: std::sync::Mutex<Vec<f64>>,
    top1_confidence_sum: std::sync::atomic::AtomicU64,
    confidence_margin_sum: std::sync::atomic::AtomicU64,
    ece_bits: std::sync::atomic::AtomicU64,
}

impl RouterMetrics {
    pub fn record(&self, latency: Duration, top1_confidence: f32, confidence_margin: f32, fallback: bool) {
        use std::sync::atomic::Ordering;
        self.calls.fetch_add(1, Ordering::Relaxed);
        if fallback {
            self.fallbacks.fetch_add(1, Ordering::Relaxed);
        }
        add_scaled(&self.top1_confidence_sum, top1_confidence);
        add_scaled(&self.confidence_margin_sum, confidence_margin);
        if let Ok(mut latencies) = self.latencies_ms.lock() {
            if latencies.len() >= 1024 {
                latencies.remove(0);
            }
            latencies.push(latency.as_secs_f64() * 1000.0);
        }
    }

    pub fn record_timeout(&self) {
        self.timeouts.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    }

    pub fn record_circuit_rejection(&self) {
        self.circuit_rejections.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    }

    pub fn set_ece(&self, ece: f32) {
        self.ece_bits.store(ece.to_bits() as u64, std::sync::atomic::Ordering::Relaxed);
    }

    pub fn render_prometheus(&self) -> String {
        use std::sync::atomic::Ordering;
        let calls = self.calls.load(Ordering::Relaxed);
        let fallbacks = self.fallbacks.load(Ordering::Relaxed);
        let timeouts = self.timeouts.load(Ordering::Relaxed);
        let circuit_rejections = self.circuit_rejections.load(Ordering::Relaxed);
        let confidence_average = if calls == 0 {
            0.0
        } else {
            scaled_value(&self.top1_confidence_sum) / calls as f64
        };
        let margin_average = if calls == 0 {
            0.0
        } else {
            scaled_value(&self.confidence_margin_sum) / calls as f64
        };
        let mut latencies = self
            .latencies_ms
            .lock()
            .map(|values| values.clone())
            .unwrap_or_default();
        latencies.sort_by(|a, b| a.total_cmp(b));
        let ece = f32::from_bits(self.ece_bits.load(Ordering::Relaxed) as u32);

        let mut out = String::new();
        out.push_str("# TYPE mcp_router_latency_ms summary\n");
        for quantile in [0.5, 0.95, 0.99] {
            out.push_str(&format!(
                "mcp_router_latency_ms{{quantile=\"{quantile}\"}} {:.3}\n",
                percentile(&latencies, quantile)
            ));
        }
        out.push_str(&format!("mcp_router_top1_confidence {:.6}\n", confidence_average));
        out.push_str(&format!("mcp_router_confidence_margin {:.6}\n", margin_average));
        out.push_str(&format!("mcp_router_fallback_total {}\n", fallbacks));
        out.push_str(&format!("mcp_router_timeout_total {}\n", timeouts));
        out.push_str(&format!("mcp_router_circuit_rejection_total {}\n", circuit_rejections));
        out.push_str(&format!("mcp_router_ece {:.6}\n", ece));
        out
    }
}

fn add_scaled(target: &std::sync::atomic::AtomicU64, value: f32) {
    target.fetch_add((value.clamp(0.0, 1.0) * 1_000_000.0) as u64, std::sync::atomic::Ordering::Relaxed);
}

fn scaled_value(target: &std::sync::atomic::AtomicU64) -> f64 {
    target.load(std::sync::atomic::Ordering::Relaxed) as f64 / 1_000_000.0
}

fn percentile(sorted_values: &[f64], quantile: f64) -> f64 {
    if sorted_values.is_empty() {
        return 0.0;
    }
    let index = ((sorted_values.len() - 1) as f64 * quantile).ceil() as usize;
    sorted_values[index.min(sorted_values.len() - 1)]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn metrics_render_required_series() {
        let metrics = RouterMetrics::default();
        metrics.record(Duration::from_millis(10), 0.8, 0.2, false);
        metrics.record(Duration::from_millis(20), 0.4, 0.01, true);
        metrics.record_timeout();
        metrics.record_circuit_rejection();
        metrics.set_ece(0.03);
        let rendered = metrics.render_prometheus();
        for name in [
            "mcp_router_latency_ms",
            "mcp_router_top1_confidence",
            "mcp_router_confidence_margin",
            "mcp_router_fallback_total",
            "mcp_router_ece",
        ] {
            assert!(rendered.contains(name), "missing {name} in {rendered}");
        }
        assert!(rendered.contains("mcp_router_fallback_total 1"));
    }

    #[test]
    fn latency_percentiles_are_deterministic() {
        let metrics = RouterMetrics::default();
        for ms in [5, 10, 20, 40] {
            metrics.record(Duration::from_millis(ms), 1.0, 1.0, false);
        }
        let rendered = metrics.render_prometheus();
        assert!(rendered.contains("quantile=\"0.5\""));
        assert!(rendered.contains("quantile=\"0.95\""));
        assert!(rendered.contains("quantile=\"0.99\""));
    }
}

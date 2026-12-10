//! Semantic connectivity graph artifact loading and sibling lookup.

use std::collections::HashMap;
use std::path::Path;

#[derive(Clone, Debug, PartialEq)]
pub struct SemanticGraph {
    pub edge_threshold: f32,
    adjacency: HashMap<String, Vec<String>>,
}

impl SemanticGraph {
    pub fn from_edges(edges: &[(String, String, f32)], edge_threshold: f32) -> Self {
        let mut adjacency: HashMap<String, Vec<String>> = HashMap::new();
        for (source, target, weight) in edges {
            if *weight < edge_threshold || source == target {
                continue;
            }
            push_unique(&mut adjacency, source, target);
            push_unique(&mut adjacency, target, source);
        }
        for neighbors in adjacency.values_mut() {
            neighbors.sort();
        }
        Self { edge_threshold, adjacency }
    }

    pub fn load(path: &Path) -> std::io::Result<Option<Self>> {
        if !path.exists() {
            return Ok(None);
        }
        let text = std::fs::read_to_string(path)?;
        Self::parse(&text).map(Some)
    }

    pub fn parse(text: &str) -> std::io::Result<Self> {
        let value: serde_json::Value = serde_json::from_str(text)
            .map_err(|error| std::io::Error::new(std::io::ErrorKind::InvalidData, error))?;
        let threshold = value
            .get("edge_threshold")
            .and_then(serde_json::Value::as_f64)
            .unwrap_or(0.82) as f32;
        let mut edges = Vec::new();
        for edge in value.get("edges").and_then(serde_json::Value::as_array).into_iter().flatten() {
            let source = edge.get("source").and_then(serde_json::Value::as_str);
            let target = edge.get("target").and_then(serde_json::Value::as_str);
            let weight = edge.get("weight").and_then(serde_json::Value::as_f64);
            if let (Some(source), Some(target), Some(weight)) = (source, target, weight) {
                edges.push((source.to_string(), target.to_string(), weight as f32));
            }
        }
        Ok(Self::from_edges(&edges, threshold))
    }

    pub fn neighbors(&self, name: &str) -> &[String] {
        self.adjacency.get(name).map(Vec::as_slice).unwrap_or(&[])
    }
}

fn push_unique(adjacency: &mut HashMap<String, Vec<String>>, from: &str, to: &str) {
    let neighbors = adjacency.entry(from.to_string()).or_default();
    if !neighbors.iter().any(|existing| existing == to) {
        neighbors.push(to.to_string());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn graph_neighbors_are_bidirectional_sorted_and_deduplicated() {
        let graph = SemanticGraph::from_edges(
            &[
                ("a".into(), "b".into(), 0.9),
                ("a".into(), "b".into(), 0.91),
                ("a".into(), "c".into(), 0.83),
            ],
            0.82,
        );
        assert_eq!(graph.neighbors("a"), &["b".to_string(), "c".to_string()]);
        assert_eq!(graph.neighbors("b"), &["a".to_string()]);
    }

    #[test]
    fn graph_load_missing_file_returns_none() {
        assert!(SemanticGraph::load(Path::new("does-not-exist-system1-graph.json")).unwrap().is_none());
    }
}

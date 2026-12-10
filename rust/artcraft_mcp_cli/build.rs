use std::env;
use std::fs;
use std::path::Path;

fn main() {
    let schema_dir = Path::new("../../schemas");
    println!("cargo:rerun-if-changed={}", schema_dir.display());

    let mut entries = Vec::new();
    if let Ok(read_dir) = fs::read_dir(schema_dir) {
        for entry in read_dir.flatten() {
            let path = entry.path();
            if path.extension().and_then(|value| value.to_str()) != Some("json") {
                continue;
            }
            println!("cargo:rerun-if-changed={}", path.display());
            let Some(name) = path.file_stem().and_then(|value| value.to_str()) else {
                continue;
            };
            let Ok(contents) = fs::read_to_string(&path) else {
                continue;
            };
            entries.push((name.to_string(), contents));
        }
    }
    entries.sort();

    let mut generated = String::from(
        "pub static CANONICAL_MANIFESTS: &[(&str, &str)] = &[\n",
    );
    for (name, contents) in entries {
        generated.push_str(&format!("    ({:?}, {:?}),\n", name, contents));
    }
    generated.push_str("];\n");

    let out_dir = env::var("OUT_DIR").expect("OUT_DIR is set by cargo");
    fs::write(Path::new(&out_dir).join("canonical_manifests.rs"), generated)
        .expect("write generated canonical manifest table");
}

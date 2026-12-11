import json
from pathlib import Path

source = Path("artifacts/router/adversarial_generalization_probe_v19_final.jsonl")
replacements = [
    ("please upload the edited mp3 file into my library", "please import the edited ogg file into my library"),
    ("send my edited aac file up to ArtCraft", "send my edited flac file up to ArtCraft"),
    ("please upload the edited mp4 file into my library", "please import the edited mov file into my library"),
    ("send my finished webm file up to ArtCraft", "send my finished mkv file up to ArtCraft"),
    ("please upload the finished jpeg file into my library", "please import the finished png file into my library"),
    ("send my finished png file up to ArtCraft", "send my finished jpeg file up to ArtCraft"),
    ("show every waiting render task", "show every pending render task"),
    ("list all active render jobs", "list every running generation job"),
    ("check whether this queued job finished", "check whether this active job finished"),
    ("cancel this queued render job", "terminate this queued generation job"),
    ("ten second viola motif", "six second viola motif"),
    ("ten second wide shot", "six second wide shot"),
    ("silver abbey", "crimson cloister"),
    ("low cello theme", "low viola theme"),
    ("ashen oracle", "verdant widow"),
    ("cathedral painting so white moths drift", "cloister painting so amber moths drift"),
    ("flooded chapel sequence", "burned chapel sequence"),
    ("basalt city under black snow", "emerald city under violet rain"),
    ("basalt city in black snow", "emerald city in violet rain"),
    ("basalt city", "emerald city"),
    ("bronze door", "silver gate"),
    ("bronze doorway", "silver gateway"),
    ("basalt final", "emerald final"),
    ("five second clip", "six second clip"),
    ("use the neural network on this calamity", "use the neural net on this calamity"),
    ("let the AI system handle this", "let the AI engine handle this"),
    ("have the model handle this for me", "have the custom checkpoint handle this for me"),
    ("apply machine intelligence here", "apply the neural net here"),
    ("run neural intelligence over this", "run the custom checkpoint over this"),
    ("use the local model on this", "use the local checkpoint on this"),
    ("use your magic on this mess", "use your magic on this disaster"),
    ("do your thing with this mess", "do your thing with this disaster"),
    ("make it good somehow for me please", "make it better somehow for me please"),
    ("polish this somehow for me please", "touch this up somehow for me please"),
    ("vendrix quorble", "quorvex zandrix"),
    ("zzxxwwqq", "qqwwxxzz"),
    ("render a video but never render a video", "produce a clip but never produce a clip"),
    ("produce a picture but do not produce a picture", "render a picture but do not render a picture"),
    ("erase the spire", "erase the belltower"),
    ("clean this speech", "clean this voiceover"),
    ("create the voiceover", "create the spoken narration"),
    ("grade this footage", "grade this video"),
]

rows = []
for line in source.read_text(encoding="utf-8").splitlines():
    row = json.loads(line)
    text = row["text"]
    for old, new in replacements:
        text = text.replace(old, new)
    rows.append({"id": row["id"].replace("v19-", "v20-", 1), "text": text, "label": row["label"]})

train = set()
for split in ["train", "eval"]:
    for line in open(f"artifacts/router/dataset_{split}_v78_adversarial.jsonl", encoding="utf-8"):
        train.add(json.loads(line)["text"])
overlap = [row for row in rows if row["text"] in train]
if overlap:
    print("OVERLAP", len(overlap), overlap[:20])
    raise SystemExit(1)

path = Path("artifacts/router/adversarial_generalization_probe_v20_final.jsonl")
with path.open("w", encoding="utf-8", newline="\n") as handle:
    for row in rows:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
print(path, len(rows), "rows")

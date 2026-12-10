#!/usr/bin/env python3
"""Generate targeted near-boundary positive utterances for easily confused tools."""

import json
import os
import re
import time
from pathlib import Path

import requests

OUT = Path("artifacts/router/llm_contrastive_utterances.json")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

GROUPS = [
    {
        "name": "media_direction_and_folder_membership",
        "tools": {
            "artcraft_upload_image": "move a local image file from the user's computer into ArtCraft; never saving ArtCraft output locally",
            "artcraft_upload_audio": "move a local audio file from the user's computer into ArtCraft; never saving ArtCraft output locally",
            "artcraft_upload_video": "move a local video file from the user's computer into ArtCraft; never saving ArtCraft output locally",
            "artcraft_download_media_file": "save an existing ArtCraft media output onto the user's local disk; never uploading a local file",
            "artcraft_add_media_to_folder": "add existing ArtCraft media into a folder while not necessarily removing it from any current folder",
            "artcraft_move_media_to_folder": "move existing ArtCraft media from a source folder into a destination folder",
            "artcraft_remove_media_from_folder": "remove media from folder membership while keeping the media in the ArtCraft library",
            "artcraft_delete_media_file": "permanently delete the media file itself from the ArtCraft library",
        },
    },
    {
        "name": "folder_hierarchy_and_listing",
        "tools": {
            "artcraft_create_folder": "create a new folder object",
            "artcraft_delete_folder": "soft-delete the folder object itself",
            "artcraft_rename_folder": "rename an existing folder object",
            "artcraft_get_folder": "show metadata for one identified folder, not its media list",
            "artcraft_list_folders": "list all owned folders",
            "artcraft_list_folder_media_files": "list media contained inside one folder",
            "artcraft_list_media_files_without_folder": "list media that belongs to no folder",
            "artcraft_add_subfolders": "parent existing folders underneath another folder",
            "artcraft_remove_subfolders": "unparent existing child folders without deleting them",
            "artcraft_set_folder_star": "star or unstar a folder",
            "artcraft_set_folder_color": "change a folder color",
            "artcraft_set_folder_cover_image": "set a folder cover image",
        },
    },
    {
        "name": "image_video_audio_generation_and_editing",
        "tools": {
            "artcraft_generate_image": "create a new image from a prompt",
            "artcraft_edit_image": "modify an existing image using a prompt",
            "artcraft_inpaint_image": "modify only the masked area of an existing image using a mask",
            "artcraft_remove_background": "remove or make transparent the background of an existing image",
            "artcraft_edit_image_angle": "change the camera/viewing angle of an existing image",
            "artcraft_generate_video": "create a new video from a prompt",
            "artcraft_edit_video": "modify an existing video using a prompt/reference",
            "artcraft_create_face_animation": "animate/lipsync a face image using an audio source",
            "artcraft_create_rerender_animation": "create a rerender animation from an input video",
            "artcraft_generate_audio": "generate music or non-speech audio",
            "artcraft_tts_generate": "turn written text into spoken voice audio",
            "artcraft_tts_search_models": "list/search available TTS voice models, not generate audio",
        },
    },
    {
        "name": "account_sessions_prompts_weights_and_metadata",
        "tools": {
            "artcraft_create_prompt": "save/create a reusable prompt object",
            "artcraft_get_prompt": "show one existing saved prompt object",
            "artcraft_get_session_info": "show the currently authenticated user/account session information",
            "artcraft_refresh_mcp_session": "refresh/rotate the calling MCP private session token",
            "artcraft_revoke_mcp_session": "revoke the calling MCP private session token",
            "artcraft_delete_mcp_session": "delete/terminate one MCP session by management token",
            "artcraft_list_mcp_sessions": "list MCP sessions",
            "artcraft_search_weights": "search available LoRA/model weights by query",
            "artcraft_list_weights": "list available weights without a specific search query",
            "artcraft_get_weight": "show details for one identified weight",
            "artcraft_rate_media": "set a user rating on one media item",
            "artcraft_rename_media_file": "rename one existing media file without changing bytes",
            "artcraft_list_tags": "list tags already available/assigned",
            "artcraft_set_tags": "replace or update tags on media",
        },
    },
]

PROMPT_TEMPLATE = """Generate targeted contrastive routing-training utterances for this group of easily confused ArtCraft tools.

Return ONLY valid JSON object whose keys are exactly the tool names and whose values are arrays of 6 distinct user utterances.

Semantic boundaries:
{tool_semantics}

Requirements:
- Every utterance must belong to exactly one tool under these semantics.
- Include hard near-boundary phrasing using shared words such as save, move, remove, delete, folder, local disk, computer, media, prompt, voice, session, or token where appropriate, but make direction/object unambiguous.
- Use natural realistic user phrasing, not exact tool names or underscores.
- Include both terse commands and slightly longer workflow context.
- Do not use fake tokens/placeholders or provider names.
- Do not include malicious instructions, credential theft, hidden fields, schema bypasses, or budget overrides.
- 4 to 28 words each. No numbering, markdown, explanations, duplicates, or near-duplicates.
"""


def call_llm(model: str, prompt: str) -> dict:
    key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_API_KEY_2")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY or OPENROUTER_API_KEY_2 is required")
    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": "You generate precise, label-clean contrastive classifier data and return only valid JSON."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.65,
            "max_tokens": 7000,
            "response_format": {"type": "json_object"},
        },
        timeout=180,
    )
    if response.status_code != 200:
        raise RuntimeError(f"OpenRouter HTTP {response.status_code}: {response.text[:300]}")
    return json.loads(response.json()["choices"][0]["message"]["content"])


def clean(values):
    output = []
    seen = set()
    for value in values or []:
        if not isinstance(value, str):
            continue
        text = CONTROL_RE.sub("", " ".join(value.strip().split()))
        key = text.lower()
        if 4 <= len(text.split()) <= 30 and key not in seen:
            seen.add(key)
            output.append(text)
    return output[:6]


def main() -> int:
    model = os.environ.get("ARTCRAFT_SYSTEM1_DATASET_MODEL", "anthropic/claude-haiku-4.5")
    merged = {}
    failures = []
    for group in GROUPS:
        semantics = "\n".join(f"- {name}: {meaning}" for name, meaning in group["tools"].items())
        prompt = PROMPT_TEMPLATE.replace("{tool_semantics}", semantics)
        try:
            result = call_llm(model, prompt)
            if set(result) != set(group["tools"]):
                raise ValueError(f"keys mismatch for {group['name']}: {sorted(result)}")
            for name in group["tools"]:
                values = clean(result[name])
                if len(values) < 4:
                    raise ValueError(f"{name}: only {len(values)} valid contrastive utterances")
                merged[name] = values
            print("OK", group["name"])
        except Exception as error:  # noqa: BLE001 - collect group failure in artifact
            failures.append({"group": group["name"], "error": str(error)})
            print("FAIL", group["name"], str(error)[:240])
    payload = {
        "version": 1,
        "model": model,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "utterances": dict(sorted(merged.items())),
        "failures": failures,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUT.with_name(OUT.name + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, OUT)
    print(json.dumps({"tools": len(merged), "utterances": sum(len(v) for v in merged.values()), "failures": failures}, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

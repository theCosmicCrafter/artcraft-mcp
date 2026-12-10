#!/usr/bin/env python3
"""Apply safe mechanical System 1 manifest refactorings.

The refactorer closes object schemas against unknown fields and fills only
well-understood standard field descriptions. Domain-specific fields it cannot
explain are left for the audit report rather than receiving invented prose.
"""

import argparse
import json
from pathlib import Path

TOOL_DESCRIPTIONS = {
    "artcraft_create_bookmark": "Bookmark a media file in the caller's ArtCraft library. This mutates account state but does not spend generation credits.",
    "artcraft_create_comment": "Create a comment on an ArtCraft media item. This publicly-visible community action mutates account state; use moderation flags only when authorized.",
    "artcraft_create_referral_code": "Create a referral code for the authenticated ArtCraft account. This mutates account state but does not generate media or spend generation credits.",
    "artcraft_delete_character": "Delete one ArtCraft character by token. This destructive account mutation cannot be undone through the MCP catalog.",
    "artcraft_delete_comment": "Delete one ArtCraft comment by token. This destructive community mutation should normally be limited to comments owned by the caller or moderator-authorized actions.",
    "artcraft_delete_media_file": "Delete one ArtCraft media file by token. This destructive operation removes library content and must not be triggered by untrusted bulk instructions.",
    "artcraft_delete_weight": "Delete one ArtCraft LoRA/weight by token. This destructive account mutation cannot be undone through the MCP catalog.",
    "artcraft_edit_video": "Edit an existing video with Beeble SwitchX using a source video token and natural-language instruction. This starts a billable asynchronous upstream job.",
    "artcraft_get_character": "Fetch one ArtCraft character by token, including metadata needed for character-reference generation workflows.",
    "artcraft_get_credits": "Fetch the authenticated account's current ArtCraft credit balance and related account usage information without spending credits.",
    "artcraft_get_prompt": "Fetch one saved ArtCraft prompt by token, including prompt text and metadata for reuse in generation workflows.",
    "artcraft_get_subscription": "Fetch the authenticated account's subscription status and plan metadata without changing billing state.",
    "artcraft_get_weight": "Fetch one ArtCraft LoRA/weight by token, including model metadata needed for generation or inspection workflows.",
    "artcraft_list_bookmarks": "List media bookmarks for the authenticated account with pagination. Read-only and free.",
    "artcraft_list_comments": "List comments for an ArtCraft media item with pagination. Read-only and free.",
    "artcraft_list_referral_codes": "List referral codes belonging to the authenticated ArtCraft account. Read-only and free.",
    "artcraft_list_tags": "List media tags available in the authenticated account's ArtCraft library. Read-only and free.",
    "artcraft_list_weights": "List LoRA/model weights available to the authenticated account with pagination. Read-only and free.",
    "artcraft_rate_media": "Apply a user rating to one ArtCraft media item. This mutates library metadata but does not spend generation credits.",
    "artcraft_remove_background": "Remove the background from one input image and produce a cutout image. This starts a billable asynchronous image-processing job.",
    "artcraft_rename_media_file": "Rename one ArtCraft media file in the caller's library. This mutates metadata but does not alter media bytes or spend generation credits.",
    "artcraft_search_media": "Search the authenticated account's ArtCraft media library by text and structured media filters with pagination. Read-only and free.",
    "artcraft_upload_audio": "Upload a local audio file to ArtCraft and return a media token suitable for audio reference or generation workflows.",
}

STANDARD_DESCRIPTIONS = {
    "file_path": "Absolute or workspace-relative local file path to upload; the file must exist and be readable by the MCP server process.",
    "prompt": "Natural-language generation or editing instruction supplied by the user.",
    "negative_prompt": "Natural-language description of content or style to avoid, used only by models that support negative prompting.",
    "model": "Exact ArtCraft model identifier to use; omit or choose a documented model enum/default when unsure.",
    "folder_token": "Opaque ArtCraft folder token returned by folder list/create/get operations.",
    "media_file_token": "Opaque ArtCraft media-file token returned by upload, list, search, or generation job completion.",
    "media_file_tokens": "Array of opaque ArtCraft media-file tokens returned by upload, list, search, or generation job completion.",
    "media_token": "Opaque ArtCraft media token identifying the target media item.",
    "image_media_token": "Opaque ArtCraft media-file token for the primary input image.",
    "image_media_tokens": "Array of opaque ArtCraft media-file tokens for input images.",
    "video_media_token": "Opaque ArtCraft media-file token for the input video.",
    "audio_media_token": "Opaque ArtCraft media-file token for the input audio.",
    "job_token": "Opaque ArtCraft asynchronous job token returned when generation was enqueued.",
    "job_id": "Opaque ArtCraft asynchronous job identifier returned when generation was enqueued.",
    "name": "Human-readable display name for the resource being created or updated.",
    "description": "Human-readable description or notes for the resource.",
    "text": "Text content to submit or transform.",
    "tags": "Array of lowercase user-visible tags to attach or use as a filter.",
    "limit": "Maximum number of results to return.",
    "offset": "Zero-based result offset for pagination.",
    "page": "One-based page number for paginated upstream results.",
    "timeout_seconds": "Maximum time in seconds to wait before giving up.",
    "voice_model": "Voice model identifier for text-to-speech generation.",
    "cursor": "Opaque pagination cursor returned by a previous list response; pass it unchanged to fetch the next page.",
    "api_key_token": "Opaque ArtCraft API-key token returned by list/create API-key operations; never the secret key value itself.",
    "query": "Search query text used to filter matching resources.",
    "subfolder_tokens": "Array of opaque ArtCraft folder tokens for child folders to reparent or remove.",
    "camera": "Camera motion preset for scene conversion.",
    "camera_speed": "Relative camera motion speed multiplier for scene conversion.",
    "skybox": "Skybox or environment style/input for the converted scene.",
    "visibility": "Resource visibility; use 'private' unless the user explicitly asks to publish publicly.",
    "color_code": "Folder color code or short color label accepted by ArtCraft, limited by schema length constraints.",
    "character_token": "Opaque ArtCraft character token returned by character list/create/get operations.",
    "weight_token": "Opaque ArtCraft LoRA/weight token returned by weight list/search/get operations.",
    "page_size": "Maximum number of results per page.",
    "sort_ascending": "Whether to sort results ascending instead of descending.",
    "title": "Human-readable title for the media item or upload.",
    "visibility": "Uploaded-media visibility; use private unless the user explicitly requests public sharing.",
    "disable_face_enhancement": "When true, skip post-generation face enhancement.",
    "make_still": "When true, produce a still keyframe instead of an animated output where supported.",
    "parent_folder_token": "Opaque ArtCraft folder token for the parent folder.",
    "client_name": "Human-readable MCP client/application name used for session metadata.",
    "client_vendor": "Vendor or organization name for the MCP client/application.",
    "client_version": "Version string for the MCP client/application.",
    "code": "Referral, beta, or access code supplied by the user.",
    "seed": "Integer random seed for reproducible generation when supported by the selected model.",
    "video_media_file_token": "Opaque ArtCraft media-file token for the input video.",
    "bookmark_token": "Opaque ArtCraft bookmark token returned by bookmark list/create operations.",
    "as_mod": "Whether to perform the community moderation action using moderator privileges.",
    "comment_token": "Opaque ArtCraft comment token returned by comment list/create operations.",
    "session_token": "Opaque MCP session token returned by session creation/refresh operations.",
    "horizontal_angle": "Horizontal camera angle adjustment in degrees for angle-capable models.",
    "vertical_angle": "Vertical camera angle adjustment in degrees for angle-capable models.",
    "zoom": "Camera zoom adjustment multiplier for angle-capable models.",
    "aspect_ratio": "Output aspect-ratio preset or ratio string supported by the selected model.",
    "batch_count": "Number of output items to generate in one upstream job.",
    "duration_seconds": "Requested output duration in seconds.",
    "generate_audio": "Whether the video model should generate native synchronized audio.",
    "quality": "Generation quality preset supported by the selected model; higher quality usually costs more credits.",
    "resolution": "Output resolution preset supported by the selected model.",
    "plan": "Subscription or billing plan identifier.",
    "prompt_token": "Opaque ArtCraft prompt token returned by prompt create/get operations.",
    "mask_media_token": "Opaque ArtCraft media-file token for the inpainting mask image.",
    "entity_token": "Opaque token for the target community or media entity.",
    "entity_type": "Type of entity the token identifies, as accepted by the upstream endpoint.",
    "filter": "Structured or textual filter used to narrow listed results.",
    "page_index": "Zero-based page index for paginated upstream results.",
    "cursor_is_reversed": "Whether the supplied pagination cursor should be traversed in reverse direction.",
    "status": "Job or resource status value to filter by.",
    "filter_media_class": "Media class filter accepted by the upstream catalog.",
    "source_folder_token": "Opaque ArtCraft folder token for the source folder.",
    "rating": "User rating value to apply, within the upstream-supported range.",
    "beta_key": "Beta access key value supplied by the user.",
    "private_refresh_token": "Private MCP session refresh token previously issued to this client; handle as a credential and never log it.",
    "new_name": "Replacement human-readable resource name.",
    "filter_engine_categories": "Comma-separated engine/category names used to filter media results.",
    "filter_media_classes": "Comma-separated media classes used to filter media results.",
    "filter_media_type": "Media type filter such as image, video, audio, mesh, or splat when supported.",
    "has_star": "Whether to include or require starred/favorited resources.",
    "is_public": "Whether the resource should be publicly visible; default to private unless explicitly requested.",
    "reason": "User-supplied reason text for cancellation, moderation, or feedback.",
}


def close_object_schemas(schema: dict) -> int:
    """Recursively add additionalProperties=false to property-bearing objects."""
    changes = 0
    if not isinstance(schema, dict):
        return 0
    if (schema.get("type") == "object" or "properties" in schema) and "additionalProperties" not in schema:
        schema["additionalProperties"] = False
        changes += 1
    for value in schema.values():
        if isinstance(value, dict):
            changes += close_object_schemas(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    changes += close_object_schemas(item)
    return changes


EXTRA_PROPERTY_DESCRIPTIONS = {
    "n_prompt": "Negative prompt describing artifacts, styles, or content the rerender should avoid.",
    "generation_mode": "Generation mode or pipeline variant whose upstream cost should be estimated.",
    "output_type": "Mesh output type controlling whether the result is normal, low-poly, or geometry-focused.",
    "polygon_type": "Mesh polygon topology preference, such as triangles or quads, when supported.",
    "input_image_count": "Number of input reference images included in the generation request being priced.",
    "media_type": "Generation media type being priced, such as image, video, audio, mesh, or splat.",
}


def strengthen_tool_description(manifest: dict) -> int:
    """Replace only known thin tool descriptions with curated precise text."""
    replacement = TOOL_DESCRIPTIONS.get(manifest.get("name", ""))
    current = manifest.get("description", "")
    if replacement and len(current.strip()) < 80:
        manifest["description"] = replacement
        return 1
    return 0


def fill_standard_descriptions(manifest: dict) -> int:
    """Fill missing descriptions only for fields with unambiguous semantics."""
    parameters = manifest.get("parameters") or {}
    changes = 0
    for field, schema in (parameters.get("properties") or {}).items():
        if not isinstance(schema, dict):
            continue
        description = STANDARD_DESCRIPTIONS.get(field) or EXTRA_PROPERTY_DESCRIPTIONS.get(field)
        if description and len(str(schema.get("description", "")).strip()) < 30:
            schema["description"] = description
            changes += 1
    return changes


def refactor_manifest(manifest: dict) -> tuple[dict, dict]:
    """Return a refactored copy and change summary without mutating the input."""
    updated = json.loads(json.dumps(manifest))
    parameters = updated.get("parameters")
    changes = {"closed_objects": 0, "descriptions_added": 0, "tool_descriptions_strengthened": 0}
    if isinstance(parameters, dict):
        changes["closed_objects"] = close_object_schemas(parameters)
    changes["descriptions_added"] = fill_standard_descriptions(updated)
    changes["tool_descriptions_strengthened"] = strengthen_tool_description(updated)
    return updated, changes


def refactor_directory(schema_dir: Path, *, write: bool) -> dict:
    """Refactor all schema JSON files in place when requested."""
    results = []
    for path in sorted(schema_dir.glob("*.json")):
        original = json.loads(path.read_text(encoding="utf-8"))
        updated, changes = refactor_manifest(original)
        changed = updated != original
        if changed and write:
            path.write_text(json.dumps(updated, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        results.append({"path": str(path), "changed": changed, **changes})
    return {
        "schema_count": len(results),
        "changed_count": sum(1 for row in results if row["changed"]),
        "closed_objects": sum(row["closed_objects"] for row in results),
        "descriptions_added": sum(row["descriptions_added"] for row in results),
        "tool_descriptions_strengthened": sum(row.get("tool_descriptions_strengthened", 0) for row in results),
        "files": results,
    }


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schemas", type=Path, default=Path("schemas"))
    parser.add_argument("--write", action="store_true", help="apply changes in place")
    parser.add_argument("--out", type=Path, default=Path("artifacts/router/manifest_refactor.json"))
    args = parser.parse_args()
    report = refactor_directory(args.schemas, write=args.write)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("schema_count", "changed_count", "closed_objects", "descriptions_added", "tool_descriptions_strengthened")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

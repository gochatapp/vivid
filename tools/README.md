# Character Visual Profile System

A two-stage pipeline for generating rich, descriptive image prompts from character concepts:

```
User Input → LLM (character_visual_prompt.md) → Structured JSON → Formatter (format_image_prompt.py) → Image Generator Prompt
```

## Components

### 1. `character_visual_prompt.md` — LLM System Prompt
Instructions for an LLM to generate a structured visual profile JSON from a loose character description.

**Key features:**
- Outputs structured JSON with semantic fields (character, setting, scene_context)
- Focuses on **concrete visual specifics** — clothing wear, environment props, micro-behaviors
- **Explicitly bans** image-generation technical terms (cinematic, 8k, hyperrealistic, etc.)
- Includes 4 diverse few-shot examples (contemporary, noir, fantasy, cyberpunk)

### 2. `format_image_prompt.py` — JSON to Prompt Formatter
Converts the structured JSON into natural-language prompts for image generators.

**Usage:**
```bash
python format_image_prompt.py profile.json [options]
```

**Options:**
| Flag | Description |
|------|-------------|
| `--style` | Target generator: `midjourney`, `sdxl`, `dalle`, `raw` (default) |
| `--no-technical` | Omit technical suffixes (--ar, quality tags) |
| `--compact` | Pipe-separated, truncated format for token-limited models |
| `-o, --output` | Write to file instead of stdout |

**Style Suffixes Added:**
- `midjourney`: `--ar 2:3 --style raw --v 6 --stylize 250`
- `sdxl`: `masterpiece, best quality, ultra high res, 8k, sharp focus, highly detailed`
- `dalle`: `photorealistic, highly detailed, 8k resolution, professional photography`
- `raw`: (none)

### 3. `sample_profile.json` — Example Profile
Complete Hannah Jackson profile demonstrating the JSON schema.

## JSON Schema

```json
{
  "character": {
    "name": "string",
    "age": "string",
    "role": "string",
    "location": "string",
    "face": "string — detailed visual description",
    "body": "string — build, posture, notable features",
    "outfit": "string — specific clothing, fabrics, wear patterns",
    "signature_items": ["array of 2-4 distinctive objects"]
  },
  "setting": {
    "primary_location": "string — specific room/place with sensory details",
    "environment_details": "string — props, decor, lighting, clutter, time of day",
    "mood_atmosphere": "string — emotional tone, tension, sensory impressions"
  },
  "scene_context": {
    "action": "string — what they're doing, body language, micro-movements",
    "immediate_stakes": "string — what's happening / about to happen",
    "key_relationships_visual": ["array of visually-referenced people/objects"]
  }
}
```

## Example Pipeline

**Input to LLM:**
> "Hannah Jackson, coffee shop barista, Oakhaven CA, freckles, messy hair, hoodie, vintage compass, cryptic messages from Daniel, anxious"

**LLM Output (JSON):** → `sample_profile.json`

**Formatter Output (Midjourney):**
```
Hannah Jackson, late 20s, coffee shop barista in Oakhaven, California. Warm brown eyes with faint laugh lines... [full descriptive prompt] --ar 2:3 --style raw --v 6 --stylize 250
```

**Formatter Output (SDXL Compact):**
```
Hannah Jackson | Warm brown eyes with faint laugh lines... | Oversized faded navy hoodie... | They carry vintage brass compass... | Nautical curiosities everywhere... | Pacing a worn path... masterpiece, best quality, ultra high res, 8k, sharp focus, highly detailed
```

## Design Principles

1. **Separation of concerns**: Creative description (LLM) ≠ Technical parameters (formatter)
2. **Visual grounding**: Every trait must have a visible manifestation
3. **Clothing as storytelling**: Fabric wear, fit, provenance, modifications
4. **Environment as character extension**: Chosen objects, kept objects, spatial layout
5. **Sensory specificity**: Smell, sound, temperature, texture — not just sight
6. **Micro-behaviors over macros**: How they hold a phone > "anxious personality"

## Extending

- Add new few-shot examples to `character_visual_prompt.md` for new genres
- Modify `TECHNICAL_SUFFIXES` in `format_image_prompt.py` for new generators
- Add fields to `FIELD_ORDER` to include/exclude prompt sections
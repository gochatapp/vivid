#!/usr/bin/env python3
"""
Formatter: Character Visual Profile JSON → Image Generation Prompt

Takes the structured JSON output from the LLM and formats it into a
rich, descriptive prompt for image generators (Midjourney, SDXL, DALL-E, etc.)

Usage:
    python format_image_prompt.py profile.json [--style midjourney|sdxl|dalle|raw]
"""

import json
import argparse
import sys
from pathlib import Path
from typing import Dict, Any, List, Optional


class ImagePromptFormatter:
    """Formats character visual profiles into image generation prompts."""
    
    # Technical suffixes per generator (added AFTER creative content)
    TECHNICAL_SUFFIXES = {
        "midjourney": "--ar 2:3 --style raw --v 6 --stylize 250",
        "sdxl": "masterpiece, best quality, ultra high res, 8k, sharp focus, highly detailed",
        "dalle": "photorealistic, highly detailed, 8k resolution, professional photography",
        "raw": ""
    }
    
    # Fields to include and their display labels
    FIELD_ORDER = [
        ("character.face", "Face"),
        ("character.body", "Build"),
        ("character.outfit", "Outfit"),
        ("character.signature_items", "Signature Items"),
        ("setting.primary_location", "Location"),
        ("setting.environment_details", "Environment"),
        ("setting.mood_atmosphere", "Atmosphere"),
        ("scene_context.action", "Action"),
        ("scene_context.immediate_stakes", "Stakes"),
    ]
    
    def __init__(self, style: str = "raw", include_technical: bool = True):
        self.style = style
        self.include_technical = include_technical
        self.suffix = self.TECHNICAL_SUFFIXES.get(style, "") if include_technical else ""
    
    def _get_nested(self, data: Dict, path: str) -> Any:
        """Get nested value from dict using dot notation."""
        keys = path.split(".")
        val = data
        for k in keys:
            if isinstance(val, dict):
                val = val.get(k)
            else:
                return None
            if val is None:
                return None
        return val

    def _format_signature_items(self, items: List[str]) -> str:
        """Format signature items as a natural sentence."""
        if not items:
            return ""
        if len(items) == 1:
            return f"They carry {items[0]}."
        elif len(items) == 2:
            return f"They carry {items[0]} and {items[1]}."
        else:
            return f"They carry {', '.join(items[:-1])}, and {items[-1]}."

    def _format_key_relationships(self, relationships: List[str]) -> str:
        """Format key relationships visually."""
        if not relationships:
            return ""
        return "Visual echoes: " + "; ".join(relationships) + "."

    def format(self, profile: Dict[str, Any]) -> str:
        """Format the full profile into an image prompt."""
        parts = []

        # Character identifier
        name = self._get_nested(profile, "character.name")
        role = self._get_nested(profile, "character.role")
        location = self._get_nested(profile, "character.location")
        age = self._get_nested(profile, "character.age")

        if name:
            intro = f"{name}"
            if age:
                intro += f", {age}"
            if role:
                intro += f", {role}"
            if location:
                intro += f" in {location}"
            parts.append(intro + ".")

        # Main descriptive fields
        for field_path, label in self.FIELD_ORDER:
            value = self._get_nested(profile, field_path)
            if value:
                if field_path == "character.signature_items" and isinstance(value, list):
                    formatted = self._format_signature_items(value)
                    if formatted:
                        parts.append(formatted)
                elif isinstance(value, str) and value.strip():
                    parts.append(value.strip())

        # Key relationships (optional, adds narrative depth)
        relationships = self._get_nested(profile, "scene_context.key_relationships_visual")
        if relationships and isinstance(relationships, list):
            formatted = self._format_key_relationships(relationships)
            if formatted:
                parts.append(formatted)

        # Join all parts
        prompt = " ".join(parts)

        # Clean up: ensure proper spacing after periods
        prompt = prompt.replace("..", ".").replace(".  ", ". ")

        # Add technical suffix if requested
        if self.suffix:
            prompt = f"{prompt} {self.suffix}"

        return prompt.strip()

    def format_compact(self, profile: Dict[str, Any]) -> str:
        """Format as a compact prompt (for token-limited generators)."""
        # Only the most visually essential fields
        essential_fields = [
            "character.face",
            "character.outfit",
            "character.signature_items",
            "setting.environment_details",
            "scene_context.action",
        ]

        parts = []
        name = self._get_nested(profile, "character.name")
        if name:
            parts.append(name)

        for field_path in essential_fields:
            value = self._get_nested(profile, field_path)
            if value:
                if field_path == "character.signature_items" and isinstance(value, list):
                    formatted = self._format_signature_items(value)
                    if formatted:
                        parts.append(formatted)
                elif isinstance(value, str) and value.strip():
                    # Truncate very long fields
                    text = value.strip()
                    if len(text) > 300:
                        text = text[:297] + "..."
                    parts.append(text)

        prompt = " | ".join(parts)
        if self.suffix:
            prompt = f"{prompt} {self.suffix}"
        return prompt.strip()


def main():
    parser = argparse.ArgumentParser(
        description="Format character visual profile JSON to image generation prompt"
    )
    parser.add_argument("input", help="Path to JSON profile file")
    parser.add_argument(
        "--style", 
        choices=["midjourney", "sdxl", "dalle", "raw"],
        default="raw",
        help="Target image generator style (default: raw)"
    )
    parser.add_argument(
        "--no-technical",
        action="store_true",
        help="Omit technical suffix (--ar, quality tags, etc.)"
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Output compact format (pipe-separated, truncated)"
    )
    parser.add_argument(
        "-o", "--output",
        help="Output file (default: stdout)"
    )
    
    args = parser.parse_args()
    
    # Load profile
    try:
        with open(args.input, "r", encoding="utf-8") as f:
            profile = json.load(f)
    except FileNotFoundError:
        print(f"Error: File not found: {args.input}", file=sys.stderr)
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON: {e}", file=sys.stderr)
        sys.exit(1)
    
    # Format
    formatter = ImagePromptFormatter(
        style=args.style,
        include_technical=not args.no_technical
    )
    
    if args.compact:
        prompt = formatter.format_compact(profile)
    else:
        prompt = formatter.format(profile)
    
    # Output
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(prompt)
        print(f"Written to {args.output}")
    else:
        print(prompt)


if __name__ == "__main__":
    main()
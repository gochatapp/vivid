"""Helpers for local chat role and persona definition files."""

from pathlib import Path

from .config import CHAT_PERSONAS_DIR, CHAT_ROLES_DIR


def _definition_files(directory: Path, exclude_opening_scenes: bool = False) -> list[Path]:
    files = {}
    # Prefer Markdown definitions when both formats exist for the same stem.
    for suffix in (".md", ".txt"):
        for path in directory.glob(f"*{suffix}"):
            if exclude_opening_scenes and path.stem.endswith("+opening_scene"):
                continue
            files.setdefault(path.stem, path)
    return sorted(files.values(), key=lambda path: path.name.casefold())


def get_chat_role_files(directory: Path = CHAT_ROLES_DIR) -> list[Path]:
    return _definition_files(directory, exclude_opening_scenes=True)


def get_chat_persona_files(directory: Path = CHAT_PERSONAS_DIR) -> list[Path]:
    return [
        path for path in _definition_files(
            directory,
            exclude_opening_scenes=True,
        )
        if path.stem not in {
            "thumb",
            "image",
            "image_prompt",
        }
        and not path.stem.endswith((".image", ".gist_id"))
    ]


def find_chat_role_file(name: str, directory: Path = CHAT_ROLES_DIR) -> Path | None:
    return _find_definition_file(directory, name)


def find_chat_persona_file(name: str, directory: Path = CHAT_PERSONAS_DIR) -> Path | None:
    return _find_definition_file(directory, name)


def _find_definition_file(directory: Path, name: str) -> Path | None:
    # .md is the preferred format for new files, while .txt remains supported
    # for legacy and published definitions.
    for suffix in (".md", ".txt"):
        path = directory / f"{name}{suffix}"
        if path.is_file():
            return path
    return None

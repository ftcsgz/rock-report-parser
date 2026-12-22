"""Verify the source map, relative documentation links and frontend imports offline."""
from pathlib import Path
import argparse
import re

ROOT = Path(__file__).resolve().parents[1]


def maintained():
    for path in ROOT.iterdir():
        if path.is_file() and (path.suffix in {".py", ".md", ".txt", ".bat", ".ini"}
                               or path.name in {".gitignore", ".gitattributes", ".env.example", "LICENSE"}):
            yield path
    for name in ("app", "static", "scripts", "tests", "sql", ".github", "docs"):
        for path in (ROOT / name).rglob("*"):
            if path.is_file() and not {"__pycache__", ".pytest_cache"}.intersection(path.parts):
                yield path


def verify():
    files = sorted(maintained())
    file_names = {path.relative_to(ROOT).as_posix() for path in files}
    links = set()
    errors = []
    for path in files:
        source = path.relative_to(ROOT).as_posix()
        if path.suffix not in (".md", ".js", ".mjs", ".html") or "vendor" in path.parts:
            continue
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix == ".md":
            refs = re.findall(r"\]\(([^)]+)\)", text)
            if source == "PROJECT_MAP.md":
                links.update(refs)
        elif path.suffix == ".html":
            refs = re.findall(r"""(?:src=|href=|import\()["'](/static/[^"']+)""", text)
        else:
            refs = re.findall(r"""(?:from\s*|import\s*\(?\s*)["'](\.{1,2}/[^"']+)""", text)
        for ref in refs:
            if ref.startswith(("https://", "http://", "#")):
                continue
            target = re.split(r"[?#]", ref, maxsplit=1)[0]
            resolved = ((ROOT / target[1:]) if target.startswith("/") else path.parent / target).resolve()
            if not resolved.is_relative_to(ROOT) or resolved.relative_to(ROOT).as_posix() not in file_names:
                errors.append(f"{source} -> {ref}")
    errors.extend(f"Not listed in PROJECT_MAP.md: {name}" for name in sorted(file_names - links))
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"{len(files)} files checked. Project map, documentation links and static imports resolved.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["verify"])
    parser.parse_args()
    verify()

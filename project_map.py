"""Generate a local-first JSON project map for a source repository."""

from __future__ import annotations

import argparse
import ast
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

DEFAULT_EXCLUDES = {
    ".git",
    ".hg",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "release",
    "venv",
}

DEFAULT_EXCLUDE_FILES = {"project-map.json"}

LANGUAGE_BY_SUFFIX = {
    ".c": "C",
    ".cc": "C++",
    ".cpp": "C++",
    ".css": "CSS",
    ".go": "Go",
    ".h": "C/C++ Header",
    ".html": "HTML",
    ".java": "Java",
    ".js": "JavaScript",
    ".jsx": "JavaScript React",
    ".md": "Markdown",
    ".py": "Python",
    ".rs": "Rust",
    ".sh": "Shell",
    ".ts": "TypeScript",
    ".tsx": "TypeScript React",
    ".yml": "YAML",
    ".yaml": "YAML",
}

DOC_NAMES = {"README", "CHANGELOG", "CONTRIBUTING", "DEVELOPMENT", "AGENTS"}


@dataclass(frozen=True)
class DirectoryNode:
    id: str
    path: str
    name: str
    parent: str | None


@dataclass(frozen=True)
class FileNode:
    id: str
    path: str
    name: str
    parent: str
    suffix: str
    language: str | None
    size_bytes: int
    role: str
    headings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    type: str
    detail: str | None = None


def path_id(kind: str, rel_path: str) -> str:
    return f"{kind}:{rel_path or '.'}"


def normalize_rel(path: Path, root: Path) -> str:
    rel = path.relative_to(root).as_posix()
    return "" if rel == "." else rel


def should_skip_dir(path: Path, excludes: set[str]) -> bool:
    return path.name in excludes or path.name.startswith(".") and path.name != ".github"


def detect_language(path: Path) -> str | None:
    return LANGUAGE_BY_SUFFIX.get(path.suffix.lower())


def detect_role(path: Path, rel_path: str) -> str:
    lowered = rel_path.lower()
    stem_upper = path.stem.upper()
    if stem_upper in DOC_NAMES or path.suffix.lower() in {".md", ".rst", ".txt"}:
        return "documentation"
    if "/test" in f"/{lowered}" or lowered.startswith("test") or path.name.startswith("test_"):
        return "test"
    if path.name.endswith((".test.js", ".test.ts", ".spec.js", ".spec.ts")):
        return "test"
    if path.name in {"package.json", "requirements.txt", "pyproject.toml", "go.mod", "Cargo.toml"}:
        return "manifest"
    if path.suffix.lower() in {".yml", ".yaml", ".json", ".toml", ".ini"}:
        return "configuration"
    return "source"


def read_text(path: Path, max_bytes: int = 500_000) -> str | None:
    try:
        if path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None
    except OSError:
        return None


def markdown_headings(path: Path) -> list[str]:
    if path.suffix.lower() not in {".md", ".markdown"}:
        return []
    text = read_text(path)
    if text is None:
        return []
    headings = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            marker, _, title = stripped.partition(" ")
            if marker and set(marker) == {"#"} and title:
                headings.append(title.strip())
    return headings


def python_imports(path: Path) -> Iterable[str]:
    text = read_text(path)
    if text is None:
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append("." * node.level + node.module)
    return imports


def text_imports(path: Path) -> Iterable[str]:
    text = read_text(path)
    if text is None:
        return []
    imports: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("import ", "from ")) or stripped.startswith("const ") and "require(" in stripped:
            imports.append(stripped[:200])
    return imports


def import_edges(file_node: FileNode, path: Path) -> list[Edge]:
    suffix = path.suffix.lower()
    if suffix == ".py":
        imports = python_imports(path)
    elif suffix in {".js", ".jsx", ".ts", ".tsx"}:
        imports = text_imports(path)
    else:
        imports = []
    return [
        Edge(file_node.id, f"module:{name}", "imports", name)
        for name in sorted(set(imports))
    ]


def likely_source_for_test(test_path: str, file_ids: set[str]) -> str | None:
    path = Path(test_path)
    candidates = []
    name = path.name
    if name.startswith("test_"):
        candidates.append(path.with_name(name.removeprefix("test_")))
    for marker in (".test", ".spec"):
        if marker in path.stem:
            candidates.append(path.with_name(path.stem.split(marker)[0] + path.suffix))
    if path.parts and path.parts[0] in {"test", "tests"}:
        nested = Path(*path.parts[1:])
        candidates.append(nested)
        candidates.append(Path("src", nested))
        if nested.name.startswith("test_"):
            source_name = nested.name.removeprefix("test_")
            candidates.append(nested.with_name(source_name))
            candidates.append(Path("src", nested.with_name(source_name)))
    for candidate in candidates:
        candidate_id = path_id("file", candidate.as_posix())
        if candidate_id in file_ids:
            return candidate_id
    return None


def scan_project(root: Path, excludes: set[str] | None = None) -> dict:
    root = root.resolve()
    excludes = set(DEFAULT_EXCLUDES if excludes is None else excludes)
    directories: list[DirectoryNode] = []
    files: list[FileNode] = []
    edges: list[Edge] = []

    for current, dirnames, filenames in os.walk(root):
        current_path = Path(current)
        dirnames[:] = sorted(d for d in dirnames if not should_skip_dir(Path(d), excludes))
        rel_dir = normalize_rel(current_path, root)
        parent_rel = normalize_rel(current_path.parent, root) if current_path != root else None
        directory = DirectoryNode(
            id=path_id("dir", rel_dir),
            path=rel_dir or ".",
            name=current_path.name,
            parent=path_id("dir", parent_rel) if parent_rel is not None else None,
        )
        directories.append(directory)
        if directory.parent:
            edges.append(Edge(directory.parent, directory.id, "contains"))

        for filename in sorted(filenames):
            if filename in DEFAULT_EXCLUDE_FILES:
                continue
            path = current_path / filename
            rel_file = normalize_rel(path, root)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            file_node = FileNode(
                id=path_id("file", rel_file),
                path=rel_file,
                name=filename,
                parent=directory.id,
                suffix=path.suffix.lower(),
                language=detect_language(path),
                size_bytes=size,
                role=detect_role(path, rel_file),
                headings=markdown_headings(path),
            )
            files.append(file_node)
            edges.append(Edge(directory.id, file_node.id, "contains"))
            edges.extend(import_edges(file_node, path))

    file_ids = {file_node.id for file_node in files}
    for file_node in files:
        if file_node.role != "test":
            continue
        source_id = likely_source_for_test(file_node.path, file_ids)
        if source_id:
            edges.append(Edge(file_node.id, source_id, "likely_tests"))

    languages = sorted({file_node.language for file_node in files if file_node.language})
    return {
        "schema_version": 1,
        "root": str(root),
        "summary": {
            "directories": len(directories),
            "files": len(files),
            "edges": len(edges),
            "languages": languages,
        },
        "directories": [asdict(directory) for directory in directories],
        "files": [asdict(file_node) for file_node in files],
        "edges": [asdict(edge) for edge in edges],
        "future_integrations": [
            "Neo4j export can load this JSON as graph nodes and relationships.",
            "personal-rag or Codex briefs can consume project-map.json as compact repo context.",
        ],
    }


def write_project_map(project_map: dict, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(project_map, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate a local JSON project map.")
    parser.add_argument("root", nargs="?", default=".", help="Repository or project directory to scan.")
    parser.add_argument("-o", "--output", default="project-map.json", help="JSON output path.")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Directory name to exclude. Can be passed more than once.",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    excludes = DEFAULT_EXCLUDES | set(args.exclude)
    project_map = scan_project(Path(args.root), excludes=excludes)
    write_project_map(project_map, Path(args.output))
    print(
        "Wrote {output} with {files} files and {edges} relationships.".format(
            output=args.output,
            files=project_map["summary"]["files"],
            edges=project_map["summary"]["edges"],
        )
    )


if __name__ == "__main__":
    main()

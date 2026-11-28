"""Recursive OCR with scoped ownership of generated Markdown."""

import hashlib
import json
import os
import re
import stat
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.parse import quote

from ocr import INPUT_EXTENSIONS, ModelDownloadError, recognize, save_markdown, write_text_atomically

INDEX_NAME = "ocr-index.md"
STATE_DIRECTORY = ".ocr-markdown"
FileVersion = tuple[int, int, int, str]


@dataclass
class BatchReport:
    completed: int = 0
    issues: list[str] = field(default_factory=list)
    index: Path | None = None


@dataclass(frozen=True)
class Entry:
    source: str | None
    versions: tuple[FileVersion, ...]


def is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def safe_path(root: Path, relative: str) -> Path:
    path = root
    for part in PurePosixPath(relative).parts:
        path /= part
        if is_link(path):
            raise ValueError(f"Пропущена ссылка или точка подключения: {relative}")
    return path


def valid_relative(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        bool(path.parts)
        and not path.is_absolute()
        and all(part.rstrip(" .") == part for part in path.parts)
        and ":" not in value
        and "\\" not in value
        and path.as_posix() == value
        and path.parts[0].casefold() != STATE_DIRECTORY
    )


def read_entries(state: Path) -> dict[str, Entry]:
    try:
        raw = json.loads(state.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (ValueError, UnicodeError) as error:
        raise ValueError("Служебный список OCR повреждён. Файлы не изменены.") from error

    entries = {}
    try:
        for path, item in raw.items():
            source = item["source"]
            versions = tuple(tuple(version) for version in item["versions"])
            valid_source = (
                re.fullmatch(r"ocr-index(?:-\d+)?\.md", path)
                if source is None else
                valid_relative(source)
                and PurePosixPath(source).suffix.lower() in INPUT_EXTENSIONS
                and str(PurePosixPath(source).with_suffix(".md")) == path
            )
            if not (valid_source and valid_relative(path) and 1 <= len(versions) <= 2
                    and all(len(version) == 4 and all(type(value) is int for value in version[:3])
                            and re.fullmatch(r"[0-9a-f]{64}", version[3]) for version in versions)):
                raise ValueError
            entries[path] = Entry(source, versions)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError("Служебный список OCR повреждён. Файлы не изменены.") from error
    return entries


def write_entries(state: Path, entries: dict[str, Entry]) -> None:
    data = {path: {"source": item.source, "versions": item.versions} for path, item in entries.items()}
    write_text_atomically(state, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def open_batch_state(root: Path):
    directory = root / STATE_DIRECTORY
    if is_link(directory) or is_link(directory / "lock") or is_link(directory / "outputs.json"):
        raise ValueError("Служебная папка OCR содержит ссылку. Файлы не изменены.")
    directory.mkdir(exist_ok=True)
    with (directory / "lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("С этой папкой уже работает другой экземпляр OCR Markdown.") from error
        state = directory / "outputs.json"
        yield state, read_entries(state)


def discover(root: Path, issues: list[str]) -> list[Path]:
    files = []
    for directory, folders, names in os.walk(root, onerror=lambda error: issues.append(str(error))):
        parent = Path(directory)
        folders[:] = [
            name for name in folders
            if name.casefold() != STATE_DIRECTORY and not is_link(parent / name)
        ]
        for name in names:
            file = parent / name
            if file.suffix.lower() in INPUT_EXTENSIONS and not is_link(file) and file.is_file():
                files.append(file)
    return sorted(files, key=lambda file: file.as_posix().casefold())


def file_version(path: Path) -> FileVersion:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        for data in iter(lambda: stream.read(128 * 1024), b""):
            digest.update(data)
    return info.st_dev, info.st_ino, info.st_mtime_ns, digest.hexdigest()


def previous_version(path: Path, entry: Entry | None, source: str | None) -> FileVersion | None:
    if not path.exists():
        return None
    # A document takes priority over an unchanged index occupying its same-stem target.
    if not path.is_file() or entry is None or (entry.source is not None and entry.source != source):
        raise FileExistsError("Файл Markdown с таким именем уже существует.")
    version = file_version(path)
    if version not in entry.versions:
        raise FileExistsError("Файл Markdown изменён вручную.")
    return version


def write_output(
    root: Path, state: Path, entries: dict[str, Entry], relative: str,
    source: str | None, text: str,
) -> None:
    path = safe_path(root, relative)
    old_entry = entries.get(relative)
    previous = previous_version(path, old_entry, source)

    def record_version(temporary: Path) -> None:
        published = file_version(temporary)
        # Persist both versions before publication so an interrupted write stays recoverable.
        versions = (previous, published) if previous is not None else (published,)
        entries[relative] = Entry(source, versions)
        write_entries(state, entries)

    try:
        save_markdown(path, text, replace=previous is not None, before_publish=record_version)
    except (OSError, ValueError):
        if old_entry is None:
            entries.pop(relative, None)
        else:
            entries[relative] = old_entry
        raise
    entries[relative] = Entry(source, entries[relative].versions[-1:])


def index_text(paths: list[str]) -> str:
    lines = ["# Распознанные документы", ""]
    for path in sorted(paths, key=str.casefold):
        label = re.sub(r"([\[\]`*_])", r"\\\1", path)
        lines.append(f"- [{label}]({quote(path, safe='/')})")
    return "\n".join(lines) + "\n"


def write_index(
    root: Path, state: Path, entries: dict[str, Entry], report: BatchReport,
    reserved_names: set[str],
) -> None:
    available = []
    for path, item in entries.items():
        if item.source is not None:
            try:
                if safe_path(root, path).is_file():
                    available.append(path)
            except (OSError, ValueError) as error:
                report.issues.append(f"{path} — {error}")
    if not available:
        return

    # Reuse our index if possible, otherwise find a name that leaves existing files alone.
    number = 1
    text = index_text(available)
    while True:
        name = INDEX_NAME if number == 1 else f"ocr-index-{number}.md"
        number += 1
        if name in reserved_names:
            continue
        try:
            write_output(root, state, entries, name, None, text)
        except FileExistsError:
            continue
        else:
            report.index = root / name
            return


def run_batch(
    root: Path,
    on_progress: Callable[[str], None] | None = None,
    on_download: Callable[[], None] | None = None,
) -> BatchReport:
    root = root.resolve(strict=True)
    report = BatchReport()
    with open_batch_state(root) as (state, entries):
        sources = discover(root, report.issues)
        targets = Counter(source.with_suffix(".md").as_posix().casefold() for source in sources)
        seen = len(sources)
        if not seen and not report.issues:
            report.issues.append("В папке и подпапках нет файлов PDF, JPG или PNG.")
        for number, source in enumerate(sources, start=1):
            relative = source.relative_to(root).as_posix()
            destination = source.with_suffix(".md")
            output = destination.relative_to(root).as_posix()
            if on_progress is not None:
                on_progress(f"{number} из {seen} · {relative}")
            if targets[destination.as_posix().casefold()] > 1:
                report.issues.append(f"{relative} — несколько исходников имеют одно имя .md.")
                continue
            try:
                previous_version(safe_path(root, output), entries.get(output), relative)
                markdown = recognize(source, on_download)
                write_output(root, state, entries, output, relative, markdown)
            except ModelDownloadError as error:
                report.issues.append(f"{relative} — {error} Обработка папки остановлена.")
                break
            except (OSError, RuntimeError, ValueError) as error:
                report.issues.append(f"{relative} — {error}")
            else:
                report.completed += 1
        try:
            reserved_names = {source.with_suffix(".md").name.casefold() for source in sources if source.parent == root}
            write_index(root, state, entries, report, reserved_names)
        except (OSError, RuntimeError, ValueError) as error:
            report.issues.append(f"Не удалось сохранить список путей — {error}")
        if entries or state.exists():
            write_entries(state, entries)
    return report


def delete_batch(root: Path) -> BatchReport:
    root = root.resolve(strict=True)
    report = BatchReport()
    if not (root / STATE_DIRECTORY).exists():
        return report
    with open_batch_state(root) as (state, entries):
        for relative, entry in list(entries.items()):
            try:
                path = safe_path(root, relative)
                if path.exists():
                    previous_version(path, entry, entry.source)
                    path.unlink()
                    report.completed += 1
            except (OSError, ValueError) as error:
                report.issues.append(f"{relative} — {error}")
            else:
                del entries[relative]
        write_entries(state, entries)
    return report

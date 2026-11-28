"""Local document recognition and UTF-8 Markdown export."""

import os
import tempfile
from pathlib import Path
from typing import Callable

INPUT_EXTENSIONS = frozenset({".pdf", ".jpg", ".jpeg", ".png"})
MODEL = "ocria-nano"


class ModelDownloadError(RuntimeError):
    pass


def recognize(
    source: Path, on_download: Callable[[], None] | None = None, *, max_pages: int | None = None,
) -> str:
    if source.suffix.lower() not in INPUT_EXTENSIONS:
        raise ValueError("Выберите файл PDF, JPG или PNG.")
    if not source.is_file():
        raise FileNotFoundError(f"Файл не найден: {source}")

    from liteparse import models
    from liteparse.parser import LiteParse
    from liteparse.types import ParseError

    if not any(model.name == MODEL and model.complete for model in models.list()):
        if on_download is not None:
            on_download()
        try:
            models.pull(MODEL, quiet=True)
        except RuntimeError as error:
            raise ModelDownloadError(
                "Не удалось скачать OCRia-nano-1. Проверьте доступ к интернету "
                "и возможность записи в папку models рядом с программой."
            ) from error

    parser = LiteParse(
        ocr_backend=MODEL,
        ocr_failure_fatal=True,
        output_format="markdown",
        image_mode="off",
        quiet=True,
        max_pages=max_pages,
    )
    try:
        result = parser.parse(str(source))
    except ParseError as error:
        raise ValueError(f"Не удалось распознать файл: {error}") from error
    if result.total_pages > len(result.pages):
        raise ValueError("Распознаны не все страницы. Разделите PDF на части и повторите.")
    if not result.text or not result.text.strip():
        raise ValueError("Текст не найден. Попробуйте другой файл или более чёткий скан.")
    return result.text


def save_markdown(
    destination: Path, markdown: str, *, replace: bool = True,
    before_publish: Callable[[Path], None] | None = None,
) -> None:
    if destination.suffix.lower() != ".md":
        raise ValueError("Укажите имя файла с расширением .md.")
    write_text_atomically(destination, markdown, replace=replace, before_publish=before_publish)


def write_text_atomically(
    destination: Path, text: str, *, replace: bool = True,
    before_publish: Callable[[Path], None] | None = None,
) -> None:
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=destination.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(text)
        if before_publish is not None:
            before_publish(temporary_path)
        if replace:
            os.replace(temporary_path, destination)
        elif os.name == "nt":
            os.rename(temporary_path, destination)
        else:
            os.link(temporary_path, destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

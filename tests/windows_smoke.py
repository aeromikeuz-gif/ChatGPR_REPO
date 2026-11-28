"""Exercise the packaged EXE with Unicode paths, scans, and recursive cleanup."""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageFont


def run(executable: Path, mode: str, source: Path, output: Path) -> str:
    result = subprocess.run(
        [str(executable), mode, str(source), str(output)],
        timeout=300,
        check=False,
    )
    if result.returncode:
        details = output.with_suffix(".error.txt")
        if details.is_file():
            print(details.read_text(encoding="utf-8"), file=sys.stderr)
        result.check_returncode()
    return output.read_text(encoding="utf-8")


def verify_markdown(markdown: str, source: Path) -> None:
    text = markdown.upper()
    if "INVOICE" not in text or "TOTAL" not in text:
        raise AssertionError(f"Unexpected OCR output for {source.name}: {markdown!r}")


def smoke_test(build: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="OCR тест ") as folder:
        workspace = Path(folder)
        application = workspace / "программа"
        application.mkdir()
        executable = application / build.name
        shutil.copyfile(build, executable)

        documents = workspace / "документы"
        scans = documents / "папка со сканами"
        scans.mkdir(parents=True)
        photo = documents / "фото.png"
        scan = scans / "скан.pdf"
        jpeg = scans / "ещё фото.jpg"
        image = Image.new("RGB", (1250, 480), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=84)
        draw.text((80, 55), "INVOICE", font=font, fill="black")
        draw.text((80, 200), "TOTAL 421", font=font, fill="black")
        image.save(photo)
        image.save(scan, resolution=150.0)
        image.save(jpeg, quality=95)
        broken = documents / "00-broken.pdf"
        broken.write_bytes(b"This is not a PDF")
        keep = scans / "заметки.md"
        keep.write_text("Авторский текст", encoding="utf-8")
        status = workspace / "result.txt"

        verify_markdown(run(executable, "--smoke-test", photo, workspace / "single.md"), photo)
        if not any((application / "models").rglob("*.onnx")):
            raise AssertionError("OCR models were not installed next to the EXE")

        batch = json.loads(run(executable, "--smoke-batch", documents, status))
        assert batch["completed"] == 3, batch
        assert len(batch["issues"]) == 1 and broken.name in batch["issues"][0], batch
        index = documents / "ocr-index.md"
        links = index.read_text(encoding="utf-8")
        for source in (photo, scan, jpeg):
            output = source.with_suffix(".md")
            verify_markdown(output.read_text(encoding="utf-8"), source)
            assert f"({quote(output.relative_to(documents).as_posix(), safe='/')})" in links

        cleanup = json.loads(run(executable, "--smoke-delete", documents, status))
        assert cleanup == {"completed": 4, "issues": []}, cleanup
        assert not index.exists()
        for source in (photo, scan, jpeg):
            assert source.is_file()
            assert not source.with_suffix(".md").exists()
        assert keep.read_text(encoding="utf-8") == "Авторский текст"
        print("Verified portable OCR cache, three nested Markdown outputs, index, and cleanup", flush=True)


if __name__ == "__main__":
    smoke_test(Path(sys.argv[1]).resolve())

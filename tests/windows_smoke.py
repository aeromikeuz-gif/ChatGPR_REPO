"""Exercise the packaged Windows app with a photo and an image-only PDF."""

import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def smoke_test(executable: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="OCR тест ") as folder:
        directory = Path(folder)
        photo = directory / "фото.png"
        scan = directory / "скан.pdf"
        image = Image.new("RGB", (1250, 480), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=84)
        draw.text((80, 55), "INVOICE", font=font, fill="black")
        draw.text((80, 200), "TOTAL 421", font=font, fill="black")
        image.save(photo)
        image.save(scan, resolution=150.0)

        for source in (photo, scan):
            output = source.with_suffix(".md")
            result = subprocess.run(
                [str(executable), "--smoke-test", str(source), str(output)],
                timeout=300,
                check=False,
            )
            if result.returncode:
                details = output.with_suffix(".error.txt")
                if details.is_file():
                    print(details.read_text(encoding="utf-8"), file=sys.stderr)
                result.check_returncode()

            markdown = output.read_text(encoding="utf-8").upper()
            if "INVOICE" not in markdown or "TOTAL" not in markdown:
                raise AssertionError(f"Unexpected OCR output for {source.name}: {markdown!r}")
            print(f"Verified {source.name} -> {output.name}", flush=True)


if __name__ == "__main__":
    smoke_test(Path(sys.argv[1]).resolve())

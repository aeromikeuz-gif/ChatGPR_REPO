import tempfile
import unittest
from pathlib import Path

from ocr import recognize, save_markdown


class MarkdownTests(unittest.TestCase):
    def test_saves_unicode_markdown_as_utf8(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "Результат.MD"
            output.write_bytes(b"previous contents")
            markdown = "# Отчёт\n\n| Сумма |\n|---|\n| 42 |\n"

            save_markdown(output, markdown)

            self.assertEqual(output.read_bytes(), markdown.encode("utf-8"))
            self.assertEqual(list(Path(folder).iterdir()), [output])

    def test_refuses_to_export_over_a_source_document(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "scan.pdf"
            source.write_bytes(b"%PDF")
            with self.assertRaises(ValueError):
                save_markdown(source, "Новый текст")
            self.assertEqual(source.read_bytes(), b"%PDF")

    def test_rejects_unsupported_input_before_recognizing(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "notes.txt"
            source.write_text("hello", encoding="utf-8")
            with self.assertRaises(ValueError):
                recognize(source)

    def test_rejects_missing_pdf_before_recognizing(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                recognize(Path(folder) / "scan.pdf")


if __name__ == "__main__":
    unittest.main()

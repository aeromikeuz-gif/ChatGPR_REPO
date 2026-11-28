import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from batch import INDEX_NAME, delete_batch, run_batch


class BatchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def file(self, relative, data="source"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
        return path

    def recognize(self, path, on_download=None):
        if path.stem == "bad":
            raise ValueError("broken scan")
        return f"# {path.name}\n"

    def test_indexes_nested_successes_and_continues_after_error(self):
        self.file("bad.pdf")
        self.file("photo.JPG")
        self.file("sub folder/scan.PDF")
        self.file("sub folder/ignore.txt")

        with patch("batch.recognize", self.recognize):
            report = run_batch(self.root)

        self.assertEqual(report.completed, 2)
        self.assertIn("bad.pdf", report.issues[0])
        self.assertFalse((self.root / "bad.md").exists())
        self.assertFalse((self.root / "sub folder/ignore.md").exists())
        self.assertEqual((self.root / "photo.md").read_text(encoding="utf-8"), "# photo.JPG\n")
        self.assertEqual((self.root / "sub folder/scan.md").read_text(encoding="utf-8"), "# scan.PDF\n")
        index = (self.root / INDEX_NAME).read_text(encoding="utf-8")
        self.assertIn("[sub folder/scan.md](sub%20folder/scan.md)", index)
        self.assertNotIn("bad.md", index)

    def test_does_not_overwrite_existing_markdown_or_colliding_sources(self):
        self.file("owned by user.pdf")
        existing = self.file("owned by user.md", "my notes")
        self.file("same.pdf")
        self.file("same.png")

        with patch("batch.recognize", self.recognize):
            report = run_batch(self.root)

        self.assertEqual(report.completed, 0)
        self.assertTrue(any("same.pdf" in issue for issue in report.issues))
        self.assertTrue(any("same.png" in issue for issue in report.issues))
        self.assertFalse((self.root / "same.md").exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "my notes")

    def test_cleanup_removes_only_unchanged_outputs_and_its_index(self):
        self.file("sub/scan.pdf")
        self.file("sub/manual.pdf")
        untouched = self.file("untouched.md", "outside the batch")
        with patch("batch.recognize", self.recognize):
            run_batch(self.root)
        edited = self.file("sub/manual.md", "my edits")

        report = delete_batch(self.root)

        self.assertEqual(report.completed, 2)
        self.assertFalse((self.root / "sub/scan.md").exists())
        self.assertFalse((self.root / INDEX_NAME).exists())
        self.assertTrue((self.root / "sub/scan.pdf").exists())
        self.assertEqual(edited.read_text(encoding="utf-8"), "my edits")
        self.assertEqual(untouched.read_text(encoding="utf-8"), "outside the batch")

    def test_reprocessing_updates_an_owned_output_but_preserves_an_edited_one(self):
        self.file("scan.png")
        with patch("batch.recognize", self.recognize):
            run_batch(self.root)
        with patch("batch.recognize", return_value="# updated\n"):
            report = run_batch(self.root)
        output = self.root / "scan.md"
        self.assertEqual(report.completed, 1)
        self.assertEqual(output.read_text(encoding="utf-8"), "# updated\n")

        output.write_text("my text", encoding="utf-8")
        with patch("batch.recognize", return_value="# replace\n"):
            report = run_batch(self.root)
        self.assertEqual(report.completed, 0)
        self.assertEqual(output.read_text(encoding="utf-8"), "my text")

    def test_existing_index_is_preserved_and_replacement_is_tracked(self):
        user_index = self.file(INDEX_NAME, "my index")
        self.file("scan.png")
        with patch("batch.recognize", self.recognize):
            report = run_batch(self.root)

        self.assertIsNotNone(report.index)
        self.assertNotEqual(report.index, user_index)
        self.assertIn("scan.md", report.index.read_text(encoding="utf-8"))
        delete_batch(self.root)
        self.assertFalse(report.index.exists())
        self.assertEqual(user_index.read_text(encoding="utf-8"), "my index")

    def test_new_source_takes_the_place_of_an_unchanged_index(self):
        self.file("scan.png")
        with patch("batch.recognize", self.recognize):
            run_batch(self.root)

        self.file("ocr-index.pdf")
        with patch("batch.recognize", self.recognize):
            report = run_batch(self.root)

        self.assertEqual(report.completed, 2)
        self.assertEqual((self.root / INDEX_NAME).read_text(encoding="utf-8"), "# ocr-index.pdf\n")
        self.assertEqual(report.index.name, "ocr-index-2.md")
        self.assertIn("(ocr-index.md)", report.index.read_text(encoding="utf-8"))

    def test_cleanup_preserves_a_replacement_with_identical_content(self):
        self.file("scan.png")
        with patch("batch.recognize", self.recognize):
            run_batch(self.root)
        output = self.root / "scan.md"
        replacement = self.root / "replacement.md"
        replacement.write_bytes(output.read_bytes())
        replacement.replace(output)

        report = delete_batch(self.root)

        self.assertEqual(report.completed, 1)
        self.assertEqual(output.read_text(encoding="utf-8"), "# scan.png\n")

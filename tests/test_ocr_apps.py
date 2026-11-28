import importlib.util
import io
import os
import unittest

if importlib.util.find_spec("mcp") is not None:
    from unittest.mock import patch

    from starlette.testclient import TestClient

    from ocr_apps.server import Settings, create_app, MAX_BYTES, WIDGET_URI


@unittest.skipUnless(importlib.util.find_spec("mcp"), "install Apps SDK requirements")
class AppsTests(unittest.TestCase):
    def setUp(self):
        self.token = "test-" + "x" * 32
        self.settings = Settings("https://ocr.example.com", self.token)
        self.client = self.enterContext(TestClient(
            create_app(self.settings), base_url="https://ocr.example.com"
        ))
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_requires_key_before_running_ocr(self):
        with patch("ocr_apps.server.recognize") as recognize:
            response = self.client.post("/api/ocr?format=pdf", content=b"%PDF-1.7")
        self.assertEqual(response.status_code, 401)
        recognize.assert_not_called()

    def test_returns_markdown_and_removes_the_temporary_input(self):
        captured = []

        def inspect_document(path, *, max_pages):
            captured.append(path)
            self.assertEqual(path.read_bytes(), b"%PDF-1.7")
            return "# Результат"

        with patch("ocr_apps.server.recognize", inspect_document):
            response = self.client.post("/api/ocr?format=pdf", content=b"%PDF-1.7", headers=self.headers)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"markdown": "# Результат"})
        self.assertFalse(captured[0].exists())

    def test_rejects_wrong_signature_and_oversize_request(self):
        with patch("ocr_apps.server.recognize") as recognize:
            wrong = self.client.post("/api/ocr?format=png", headers=self.headers, content=b"not a png")
            size = self.client.post("/api/ocr?format=pdf",
                headers={**self.headers, "Content-Length": str(MAX_BYTES + 1)}, content=b"%PDF-1.7")
        self.assertEqual(wrong.status_code, 415)
        self.assertEqual(size.status_code, 413)
        recognize.assert_not_called()

    def test_pdf_accepts_a_header_after_a_bom(self):
        with patch("ocr_apps.server.recognize", return_value="# PDF"):
            response = self.client.post("/api/ocr?format=pdf", headers=self.headers,
                content=iter((b"\xef\xbb\xbf", b"%PD", b"F-1.7")))
        self.assertEqual(response.json(), {"markdown": "# PDF"})

    def test_widget_cors_preflight(self):
        for origin, expected in [
            ("https://abc.web-sandbox.oaiusercontent.com", 200),
            ("https://example.net", 400),
        ]:
            response = self.client.options("/api/ocr", headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            })
            self.assertEqual(response.status_code, expected)

    def rpc(self, method, params=None):
        response = self.client.post("/mcp", headers={"Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        self.assertEqual(response.status_code, 200)
        return response.json()["result"]

    def test_mcp_widget_contract(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "Test", "version": "1"}})
        tools = self.rpc("tools/list")["tools"]
        self.assertEqual([tool["name"] for tool in tools], ["open_ocr_markdown"])
        self.assertEqual(tools[0]["_meta"]["openai/outputTemplate"], WIDGET_URI)
        widget = self.rpc("resources/read", {"uri": WIDGET_URI})["contents"][0]
        self.assertEqual(widget["mimeType"], "text/html+skybridge")
        self.assertIn("https://ocr.example.com/api/ocr", widget["text"])
        self.assertNotIn(self.token, widget["text"])
        result = self.rpc("tools/call", {"name": "open_ocr_markdown", "arguments": {}})
        self.assertIn("OCR Markdown", result["content"][0]["text"])

    @unittest.skipUnless(os.environ.get("OCR_APPS_REAL_OCR") == "1", "requires OCR model and Pillow")
    def test_recognizes_a_real_scan_through_upload_endpoint(self):
        from PIL import Image, ImageDraw, ImageFont

        image = Image.new("RGB", (1250, 400), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=84)
        draw.text((80, 50), "INVOICE", font=font, fill="black")
        draw.text((80, 180), "TOTAL 421", font=font, fill="black")
        scan = io.BytesIO()
        image.save(scan, format="PDF", resolution=150.0)
        response = self.client.post("/api/ocr?format=pdf", headers=self.headers, content=scan.getvalue())
        self.assertEqual(response.status_code, 200, response.text[:500])
        markdown = response.json()["markdown"].upper()
        self.assertIn("INVOICE", markdown)
        self.assertIn("TOTAL", markdown)

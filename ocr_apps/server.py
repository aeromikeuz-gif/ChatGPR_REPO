"""MCP widget and authenticated OCR upload endpoint for ChatGPT Apps SDK."""

import hmac
import json
import os
import re
import tempfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ocr import ModelDownloadError, recognize

WIDGET_URI = "ui://widget/ocr-markdown-v1.html"
MIME = "text/html+skybridge"
TOOL = "open_ocr_markdown"
MAX_BYTES = 25 * 1024 * 1024
MAX_MARKDOWN = 512 * 1024
MAX_PAGES = 100
SIGNATURES = {"pdf": b"%PDF-", "jpg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n"}
SANDBOX_ORIGIN = r"https://(?:[a-z0-9-]+\.)?web-sandbox\.oaiusercontent\.com"
CHATGPT_ORIGINS = ["https://chatgpt.com", "https://chat.openai.com"]


@dataclass(frozen=True)
class Settings:
    public_origin: str
    access_key: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", self.public_origin):
            raise ValueError("OCR_PUBLIC_ORIGIN must be an HTTPS origin without a path.")
        if len(self.access_key) < 32 or not re.fullmatch(r"[A-Za-z0-9_-]+", self.access_key):
            raise ValueError("OCR_ACCESS_KEY must be a URL-safe secret of at least 32 characters.")


class UploadError(Exception):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(message)


async def save_upload(request: Request, path: Path, signature: bytes) -> None:
    length = request.headers.get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,20}", length):
            raise UploadError(400, "Некорректный размер файла.")
        if int(length) > MAX_BYTES:
            raise UploadError(413, "Максимальный размер файла — 25 МБ.")

    total = 0
    header = b""
    header_limit = 1024 + len(signature) - 1 if signature == SIGNATURES["pdf"] else len(signature)
    with anyio.fail_after(60):
        async with await anyio.open_file(path, "wb") as file:
            async for chunk in request.stream():
                total += len(chunk)
                if total > MAX_BYTES:
                    raise UploadError(413, "Максимальный размер файла — 25 МБ.")
                if len(header) < header_limit:
                    header += chunk[:header_limit - len(header)]
                    if len(header) == header_limit and signature not in header:
                        raise UploadError(415, "Содержимое файла не соответствует выбранному формату.")
                await file.write(chunk)
    if signature not in header:
        raise UploadError(415, "Файл пуст или не соответствует выбранному формату.")


def make_response(payload: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})


def create_app(settings: Settings):
    html = Path(__file__).with_name("widget.html").read_text(encoding="utf-8")
    html = html.replace("__OCR_ENDPOINT__", json.dumps(settings.public_origin + "/api/ocr"))
    html = html.replace("__MAX_BYTES__", str(MAX_BYTES))
    server = Server("OCR Markdown")

    @server.list_tools()
    async def tools():
        return [types.Tool(
            name=TOOL,
            title="OCR Markdown",
            description="Открывает виджет для распознавания PDF и фотографий в Markdown. "
                        "Предложите выбрать файлы внутри виджета.",
            inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
            annotations=types.ToolAnnotations(readOnlyHint=True, openWorldHint=False),
            _meta={
                "openai/outputTemplate": WIDGET_URI,
                "openai/toolInvocation/invoking": "Открываю OCR Markdown…",
                "openai/toolInvocation/invoked": "OCR Markdown открыт",
            },
        )]

    @server.list_resources()
    async def resources():
        return [types.Resource(uri=WIDGET_URI, name="OCR Markdown", mimeType=MIME)]

    @server.read_resource()
    async def read_resource(uri):
        if str(uri) != WIDGET_URI:
            raise ValueError("Unknown widget")
        return [ReadResourceContents(
            content=html,
            mime_type=MIME,
            meta={"openai/widgetCSP": {"connect_domains": [settings.public_origin], "resource_domains": []}},
        )]

    @server.call_tool()
    async def call_tool(name, arguments):
        return types.CallToolResult(content=[types.TextContent(
            type="text",
            text="OCR Markdown открыт. Выберите файлы в виджете и проверьте результат перед передачей в диалог.",
        )])

    manager = StreamableHTTPSessionManager(
        server, stateless=True, json_response=True,
        security_settings=TransportSecuritySettings(
            allowed_hosts=[urlsplit(settings.public_origin).netloc, "127.0.0.1:*", "localhost:*"],
            allowed_origins=[settings.public_origin, *CHATGPT_ORIGINS],
        ),
    )

    @asynccontextmanager
    async def lifespan(app):
        app.state.active_upload = anyio.Semaphore(1)
        async with manager.run():
            yield

    class McpEndpoint:
        async def __call__(self, scope, receive, send):
            await manager.handle_request(scope, receive, send)

    async def ocr_endpoint(request: Request):
        authorization = request.headers.get("authorization", "").encode("utf-8")
        if not hmac.compare_digest(authorization, f"Bearer {settings.access_key}".encode()):
            return make_response({"error": "Неверный ключ OCR-сервера."}, 401)
        file_format = request.query_params.get("format", "")
        if file_format not in SIGNATURES:
            return make_response({"error": "Поддерживаются PDF, JPG и PNG."}, 415)

        semaphore = request.app.state.active_upload
        try:
            semaphore.acquire_nowait()
        except anyio.WouldBlock:
            return make_response({"error": "Сервер занят. Повторите обработку через несколько секунд."}, 429)

        try:
            with tempfile.TemporaryDirectory(prefix="ocr-apps-") as folder:
                path = Path(folder) / f"document.{file_format}"
                await save_upload(request, path, SIGNATURES[file_format])
                markdown = await anyio.to_thread.run_sync(lambda: recognize(path, max_pages=MAX_PAGES))
            if len(markdown.encode("utf-8")) > MAX_MARKDOWN:
                return make_response({"error": "Markdown слишком большой. Разделите исходный документ."}, 422)
            return make_response({"markdown": markdown})
        except UploadError as error:
            return make_response({"error": str(error)}, error.status)
        except (TimeoutError, ClientDisconnect):
            return make_response({"error": "Загрузка не завершилась. Повторите попытку."}, 408)
        except ModelDownloadError:
            return make_response({"error": "OCR-модель недоступна на сервере."}, 503)
        except (ValueError, RuntimeError):
            return make_response({"error": "Не удалось распознать файл. Для PDF поддерживается до 100 страниц."}, 422)
        except OSError:
            return make_response({"error": "Сервер не смог обработать временный файл."}, 503)
        finally:
            semaphore.release()

    app = Starlette(lifespan=lifespan, routes=[
        Route("/mcp", endpoint=McpEndpoint(), methods=["GET", "POST", "DELETE"]),
        Route("/api/ocr", endpoint=ocr_endpoint, methods=["POST"]),
    ])
    return CORSMiddleware(
        app, allow_origins=CHATGPT_ORIGINS, allow_origin_regex=SANDBOX_ORIGIN,
        allow_methods=["POST"], allow_headers=["authorization", "content-type"],
    )


def app_from_env():
    return create_app(Settings(os.environ.get("OCR_PUBLIC_ORIGIN", ""), os.environ.get("OCR_ACCESS_KEY", "")))

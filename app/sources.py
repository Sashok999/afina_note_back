import asyncio
import socket
import subprocess
import sys
from io import BytesIO
from ipaddress import ip_address
from pathlib import Path
from zipfile import ZipFile

import aiohttp
from bs4 import BeautifulSoup
from fastapi import HTTPException, UploadFile
from yarl import URL

LIMIT = 10 * 1024**2
PAGE_LIMIT = 2 * 1024**2
MAX_TEXT = 300_000


def extract(data, kind):
    if kind == "txt":
        if b"\x00" in data or data.startswith((b"%PDF", b"PK\x03\x04")):
            raise ValueError()
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1251")
    if kind == "pdf":
        from pypdf import PdfReader

        if not data.startswith(b"%PDF-"):
            raise ValueError()
        pdf = PdfReader(BytesIO(data))
        if pdf.is_encrypted or len(pdf.pages) > 400:
            raise ValueError()
        return "\n".join(page.extract_text() for page in pdf.pages)
    with ZipFile(BytesIO(data)) as archive:
        if (
            len(archive.infolist()) > 3000
            or sum(f.file_size for f in archive.infolist()) > 60 * 1024**2
        ):
            raise ValueError()
    if kind == "docx":
        from docx import Document
        from docx.text.paragraph import Paragraph

        doc = Document(BytesIO(data))
        return "\n".join(
            block.text if isinstance(block, Paragraph) else table_text(block)
            for block in doc.iter_inner_content()
        )
    if kind == "pptx":
        from pptx import Presentation

        slides = Presentation(BytesIO(data)).slides
        return "\n".join(
            table_text(s.table) if s.has_table else getattr(s, "text", "")
            for slide in slides
            for s in slide.shapes
        )
    raise ValueError()


def table_text(table):
    return "\n".join(" | ".join(c.text for c in row.cells) for row in table.rows)


def clean(text):
    text = "\n".join(line.strip() for line in text.splitlines() if line.strip()).strip()
    if not text or any(ord(c) < 32 and c not in "\t\n" for c in text):
        raise HTTPException(
            422, "Нет читаемого текста. Для сканов требуется распознавание."
        )
    if len(text) > MAX_TEXT:
        raise HTTPException(413, "Допустимо до 300 000 символов на проект.")
    return text


def document(file: UploadFile):
    name = Path(file.filename or "").name
    kind = Path(name).suffix.lower()[1:]
    if kind not in {"pdf", "txt", "docx", "pptx"} or len(name) > 240 or "\0" in name:
        raise HTTPException(415, "Нужен PDF, DOCX, PPTX или TXT с коротким именем.")
    data = file.file.read(LIMIT + 1)
    if not 0 < len(data) <= LIMIT:
        raise HTTPException(413, "Загрузите непустой файл до 10 МБ.")
    try:
        # Изолируем парсер от сервера, ограничиваем время и память.
        proc = subprocess.run(
            [sys.executable, "-I", __file__, kind],
            input=data,
            capture_output=True,
            check=True,
            timeout=22,
        )
    except subprocess.SubprocessError:
        raise HTTPException(
            422,
            f"Не удалось прочитать {name}. Проверьте формат, объём и защиту паролем.",
        )
    return name, kind, data, clean(proc.stdout.decode())


def public_socket(info):
    # Проверяем именно конечный адрес соединения, включая числовые адреса и ответ DNS.
    family, socktype, proto, _, addr = info
    ip = ip_address(addr[0])
    if ip.version != 4 or not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise OSError("Запрещённый адрес")
    return socket.socket(family, socktype, proto)


async def download(link):
    url = URL(link)
    if (
        len(link) > 2048
        or url.scheme not in {"http", "https"}
        or not url.host
        or ":" in url.host
        or "\x00" in link
        or url.user is not None
        or url.password is not None
        or url.port != (443 if url.scheme == "https" else 80)
    ):
        raise ValueError()
    connector = aiohttp.TCPConnector(
        family=socket.AF_INET, socket_factory=public_socket
    )
    async with (
        aiohttp.ClientSession(
            connector=connector,
            timeout=aiohttp.ClientTimeout(total=10),
            auto_decompress=False,
            trust_env=False,
        ) as session,
        session.get(
            url, allow_redirects=False, headers={"Accept-Encoding": "identity"}
        ) as res,
    ):
        if (
            res.status != 200
            or res.content_type not in ("text/html", "text/plain")
            or res.headers.get("Content-Encoding", "identity") != "identity"
        ):
            raise ValueError()
        data = bytearray()
        async for chunk in res.content.iter_chunked(65536):
            data.extend(chunk)
            if len(data) > PAGE_LIMIT:
                raise HTTPException(413, "Веб-страница больше 2 МБ.")
        return bytes(data), res.content_type, res.charset


def webpage(link):
    try:
        data, mime, charset = asyncio.run(download(link))
        if mime == "text/html":
            html = BeautifulSoup(data, "html.parser", from_encoding=charset)
            for tag in html(
                ["style", "script", "noscript", "nav", "footer", "header", "svg"]
            ):
                tag.decompose()
            text = (html.find("main") or html).get_text("\n", strip=True)
        else:
            text = data.decode(charset or "utf-8")
        return link, "url", data, clean(text)
    except (ValueError, LookupError, TimeoutError, aiohttp.ClientError, OSError):
        raise HTTPException(
            422,
            "Нужна прямая ссылка на публичную текстовую страницу без перенаправления.",
        )


def split_text(text):
    start = 0
    while start < len(text):
        end = min(start + 4000, len(text))
        if end < len(text):
            split = max(text.rfind(c, start + 3000, end) for c in ("\n", " "))
            if split > start:
                end = split + 1
        yield text[start:end]
        start = end


if __name__ == "__main__":
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    result = extract(sys.stdin.buffer.read(), sys.argv[1])
    sys.stdout.buffer.write(result[: MAX_TEXT + 1].encode())

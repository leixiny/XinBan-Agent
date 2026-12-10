"""
Attachment - 聊天附件解析

支持格式：
- 纯文本类：txt / md / csv / json / log
- 文档类：pdf / docx / xlsx（转成文本供模型理解）
- 图片类：png / jpg / jpeg / webp / bmp / gif（保留原始字节，供多模态模型或人工查看）

设计原则：
1. 解析失败不影响整条消息，错误信息单独回传
2. 单文件与总量都有字符上限，防止超长文本撑爆上下文
3. 图片不做 OCR，交给多模态模型或用户自己描述
"""

import base64
import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_FILE_BYTES = 10 * 1024 * 1024      # 单文件 10MB
MAX_CHARS_PER_FILE = 8000              # 单文件最多提取 8000 字
MAX_CHARS_TOTAL = 20000                # 所有附件合计上限

TEXT_EXTS = {".txt", ".md", ".csv", ".json", ".log", ".py", ".yaml", ".yml"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
DOC_EXTS = {".pdf", ".docx", ".xlsx", ".xls"}

SUPPORTED_EXTS = TEXT_EXTS | IMAGE_EXTS | DOC_EXTS


@dataclass
class Attachment:
    """一个已解析的附件"""
    name: str
    mime: str = ""
    size: int = 0
    kind: str = "unknown"          # text / image / document / unknown
    text: str = ""                 # 提取出的文本（图片为空）
    data: Optional[bytes] = field(default=None, repr=False)  # 原始字节（图片用）
    error: Optional[str] = None

    def to_meta(self) -> Dict[str, Any]:
        """给前端展示用的轻量信息（不含原始字节）"""
        return {
            "name": self.name,
            "kind": self.kind,
            "size": self.size,
            "error": self.error,
            "text_preview": self.text[:200],
        }


# ==================== 解析入口 ====================
def parse_attachment(name: str, data: bytes, mime: str = "") -> Attachment:
    """按扩展名分派解析器，失败时返回带 error 的附件对象"""
    ext = Path(name).suffix.lower()
    att = Attachment(name=name, mime=mime, size=len(data), data=data)

    if len(data) > MAX_FILE_BYTES:
        att.error = f"文件超过 {MAX_FILE_BYTES // 1024 // 1024}MB 上限"
        return att

    try:
        if ext in IMAGE_EXTS:
            att.kind = "image"
            att.text = _describe_image(data)
        elif ext in TEXT_EXTS:
            att.kind = "text"
            att.text = _read_text(data)
        elif ext in DOC_EXTS:
            att.kind = "document"
            att.text = _read_document(ext, data)
        else:
            att.kind = "unknown"
            att.error = f"暂不支持的格式：{ext or '(无扩展名)'}"
    except Exception as exc:  # noqa: BLE001
        att.error = f"解析失败：{exc}"

    if att.text and len(att.text) > MAX_CHARS_PER_FILE:
        att.text = att.text[:MAX_CHARS_PER_FILE] + "\n...(内容过长已截断)"

    return att


# ==================== 各类型解析器 ====================
def _read_text(data: bytes) -> str:
    for encoding in ("utf-8", "gbk", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _read_document(ext: str, data: bytes) -> str:
    if ext == ".pdf":
        return _read_pdf(data)
    if ext == ".docx":
        return _read_docx(data)
    if ext in (".xlsx", ".xls"):
        return _read_excel(data)
    return ""


def _read_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text() or "") for p in reader.pages[:30]]
        text = "\n".join(pages).strip()
        if text:
            return text
    except Exception:  # noqa: BLE001
        pass

    # 降级：pdfplumber
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = [(p.extract_text() or "") for p in pdf.pages[:30]]
        return "\n".join(pages).strip()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"PDF 文本提取失败（可能是扫描件）：{exc}") from exc


def _read_docx(data: bytes) -> str:
    from docx import Document

    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _read_excel(data: bytes) -> str:
    import pandas as pd

    sheets = pd.read_excel(io.BytesIO(data), sheet_name=None)
    parts = []
    for sheet_name, df in sheets.items():
        parts.append(f"[工作表：{sheet_name}]")
        parts.append(df.head(50).to_csv(index=False))
    return "\n".join(parts)


def _describe_image(data: bytes) -> str:
    """图片不提取文字，只给尺寸信息；内容交给多模态模型或用户描述"""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as img:
            return f"（图片，尺寸 {img.width}×{img.height}）"
    except Exception:  # noqa: BLE001
        return "（图片）"


# ==================== 组装成模型上下文 ====================
def build_context(attachments: List[Attachment]) -> str:
    """把附件内容拼成一段文本，供规则路径与模型提示词使用"""
    if not attachments:
        return ""

    blocks: List[str] = []
    total = 0

    for att in attachments:
        if att.error:
            blocks.append(f"[附件 {att.name}] 解析失败：{att.error}")
            continue

        if att.kind == "image":
            blocks.append(f"[附件 {att.name}] 图片已接收{att.text}，请结合用户描述处理")
            continue

        if not att.text.strip():
            blocks.append(f"[附件 {att.name}] 未提取到文本内容")
            continue

        remain = MAX_CHARS_TOTAL - total
        if remain <= 0:
            blocks.append("（后续附件内容超长已省略）")
            break

        body = att.text[:remain]
        total += len(body)
        blocks.append(f"[附件 {att.name}]\n{body}")

    return "\n\n".join(blocks)


def to_data_url(att: Attachment) -> Optional[str]:
    """图片转 data URL，供多模态模型使用"""
    if att.kind != "image" or not att.data:
        return None
    mime = att.mime or _guess_mime(att.name)
    encoded = base64.b64encode(att.data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _guess_mime(name: str) -> str:
    ext = Path(name).suffix.lower().lstrip(".")
    return {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
            "webp": "image/webp", "bmp": "image/bmp", "gif": "image/gif"}.get(ext, "image/png")

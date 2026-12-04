"""图片上传接口。

单独一个 APIRouter，不碰 main.py，主干那边加两行 include_router 就能挂上。
配套的 /ocr/confirm 是为了让「识别—确认—入库」自己先跑通，
等主干有统一的确认接口了，把这段删掉改调即可。

    python upload.py      # 起在 8001，打开 /docs 就能传图

上传文件依赖 python-multipart，requirements.txt 里要有。
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

import database
from image_parser import parse_receipt_text
from ocr_service import OcrError, OcrNotConfigured, ocr
from schemas import Expense

# 跟 README 里的 /record/* 对齐；主干那边用的是 /expenses，合并前得统一一个
ROUTE_PREFIX = os.getenv("OCR_ROUTE_PREFIX", "/record")

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "uploads"))
MAX_UPLOAD_BYTES = 3 * 1024 * 1024
ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}

# 草稿只放内存，30 分钟过期。服务一重启就没了
DRAFT_TTL_SECONDS = 30 * 60

router = APIRouter(prefix=ROUTE_PREFIX, tags=["OCR 记账"])

_drafts: dict[str, dict] = {}
_db_ready = False


def _ensure_db() -> None:
    """第一次真要写库时才建表，免得 import 就冒出一个 expense.db。"""
    global _db_ready
    if not _db_ready:
        database.init_db()
        _db_ready = True


def _cleanup_drafts() -> None:
    now = time.time()
    expired = [k for k, v in _drafts.items() if now - v["ts"] > DRAFT_TTL_SECONDS]
    for key in expired:
        _drafts.pop(key, None)


def _remember(draft: dict) -> None:
    _cleanup_drafts()
    _drafts[draft["draft_id"]] = {"payload": draft, "ts": time.time()}


def _error(status: int, message: str, detail: str = "") -> HTTPException:
    """错误只给前端 message，detail 留着排查用。"""
    body = {"message": message}
    if detail:
        body["detail"] = detail
    return HTTPException(status_code=status, detail=body)


@router.post("/ocr")
async def upload_ocr(file: UploadFile = File(...)):
    """收图，返回结构化草稿。

    返回里的 low_confidence 是拿不准的字段，前端该把对应输入框标黄让用户确认，
    改完再 POST 到 /ocr/confirm。
    """
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise _error(
            400,
            "只支持图片文件",
            f"收到 {suffix or '无扩展名'}，可用：{sorted(ALLOWED_SUFFIXES)}",
        )

    data = await file.read()
    if not data:
        raise _error(400, "文件是空的")
    if len(data) > MAX_UPLOAD_BYTES:
        raise _error(
            413,
            "图片太大",
            f"{len(data) / 1024 / 1024:.1f}MB，上限 "
            f"{MAX_UPLOAD_BYTES / 1024 / 1024:.0f}MB",
        )

    # 随机名存盘，避开同名覆盖和路径穿越
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    saved = UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"
    saved.write_bytes(data)

    try:
        ocr_result = ocr(data)
    except OcrNotConfigured as exc:
        # 没配 key 不能 500，也不能让服务起不来
        raise _error(503, "服务端还没配置 OCR 密钥，请手动填写这笔账", str(exc))
    except OcrError as exc:
        raise _error(502, "OCR 调用失败", str(exc))

    parsed = parse_receipt_text(ocr_result.text)
    payload = parsed.to_dict()
    payload["provider"] = ocr_result.provider
    payload["elapsed_ms"] = ocr_result.elapsed_ms
    payload["line_count"] = len(ocr_result.lines)
    payload["image"] = str(saved)
    _remember(payload)
    return payload


class ConfirmBody(BaseModel):
    """用户改过的字段。只传改动的那些就行，没传的沿用草稿。"""

    draft_id: str
    amount: float | None = None
    category: str | None = None
    date: str | None = None
    merchant: str | None = None
    note: str | None = None


@router.post("/ocr/confirm")
def confirm_ocr(body: ConfirmBody):
    """确认入库。"""
    item = _drafts.get(body.draft_id)
    if item is None:
        raise _error(404, "草稿不存在或已过期", "草稿只保留 30 分钟")

    draft = item["payload"].get("draft")
    if draft is None:
        raise _error(
            400,
            "这份草稿缺少必填字段，没法直接入库",
            f"缺 {item['payload'].get('missing_fields')}，请把字段补齐再提交",
        )

    data = dict(draft["data"])
    for key in ("amount", "category", "date", "merchant", "note"):
        value = getattr(body, key, None)
        if value is not None and value != "":
            data[key] = value
    data["source"] = "ocr"

    try:
        expense = Expense(**data)
    except Exception as exc:
        raise _error(422, "字段校验没通过，请检查后重试", str(exc))

    _ensure_db()
    new_id = database.create_expense(expense.model_dump())
    _drafts.pop(body.draft_id, None)
    return {"ok": True, "id": new_id, "saved": expense.model_dump()}


@router.get("/ocr/drafts/{draft_id}")
def read_draft(draft_id: str):
    """取回草稿，给前端的确认界面用。"""
    item = _drafts.get(draft_id)
    if item is None:
        raise _error(404, "草稿不存在或已过期", "草稿只保留 30 分钟")
    return item["payload"]


if __name__ == "__main__":
    # 不依赖 main.py 的自测入口
    import uvicorn
    from fastapi import FastAPI

    demo = FastAPI(title="OCR 模块自测")
    demo.include_router(router)

    print("自测服务：http://127.0.0.1:8001/docs")
    uvicorn.run(demo, host="127.0.0.1", port=8001)

"""成员3 自检，不用网络也不要 key。

    python test_member3.py
"""

from __future__ import annotations

import os
import tempfile

# ---- 必须在 import database 之前设置：DB_PATH 是模块级常量 ----
_TMP = tempfile.mkdtemp(prefix="expense_test_")
os.environ["EXPENSE_DB_PATH"] = os.path.join(_TMP, "test.db")
os.environ["UPLOAD_DIR"] = os.path.join(_TMP, "uploads")

import database  # noqa: E402
import image_parser  # noqa: E402
import ocr_service  # noqa: E402
import upload  # noqa: E402

# load_dotenv() 可能把真实 key 读进来，这里清掉，保证测试不联网
for _key in ("BAIDU_OCR_API_KEY", "BAIDU_OCR_SECRET_KEY", "ZHIPU_API_KEY", "OCR_PROVIDER"):
    os.environ.pop(_key, None)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

FAILS: list[str] = []


def check(name: str, condition: bool, extra: str = "") -> None:
    if condition:
        print(f"  PASS  {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}  {extra}")


# ================= 一、image_parser =================
print("== 1. 便利店小票：合计行优先于单价行 ==")
r = image_parser.parse_receipt_text("""老王便利店
2026-11-20 12:31:05
可乐 3.50
薯片 6.00
合计 9.50
微信支付 9.50
谢谢惠顾""")
check("成稿", r.ok, f"{r.missing_fields} {r.errors}")
if r.ok:
    d = r.data.model_dump()
    check("金额取合计 9.5 而不是 3.5", d["amount"] == 9.5, str(d["amount"]))
    check("日期 2026-11-20", d["date"] == "2026-11-20", d["date"])
    check("商户 老王便利店", d["merchant"] == "老王便利店", d["merchant"])
    check("类别判为购物", d["category"] == "购物", d["category"])
    check("source 标成 ocr", d["source"] == "ocr", d["source"])

print("== 2. 微信支付截图：负号金额 + 收款方 ==")
r = image_parser.parse_receipt_text("""微信支付
支付成功
-25.00
2026-11-20 12:31
收款方：美团外卖""")
check("成稿", r.ok, f"{r.missing_fields} {r.errors}")
if r.ok:
    d = r.data.model_dump()
    check("金额 25.0", d["amount"] == 25.0, str(d["amount"]))
    check("商户 美团外卖", d["merchant"] == "美团外卖", d["merchant"])
    check("类别判为餐饮", d["category"] == "餐饮", d["category"])

print("== 3. 单价 / 数量干扰 ==")
r = image_parser.parse_receipt_text("""沙县小吃
2026-11-18 19:02
单价 12.00
数量 2
合计 24.00""")
check("成稿", r.ok)
if r.ok:
    d = r.data.model_dump()
    check("金额 24.0 而不是单价 12", d["amount"] == 24.0, str(d["amount"]))
    check("商户名没把数字行算进去", "沙县" in d["merchant"], d["merchant"])

print("== 4. 缺金额要留空，不能瞎猜 ==")
r = image_parser.parse_receipt_text("""某超市
2026-11-20""")
check("没有成稿", not r.ok)
check("missing_fields 里有 amount", "amount" in r.missing_fields, str(r.missing_fields))

print("== 5. 缺日期 ==")
r = image_parser.parse_receipt_text("合计 35.00")
check("没有成稿", not r.ok)
check("missing_fields 里有 date", "date" in r.missing_fields, str(r.missing_fields))

print("== 6. 店名里的 7-11 不能被当成 7 月 11 日 ==")
r = image_parser.parse_receipt_text("""罗森 7-11
合计 15.00""")
check("没有误判出日期", not r.ok and "date" in r.missing_fields, str(r.missing_fields))

print("== 7. 交通类别 ==")
r = image_parser.parse_receipt_text("""滴滴出行
2026-11-19 08:12
实付 18.60""")
check("成稿", r.ok)
if r.ok:
    check("类别判为交通", r.data.category == "交通", r.data.category)
    check("金额 18.6", r.data.amount == 18.6, str(r.data.amount))

print("== 8. 类别没命中关键词时进低置信度 ==")
r = image_parser.parse_receipt_text("""张三的店
2026-11-19
合计 5.00""")
check("成稿", r.ok)
check("category 退回其他", r.data is not None and r.data.category == "其他",
      r.data.category if r.data else "")
check("category 在 low_confidence 里", "category" in r.low_confidence, str(r.low_confidence))

print("== 9. 元 / 全角数字 ==")
r = image_parser.parse_receipt_text("""食堂
2026-11-17
￥１２.５０""")
check("成稿", r.ok, f"{r.missing_fields}")
if r.ok:
    check("全角金额被转成 12.5", r.data.amount == 12.5, str(r.data.amount))
    check("类别判为餐饮", r.data.category == "餐饮", r.data.category)


# ================= 二、upload 接口 =================
app = FastAPI()
app.include_router(upload.router)
client = TestClient(app)

print("== 10. 没有 key 时返回 503，不是 500 ==")
resp = client.post(
    "/record/ocr",
    files={"file": ("receipt.png", b"\x89PNG-fake-bytes", "image/png")},
)
check("状态码 503", resp.status_code == 503, f"{resp.status_code} {resp.text[:120]}")
check("提示里让人手动填写", "手动填写" in resp.text, resp.text[:160])

print("== 11. 非图片被拒 ==")
resp = client.post(
    "/record/ocr",
    files={"file": ("note.txt", b"hello", "text/plain")},
)
check("状态码 400", resp.status_code == 400, str(resp.status_code))

print("== 12. 超大图片被拒 ==")
resp = client.post(
    "/record/ocr",
    files={"file": ("big.png", b"x" * (4 * 1024 * 1024), "image/png")},
)
check("状态码 413", resp.status_code == 413, str(resp.status_code))


class _FakeOcrResult:
    """顶掉真实 OCR，让链路测试不联网。"""

    text = "老王便利店\n2026-11-20 12:31\n合计 9.50"
    provider = "fake"
    lines = text.splitlines()
    elapsed_ms = 12
    raw: dict = {}


upload.ocr = lambda data, provider=None: _FakeOcrResult()  # type: ignore[assignment]

print("== 13. 上传成功并返回草稿 ==")
resp = client.post(
    "/record/ocr",
    files={"file": ("receipt.png", b"\x89PNG-fake-bytes", "image/png")},
)
check("状态码 200", resp.status_code == 200, f"{resp.status_code} {resp.text[:200]}")
payload = resp.json() if resp.status_code == 200 else {}
draft = payload.get("draft") or {}
check("draft 不为空", bool(draft), str(payload)[:200])
check("draft_id 有值", bool(payload.get("draft_id")))
check("draft 里有 data", "data" in draft, str(draft))
check("provider 透传", payload.get("provider") == "fake", str(payload.get("provider")))
check("原始文本一并返回", "老王便利店" in payload.get("raw_text", ""))

draft_id = payload.get("draft_id")

print("== 14. 取回草稿 ==")
resp = client.get(f"/record/ocr/drafts/{draft_id}")
check("状态码 200", resp.status_code == 200, str(resp.status_code))
check("内容一致", resp.json().get("draft_id") == draft_id)

print("== 15. 确认入库，真的写进 SQLite ==")
resp = client.post("/record/ocr/confirm", json={"draft_id": draft_id})
check("状态码 200", resp.status_code == 200, f"{resp.status_code} {resp.text[:200]}")
check("返回了数据库 id", isinstance(resp.json().get("id"), int), str(resp.json())[:160])

rows = database.list_expenses("2026-11-01", "2026-11-30")
check("数据库里有 1 条", len(rows) == 1, f"实际 {len(rows)} 条")
if rows:
    row = rows[0]
    check("金额落库 9.5", row["amount"] == 9.5, str(row["amount"]))
    check("商户落库", row["merchant"] == "老王便利店", row["merchant"])
    check("来源标记为 ocr", row["source"] == "ocr", row["source"])

print("== 16. 确认后草稿被清理 ==")
resp = client.post("/record/ocr/confirm", json={"draft_id": draft_id})
check("第二次确认返回 404", resp.status_code == 404, str(resp.status_code))

print("== 17. 用户修正字段后入库 ==")
resp = client.post(
    "/record/ocr",
    files={"file": ("receipt2.png", b"\x89PNG-fake-bytes", "image/png")},
)
draft_id2 = resp.json()["draft_id"]
# 金额被 OCR 认错了，用户改成 19.5；类别也改成交通
resp = client.post(
    "/record/ocr/confirm",
    json={"draft_id": draft_id2, "amount": 19.5, "category": "交通"},
)
check("状态码 200", resp.status_code == 200, f"{resp.status_code} {resp.text[:200]}")
saved = resp.json().get("saved", {})
check("金额以用户填的为准", saved.get("amount") == 19.5, str(saved.get("amount")))
check("类别以用户填的为准", saved.get("category") == "交通", str(saved.get("category")))

print("== 18. 非法类别被拒 ==")
resp = client.post(
    "/record/ocr",
    files={"file": ("receipt3.png", b"\x89PNG-fake-bytes", "image/png")},
)
draft_id3 = resp.json()["draft_id"]
resp = client.post(
    "/record/ocr/confirm",
    json={"draft_id": draft_id3, "category": "赌博"},
)
check("状态码 422", resp.status_code == 422, str(resp.status_code))

print("== 19. 不存在的草稿 ==")
resp = client.post("/record/ocr/confirm", json={"draft_id": "nope"})
check("状态码 404", resp.status_code == 404, str(resp.status_code))

print("== 20. 缺字段的草稿不能直接入库 ==")
upload.ocr = lambda data, provider=None: type(
    "_R", (), {"text": "某超市\n2026-11-20", "provider": "fake",
               "lines": [], "elapsed_ms": 1, "raw": {}}
)()
resp = client.post(
    "/record/ocr",
    files={"file": ("bad.png", b"\x89PNG-fake-bytes", "image/png")},
)
bad_id = resp.json()["draft_id"]
check("草稿标记为缺字段", resp.json()["missing_fields"] == ["amount"], str(resp.json()["missing_fields"]))
resp = client.post("/record/ocr/confirm", json={"draft_id": bad_id})
check("确认时返回 400", resp.status_code == 400, str(resp.status_code))

# ================= 汇总 =================
print()
if FAILS:
    print(f"有 {len(FAILS)} 项没通过：")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("全部通过")

"""把 OCR 出来的文字拆成一条账单。

规则优先就够了：小票和支付截图的版式就那么几种，没必要为此消耗大模型额度。
每个字段带一个置信度，缺失和拿不准的分开返回，前端自己决定哪些要让用户确认。

    python image_parser.py
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date

from pydantic import ValidationError

from schemas import CATEGORIES, Expense

CONF_HIGH = 0.95
CONF_MED = 0.75
CONF_LOW = 0.45

# 低于这条线就算拿不准，进 low_confidence 让前端标黄
LOW_CONF_THRESHOLD = 0.6

# 附近有这些词的行，金额最可能是这一笔的合计
TOTAL_KEYS = (
    "合计", "总计", "总价", "总额", "应付", "实付", "实收",
    "共计", "小计", "金额", "付款", "支付", "total",
)

# 有这些词的行，里面的数字基本不是本次消费金额
EXCLUDE_KEYS = (
    "单价", "数量", "原价", "优惠", "折扣", "找零", "应找",
    "余额", "卡号", "电话", "手机", "会员", "积分", "订单号", "流水号",
)

# 商户名的显式写法
MERCHANT_KEYS = ("商户", "商家", "收款方", "店铺", "店名", "收款单位", "商户名称")

CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "餐饮": (
        "餐", "饭", "食", "早餐", "午餐", "晚饭", "夜宵", "外卖", "奶茶", "咖啡",
        "火锅", "烧烤", "米线", "面馆", "快餐", "食堂", "小吃", "饮品",
        "美团", "饿了么", "肯德基", "麦当劳", "瑞幸", "星巴克", "沙县",
    ),
    "交通": (
        "公交", "地铁", "打车", "滴滴", "出租车", "高铁", "火车", "机票",
        "航班", "加油", "停车", "单车", "共享", "车费", "过路", "ETC",
    ),
    "购物": (
        "淘宝", "京东", "拼多多", "天猫", "超市", "商城", "百货", "服装",
        "服饰", "鞋", "背包", "便利店", "沃尔玛", "永辉", "罗森", "7-11",
    ),
    "娱乐": (
        "电影", "游戏", "KTV", "健身", "门票", "演出", "网吧", "桌游",
        "剧本", "景区", "影城", "密室",
    ),
    "住房": (
        "房租", "租金", "物业", "水费", "电费", "燃气", "宽带", "住宿", "酒店",
    ),
    "医疗": (
        "医院", "药店", "药房", "诊所", "挂号", "门诊", "体检", "牙科",
    ),
    "教育": (
        "书店", "教材", "学费", "网课", "课程", "培训", "文具", "图书",
    ),
}

# 全角转半角的映射，OCR 出来的数字经常是全角的
_FULLWIDTH = str.maketrans("０１２３４５６７８９．，－：／　", "0123456789.,-:/ ")

# 2026-11-20 / 2026/11/20 / 2026年11月20日 / 2026.11.20
_DATE_FULL = re.compile(r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?")
# 11-20 / 11/20 / 11月20日，缺年份
_DATE_SHORT = re.compile(r"(?<![\d.])(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*日?(?![\d])")
# 12:31 / 12:31:05
_TIME = re.compile(r"(?<!\d)\d{1,2}\s*[:：]\s*\d{2}(?:\s*[:：]\s*\d{2})?(?!\d)")
# 金额样式的数字
_NUM = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")

MAX_REASONABLE_AMOUNT = 100_000.0

# 短日期行里允许出现的标签，校验前先剥掉
_DATE_LABELS = (
    "购买时间", "交易时间", "消费时间", "支付时间", "开票日期", "日期", "时间",
)
_CJK = re.compile(r"[\u4e00-\u9fff]")


@dataclass
class ParseResult:
    """一次结构化解析的结果。"""

    draft_id: str
    data: Expense | None
    missing_fields: list[str] = field(default_factory=list)
    low_confidence: list[str] = field(default_factory=list)
    field_confidence: dict[str, float] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    raw_text: str = ""

    @property
    def ok(self) -> bool:
        return self.data is not None

    def to_dict(self) -> dict:
        """转成给前端用的字典。

        draft 的字段和 schemas.ExpenseDraft 保持一致，方便和成员2 的输出对齐；
        low_confidence 和 field_confidence 是这里额外加的，前端拿它们决定标黄哪些框。
        """
        payload: dict = {
            "draft_id": self.draft_id,
            "ok": self.ok,
            "draft": None,
            "missing_fields": self.missing_fields,
            "low_confidence": self.low_confidence,
            "field_confidence": {
                k: round(v, 2) for k, v in self.field_confidence.items()
            },
            "errors": self.errors,
            "raw_text": self.raw_text,
        }
        if self.data is not None:
            values = [v for v in self.field_confidence.values() if v > 0]
            payload["draft"] = {
                "draft_id": self.draft_id,
                "data": self.data.model_dump(),
                "confidence": round(min(values), 2) if values else 0.0,
                "missing_fields": self.missing_fields,
            }
        return payload


def _normalize(text: str) -> str:
    """全角转半角，让正则只对付一种写法。"""
    return (text or "").translate(_FULLWIDTH)


def _numbers_in(text: str) -> list[float]:
    """取出文本里所有可能是金额的数。"""
    out: list[float] = []
    for match in _NUM.finditer(text):
        token = match.group(0).replace(",", "")
        try:
            value = float(token)
        except ValueError:
            continue
        if 0 < value <= MAX_REASONABLE_AMOUNT:
            out.append(value)
    return out


def _strip_datetime(line: str) -> str:
    """剥掉行内的日期和时间，免得 2026、11、20 被当成金额。

    完整日期必须在短日期之前剥，否则 2026-11-20 会先被短日期规则咬掉一段。
    """
    line = _DATE_FULL.sub(" ", line)
    line = _TIME.sub(" ", line)
    line = _DATE_SHORT.sub(" ", line)
    return line


def _extract_amount(lines: list[str]) -> tuple[float | None, float]:
    """抽金额。

    小票上一堆数字：单价、数量、合计、找零、卡号都在里面。按「这行像不像合计行」
    打分，同分时取大的——合计一般比单项大。
    """
    best: tuple[float, float] | None = None

    for index, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue
        if any(key in line for key in EXCLUDE_KEYS):
            continue

        has_total_key = any(key in line.lower() for key in TOTAL_KEYS)
        has_currency = any(sym in line for sym in ("¥", "￥", "元"))
        cleaned = _strip_datetime(line)
        values = _numbers_in(cleaned)

        # 小票常把「合计：」和「11.50」拆成上下两行，OCR 尤其容易拆。
        # 关键词行自己没数字时，往下面几行找个孤零零的数顶上。
        if has_total_key and not values:
            for follower in lines[index + 1:index + 3]:
                if any(key in follower for key in EXCLUDE_KEYS):
                    continue
                candidates = _numbers_in(_strip_datetime(follower))
                if len(candidates) == 1:
                    values = candidates
                    break

        for value in values:
            if has_total_key:
                base = 1.0
            elif has_currency:
                base = 0.85
            elif re.search(r"\.\d{1,2}\b", cleaned):
                # 带两位小数，多半是钱，但不知道是哪一笔
                base = 0.6
            else:
                base = 0.3

            if best is None or (base, value) > best:
                best = (base, value)

    if best is None:
        return None, 0.0

    base, amount = best
    if base >= 0.95:
        conf = CONF_HIGH
    elif base >= 0.8:
        conf = 0.85
    elif base >= 0.55:
        conf = 0.7
    else:
        conf = CONF_LOW

    return round(amount, 2), conf


def _build_date(month: int, day: int, confidence: float) -> tuple[date | None, float]:
    """拼日期。缺年份时按不晚于今天推断。"""
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None, 0.0

    today = date.today()
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        return None, 0.0

    # 小票不会是未来的日期，超了就当去年
    if candidate > today:
        try:
            candidate = date(today.year - 1, month, day)
        except ValueError:
            return None, 0.0
    return candidate, confidence


def _short_date_trusted(line: str, match: re.Match) -> bool:
    """判断那个 11-20 到底是日期还是店名的一部分。

    带日/号、或者同一行还有时间的，直接信。剩下的要求剥掉日期后这行不再有汉字，
    否则「罗森 7-11」会被当成 7 月 11 日。
    """
    matched = match.group(0)
    if "日" in matched or "号" in matched:
        return True
    if _TIME.search(line):
        return True

    rest = line[:match.start()] + " " + line[match.end():]
    for label in _DATE_LABELS:
        rest = rest.replace(label, " ")
    return _CJK.search(rest) is None


def _extract_date(text: str) -> tuple[date | None, float]:
    """找日期。先找带年份的，找不到再逐行找短日期。"""
    match = _DATE_FULL.search(text)
    if match:
        year, month, day = (int(g) for g in match.groups())
        try:
            return date(year, month, day), CONF_HIGH
        except ValueError:
            pass  # 2026-13-45 这种假日期，往下走

    for line in text.splitlines():
        for match in _DATE_SHORT.finditer(line):
            if not _short_date_trusted(line, match):
                continue
            month, day = int(match.group(1)), int(match.group(2))
            built, confidence = _build_date(month, day, 0.6)
            if built is not None:
                return built, confidence

    return None, 0.0


def _extract_merchant(lines: list[str]) -> tuple[str, float]:
    """找商户名。有显式标注就信标注，没有就赌第一行。"""
    for line in lines:
        for key in MERCHANT_KEYS:
            match = re.search(key + r"\s*[:：]?\s*(.+)$", line)
            if match:
                name = match.group(1).strip()
                if 1 < len(name) <= 30:
                    return name, 0.9

    for line in lines[:3]:
        name = line.strip()
        if not (2 <= len(name) <= 30):
            continue
        if re.fullmatch(r"[\d\s:.,\-/¥￥元]+", name):
            continue
        if _DATE_FULL.search(name) or _TIME.search(name):
            continue
        if any(key in name for key in ("支付", "成功", "合计", "总计", "小票", "收据", "发票", "谢谢", "欢迎")):
            continue
        return name, 0.65

    return "", 0.0


def _guess_category(text: str) -> tuple[str, float]:
    """按关键词命中数猜类别，一个都没命中就归其他。"""
    hits: dict[str, int] = {}
    for category, keywords in CATEGORY_KEYWORDS.items():
        count = sum(1 for keyword in keywords if keyword in text)
        if count:
            hits[category] = count

    if not hits:
        return "其他", 0.0

    # 命中多的优先；平手时取 CATEGORIES 里靠前的，免得每次跑出来的类别不一样
    category = max(hits.items(), key=lambda kv: (kv[1], -CATEGORIES.index(kv[0])))[0]
    return category, (0.9 if hits[category] >= 2 else CONF_MED)


def parse_receipt_text(text: str) -> ParseResult:
    """OCR 文本 → ParseResult。"""
    raw_text = text or ""
    normalized = _normalize(raw_text)
    lines = [line.strip() for line in normalized.splitlines() if line.strip()]

    draft_id = uuid.uuid4().hex[:12]

    amount, amount_conf = _extract_amount(lines)
    day, date_conf = _extract_date(normalized)
    merchant, merchant_conf = _extract_merchant(lines)
    category, category_conf = _guess_category(normalized)

    missing: list[str] = []
    if amount is None:
        missing.append("amount")
    if day is None:
        missing.append("date")

    field_confidence = {
        "amount": amount_conf,
        "date": date_conf,
        "merchant": merchant_conf,
        "category": category_conf,
    }
    low_confidence = [
        name for name, score in field_confidence.items() if score < LOW_CONF_THRESHOLD
    ]

    if missing:
        return ParseResult(
            draft_id=draft_id,
            data=None,
            missing_fields=missing,
            low_confidence=low_confidence,
            field_confidence=field_confidence,
            raw_text=raw_text,
        )

    payload = {
        "amount": amount,
        "category": category,
        "date": day.isoformat(),
        "merchant": merchant,
        "note": "",
        "source": "ocr",
    }

    try:
        expense = Expense(**payload)
    except ValidationError as exc:
        # schema 没过校验就把原因带回去，别让接口 500
        return ParseResult(
            draft_id=draft_id,
            data=None,
            missing_fields=["category"],
            low_confidence=low_confidence,
            field_confidence=field_confidence,
            errors=[str(exc)],
            raw_text=raw_text,
        )

    return ParseResult(
        draft_id=draft_id,
        data=expense,
        missing_fields=[],
        low_confidence=low_confidence,
        field_confidence=field_confidence,
        raw_text=raw_text,
    )


def parse_image(image, provider: str | None = None) -> ParseResult:
    """图片 → ParseResult，ocr 加 parse 的快捷方式。"""
    from ocr_service import ocr

    result = ocr(image, provider=provider)
    return parse_receipt_text(result.text)


SAMPLES = [
    (
        "便利店小票",
        """老王便利店
2026-11-20 12:31:05
可乐 3.50
薯片 6.00
合计 9.50
微信支付 9.50
谢谢惠顾""",
    ),
    (
        "微信支付截图",
        """微信支付
支付成功
-25.00
2026-11-20 12:31
收款方：美团外卖""",
    ),
    (
        "带单价干扰的小吃票",
        """沙县小吃
2026-11-18 19:02
单价 12.00
数量 2
合计 24.00""",
    ),
    (
        "缺金额",
        """某超市
2026-11-20""",
    ),
    (
        "缺日期",
        """合计 35.00""",
    ),
]


if __name__ == "__main__":
    for name, sample in SAMPLES:
        parsed = parse_receipt_text(sample)
        print(f"=== {name} ===")
        if parsed.ok:
            data = parsed.data.model_dump()
            print(f"  金额={data['amount']}  类别={data['category']}  "
                  f"日期={data['date']}  商户={data['merchant'] or '(空)'}")
        else:
            print(f"  未成稿  缺字段={parsed.missing_fields}  错误={parsed.errors}")
        print(f"  低置信度={parsed.low_confidence or '无'}")
        print()

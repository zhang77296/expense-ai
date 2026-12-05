"""Resolve model-generated query parameters against the project's statistics."""

import json
import logging
import os
from datetime import date, timedelta
from pathlib import Path

from query_parser import answer_question
from stats_service import category_summary, daily_total, monthly_total

try:
    from openai import OpenAI, OpenAIError
except ImportError:
    OpenAI = None

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "query_parse.txt"
PERIODS = ("今天", "昨天", "这个月", "上个月")
CATEGORIES = ("餐饮", "交通", "购物", "娱乐", "住房", "医疗", "教育", "其他")
METRICS = ("支出合计", "分类占比", "最高消费类别")
LOGGER = logging.getLogger(__name__)


def _parse_with_model(question, api_key):
    options = {"api_key": api_key, "timeout": 8.0, "max_retries": 0}
    if base_url := os.getenv("LLM_BASE_URL"):
        options["base_url"] = base_url

    prompt = PROMPT_PATH.read_text(encoding="utf-8-sig")
    with OpenAI(**options) as client:
        response = client.chat.completions.create(
            model=os.getenv("LLM_MODEL") or "gpt-4o-mini",
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": question},
            ],
        )
    if not response.choices or not response.choices[0].message.content:
        raise ValueError("模型未返回查询参数")
    params = json.loads(response.choices[0].message.content)
    if not isinstance(params, dict) or params.keys() != {"period", "category", "metric"}:
        raise ValueError("模型输出的查询字段不正确")
    if (
        params["period"] not in (*PERIODS, None)
        or params["category"] not in (*CATEGORIES, None)
        or params["metric"] not in (*METRICS, None)
    ):
        raise ValueError("模型输出的查询参数超出范围")
    return params


def _answer_from_params(params, today):
    period = params["period"]
    category = params["category"]
    metric = params["metric"]

    if period is None:
        return "请补充要查询的时间，例如这个月。"
    if metric is None:
        return "请说明要查支出金额、分类占比，还是最高消费类别。"

    if metric == "支出合计":
        if category is None:
            return "请指定要查询的类别，例如餐饮或交通。"
        if period in ("今天", "昨天"):
            day = today - timedelta(days=1) if period == "昨天" else today
            total = daily_total(day.isoformat(), category)
            return f"{day.isoformat()} 的{category}支出合计是 {total:.2f} 元。"

        month = today.replace(day=1)
        if period == "上个月":
            month -= timedelta(days=1)
        total = monthly_total(month.year, month.month, category)
        return f"{month.year}年{month.month}月的{category}支出合计是 {total:.2f} 元。"

    if period != "这个月" or category is not None:
        return "目前支持查询本月所有类别的占比和最高消费类别。"

    start = today.replace(day=1)
    end = (start + timedelta(days=31)).replace(day=1)
    summary = category_summary(start.isoformat(), end.isoformat())
    if not summary:
        return "这个月还没有支出记录。"

    if metric == "最高消费类别":
        category, amount, percent = summary[0]
        return f"这个月花得最多的是{category}，共 {amount:.2f} 元，占总支出的 {percent:.2f}%。"

    parts = [
        f"{category} {amount:.2f} 元，占 {percent:.2f}%"
        for category, amount, percent in summary
    ]
    return "这个月的分类支出为：" + "；".join(parts) + "。"


def answer_with_ai(question):
    """Use AI query parsing when configured and fall back to the existing parser."""
    question = question.strip()
    if not question:
        return "请输入要查询的问题。"

    if question.rstrip("？?。") in (
        "我这个月总共花了多少钱",
        "这个月总共花了多少钱",
        "本月总共花了多少钱",
    ):
        month = date.today()
        total = monthly_total(month.year, month.month, None)
        return f"{month.year}年{month.month}月的总支出是 {total:.2f} 元。"

    api_key = os.getenv("LLM_API_KEY", "").strip()
    if api_key and OpenAI is not None:
        try:
            params = _parse_with_model(question, api_key)
        except (OpenAIError, OSError, ValueError) as error:
            LOGGER.warning("AI 查账解析失败，使用规则查账 (%s)", type(error).__name__)
        else:
            return _answer_from_params(params, date.today())

    return answer_question(question.replace("本月", "这个月").replace("上月", "上个月"))

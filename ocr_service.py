"""小票 / 支付截图转文字。

默认走百度 OCR；配了 ZHIPU_API_KEY 也能换智谱的视觉模型。
密钥从环境变量读，一个都没配就抛 OcrNotConfigured，让调用方自己决定怎么降级。

命令行试一下：
    python ocr_service.py 小票.jpg
"""

from __future__ import annotations

import base64
import os
import threading
import time
from dataclasses import dataclass, field

import requests
from dotenv import load_dotenv

# 先读 .env，不然后面 getenv 全是空
load_dotenv()

BAIDU_TOKEN_URL = "https://aip.baidubce.com/oauth/2.0/token"
# 高精度版；想省额度可以换成 general_basic
BAIDU_OCR_URL = "https://aip.baidubce.com/rest/2.0/ocr/v1/accurate_basic"

ZHIPU_CHAT_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
ZHIPU_VISION_MODEL = os.getenv("ZHIPU_VISION_MODEL", "glm-4v-flash")

# 百度要求 base64 后不超过 4MB，原图留点余量
MAX_IMAGE_BYTES = 3 * 1024 * 1024
# access_token 30 天有效，提前一天换，避开边界
TOKEN_TTL_SECONDS = 29 * 24 * 3600

# 只要原文。模型一旦开始「理解」，金额就会变成它以为的数字
ZHIPU_PROMPT = (
    "把图片里的文字逐行抄下来，不要翻译、不要总结、不要补全看不清的字。"
    "只输出文字本身，保留原来的换行。"
)


class OcrError(Exception):
    """OCR 调用失败：网络、接口报错、图片不合规。"""


class OcrNotConfigured(OcrError):
    """一个 provider 的密钥都没配。

    上传接口收到它应该返回 503 并提示用户手动填，这样没 key 的机器也能把应用跑起来。
    """


@dataclass
class OcrResult:
    """一次识别结果。raw 留着原始响应，出问题好查。"""

    text: str
    provider: str
    lines: list[str] = field(default_factory=list)
    elapsed_ms: int = 0
    raw: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.text.strip())


def _read_image(image) -> bytes:
    """bytes 或者文件路径都收，统一返回 bytes。"""
    if isinstance(image, (bytes, bytearray)):
        data = bytes(image)
    else:
        path = str(image)
        if not os.path.isfile(path):
            raise OcrError(f"图片不存在：{path}")
        with open(path, "rb") as f:
            data = f.read()

    if not data:
        raise OcrError("图片是空的")

    limit_mb = MAX_IMAGE_BYTES / 1024 / 1024
    if len(data) > MAX_IMAGE_BYTES:
        raise OcrError(
            f"图片太大（{len(data) / 1024 / 1024:.1f}MB），请压到 {limit_mb:.0f}MB 以内"
        )
    return data


class _BaiduToken:
    """access_token 缓存。30 天才过期，别每次调用都重新换一遍。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0

    def get(self, api_key: str, secret_key: str) -> str:
        with self._lock:
            if self._token and time.time() < self._expires_at:
                return self._token

            try:
                resp = requests.post(
                    BAIDU_TOKEN_URL,
                    params={
                        "grant_type": "client_credentials",
                        "client_id": api_key,
                        "client_secret": secret_key,
                    },
                    timeout=10,
                )
                resp.raise_for_status()
                payload = resp.json()
            except requests.RequestException as exc:
                raise OcrError(f"取百度 access_token 失败：{exc}") from exc
            except ValueError as exc:
                raise OcrError("百度 token 接口返回的不是 JSON") from exc

            # 鉴权失败时 HTTP 也是 200，只能看响应体
            if "access_token" not in payload:
                detail = (
                    payload.get("error_description")
                    or payload.get("error")
                    or payload
                )
                raise OcrError(f"百度鉴权失败，检查 API Key / Secret Key：{detail}")

            self._token = payload["access_token"]
            self._expires_at = time.time() + TOKEN_TTL_SECONDS
            return self._token

    def reset(self) -> None:
        with self._lock:
            self._token = None
            self._expires_at = 0.0


_baidu_token = _BaiduToken()


def _ocr_baidu(data: bytes) -> OcrResult:
    api_key = os.getenv("BAIDU_OCR_API_KEY", "").strip()
    secret_key = os.getenv("BAIDU_OCR_SECRET_KEY", "").strip()
    if not api_key or not secret_key:
        raise OcrNotConfigured("未配置 BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY")

    started = time.perf_counter()
    token = _baidu_token.get(api_key, secret_key)

    try:
        resp = requests.post(
            BAIDU_OCR_URL,
            params={"access_token": token},
            data={"image": base64.b64encode(data).decode("ascii")},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=20,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.RequestException as exc:
        raise OcrError(f"调用百度 OCR 失败：{exc}") from exc
    except ValueError as exc:
        raise OcrError("百度 OCR 返回的不是 JSON") from exc

    # 110/111 是 token 过期或无效，清掉缓存，下次调用会重新换
    if payload.get("error_code") in (110, 111):
        _baidu_token.reset()
        raise OcrError("百度 access_token 已失效，已清除缓存，请再试一次")

    if payload.get("error_code"):
        raise OcrError(
            f"百度 OCR 报错 {payload['error_code']}：{payload.get('error_msg', '')}"
        )

    lines = [
        str(item.get("words", "")).strip()
        for item in payload.get("words_result", [])
    ]
    lines = [line for line in lines if line]

    return OcrResult(
        text="\n".join(lines),
        provider="baidu",
        lines=lines,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        raw=payload,
    )


def _ocr_zhipu(data: bytes) -> OcrResult:
    api_key = os.getenv("ZHIPU_API_KEY", "").strip()
    if not api_key:
        raise OcrNotConfigured("未配置 ZHIPU_API_KEY")

    started = time.perf_counter()
    body = {
        "model": ZHIPU_VISION_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        # 智谱收裸 base64；报格式错就改成 data:image/jpeg;base64,...
                        "image_url": {
                            "url": base64.b64encode(data).decode("ascii")
                        },
                    },
                    {"type": "text", "text": ZHIPU_PROMPT},
                ],
            }
        ],
        "temperature": 0.01,
    }

    try:
        resp = requests.post(
            ZHIPU_CHAT_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=60,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.RequestException as exc:
        raise OcrError(f"调用智谱视觉模型失败：{exc}") from exc
    except ValueError as exc:
        raise OcrError("智谱接口返回的不是 JSON") from exc

    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise OcrError(f"智谱返回结构异常：{payload}") from exc

    # 有时候 content 是分段列表
    if isinstance(content, list):
        content = "".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        )

    lines = [line.strip() for line in str(content).splitlines() if line.strip()]

    return OcrResult(
        text="\n".join(lines),
        provider="zhipu",
        lines=lines,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        raw=payload,
    )


_PROVIDERS = {
    "baidu": ("BAIDU_OCR_API_KEY", "BAIDU_OCR_SECRET_KEY"),
    "zhipu": ("ZHIPU_API_KEY",),
}


def available_provider() -> str | None:
    """当前环境里能用的 provider，一个都没配返回 None。

    优先级：OCR_PROVIDER > baidu > zhipu。
    """
    explicit = os.getenv("OCR_PROVIDER", "").strip().lower()
    if explicit in _PROVIDERS:
        envs = [name for name in _PROVIDERS[explicit] if name]
        return explicit if all(os.getenv(e, "").strip() for e in envs) else None

    for name, envs in _PROVIDERS.items():
        if all(os.getenv(e, "").strip() for e in envs if e):
            return name
    return None


def ocr(image, provider: str | None = None) -> OcrResult:
    """图片 → 文本。image 可以是 bytes，也可以是文件路径。"""
    chosen = (
        (provider or os.getenv("OCR_PROVIDER", "")).strip().lower()
        or available_provider()
    )
    if not chosen:
        raise OcrNotConfigured(
            "没有可用的 OCR provider。请在 .env 里配置 "
            "BAIDU_OCR_API_KEY / BAIDU_OCR_SECRET_KEY，或配置 ZHIPU_API_KEY"
        )
    if chosen not in _PROVIDERS:
        raise OcrError(f"不认识的 provider：{chosen}，可选 {list(_PROVIDERS)}")

    data = _read_image(image)
    return {"baidu": _ocr_baidu, "zhipu": _ocr_zhipu}[chosen](data)


def ocr_file(path: str, provider: str | None = None) -> OcrResult:
    """按文件路径识别。"""
    return ocr(path, provider=provider)


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("用法：python ocr_service.py <图片路径> [baidu|zhipu]")
        print(f"当前可用 provider：{available_provider() or '无（请检查 .env）'}")
        raise SystemExit(1)

    img_path = sys.argv[1]
    want = sys.argv[2] if len(sys.argv) > 2 else None

    try:
        result = ocr_file(img_path, provider=want)
    except OcrNotConfigured as exc:
        print(f"[未配置] {exc}")
        raise SystemExit(2)
    except OcrError as exc:
        print(f"[失败] {exc}")
        raise SystemExit(3)

    print(
        f"provider={result.provider}  "
        f"耗时={result.elapsed_ms}ms  "
        f"行数={len(result.lines)}"
    )
    print("-" * 50)
    print(result.text or "（没识别出文字，换张清晰点的图试试）")

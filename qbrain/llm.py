"""可插拔的大模型叙事层（OpenAI 兼容接口）。

环境变量：
  LLM_BASE_URL  例如 https://api.deepseek.com/v1 或 https://api.openai.com/v1（任何 OpenAI 兼容网关）
  LLM_API_KEY   密钥
  LLM_MODEL     模型名，例如 deepseek-chat / gpt-4o-mini / @cf/meta/llama-3.1-8b-instruct
三项都配置才会调用；否则自动退回规则模板，不影响主流程。
"""
from __future__ import annotations

import json
import os

import requests


def llm_configured() -> bool:
    return bool(os.getenv("LLM_BASE_URL", "").strip() and os.getenv("LLM_API_KEY", "").strip()
                and os.getenv("LLM_MODEL", "").strip())


def _endpoint(base: str) -> str:
    base = base.strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def chat(messages: list[dict], timeout: int = 90, temperature: float = 0.3) -> tuple[str | None, str]:
    """调用 OpenAI 兼容的 /chat/completions，返回 (文本, 说明)。失败返回 (None, 错误信息)。"""
    if not llm_configured():
        return None, "LLM 未配置（缺 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL）"
    base, key, model = os.getenv("LLM_BASE_URL"), os.getenv("LLM_API_KEY"), os.getenv("LLM_MODEL")
    try:
        r = requests.post(_endpoint(base),
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                          json={"model": model, "messages": messages, "temperature": temperature, "stream": False},
                          timeout=timeout)
        if r.status_code != 200:
            return None, f"HTTP {r.status_code}: {r.text[:200]}"
        data = r.json()
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        text = text.strip()
        return (text, f"llm:{model}") if text else (None, "返回内容为空")
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def build_report_prompt(ctx_brief: dict) -> list[dict]:
    """根据当日精简数据构造中文日报点评的 prompt。"""
    payload = json.dumps(ctx_brief, ensure_ascii=False, default=str)
    system = ("你是一名严谨的量化研究员，负责写每日研究简报。要求：只用给定的数据，不得编造数字；"
              "中文输出，300~450 字，分点：①市场概况（黄金/加密货币）②因子表现（IC/多空）"
              "③策略与今日信号 ④风险与局限提醒。最后附一句“仅供研究，不构成投资建议”。不要用夸张语气。")
    user = "以下是今日量化系统的运行结果（JSON）：\n" + payload
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
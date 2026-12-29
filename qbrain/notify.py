"""可选的推送通道：Telegram / 飞书机器人 webhook（配置环境变量即可，不配则跳过）。"""
from __future__ import annotations

import os

import requests


def push_summary(text: str) -> list[str]:
    sent: list[str] = []
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        try:
            r = requests.post(f"https://api.telegram.org/bot{tg_token}/sendMessage",
                              json={"chat_id": tg_chat, "text": text[:4000], "disable_web_page_preview": True}, timeout=20)
            if r.ok:
                sent.append("telegram")
            else:
                print(f"[notify] telegram 返回 {r.status_code}: {r.text[:120]}")
        except Exception as exc:  # noqa: BLE001
            print(f"[notify] telegram 失败: {exc!r}")
    feishu = os.getenv("FEISHU_WEBHOOK", "").strip()
    if feishu:
        try:
            r = requests.post(feishu, json={"msg_type": "text", "content": {"text": text[:4000]}}, timeout=20)
            if r.ok:
                sent.append("feishu")
            else:
                print(f"[notify] feishu 返回 {r.status_code}: {r.text[:120]}")
        except Exception as exc:  # noqa: BLE001
            print(f"[notify] feishu 失败: {exc!r}")
    return sent
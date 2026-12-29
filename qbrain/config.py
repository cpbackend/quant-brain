"""全局配置：默认值 -> config.json（可选）-> 环境变量覆盖。"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
REPORT_DIR = ROOT / "reports"
DAILY_REPORT_DIR = REPORT_DIR / "daily"
ASSET_DIR = DAILY_REPORT_DIR / "assets"
MEMORY_DIR = ROOT / "memory"
DB_PATH = MEMORY_DIR / "quant_brain.sqlite"

# 加密货币截面（USDT 现货，按流动性挑选的主流币；不含稳定币、杠杆代币）
DEFAULT_CRYPTO_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT",
    "ADAUSDT", "AVAXUSDT", "LINKUSDT", "LTCUSDT", "DOTUSDT", "TRXUSDT",
]

DEFAULTS: dict = {
    "crypto_symbols": DEFAULT_CRYPTO_SYMBOLS,
    "crypto_daily_start": "2019-01-01",
    "crypto_4h_start": "2024-01-01",
    "funding_start": "2022-01-01",
    # 黄金：Yahoo 的 COMEX 黄金期货 GC=F（现货 XAU/USD 的公开代理）；PAXG/USDT 作为现货黄金兜底
    "gold_symbol": "GC=F",
    "gold_spot_proxy_symbol": "PAXGUSDT",
    "fee_bps": 10,          # 单边手续费（基点），币安现货默认 0.1%
    "n_long": 3,            # 轮动策略持仓币数
    "n_groups": 5,          # 分层回测组数
    "cache_ttl_hours": 6,   # 缓存有效期（小时）
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    cfg_file = ROOT / "config.json"
    if cfg_file.exists():
        try:
            user_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(user_cfg, dict):
                cfg.update({k: v for k, v in user_cfg.items() if not k.startswith("_")})
        except Exception as exc:  # 配置写错时不阻塞主流程
            print(f"[config] config.json 解析失败，使用默认配置: {exc}")
    # 环境变量覆盖（便于 GitHub Actions / 本地临时调整）
    if os.getenv("QB_CRYPTO_SYMBOLS"):
        cfg["crypto_symbols"] = [s.strip().upper() for s in os.getenv("QB_CRYPTO_SYMBOLS").split(",") if s.strip()]
    for key, env in (("fee_bps", "QB_FEE_BPS"), ("n_long", "QB_N_LONG"), ("cache_ttl_hours", "QB_CACHE_TTL_HOURS")):
        if os.getenv(env):
            try:
                cfg[key] = type(DEFAULTS[key])(os.getenv(env))
            except ValueError:
                pass
    return cfg


def ensure_dirs() -> None:
    for d in (DATA_DIR, CACHE_DIR, REPORT_DIR, DAILY_REPORT_DIR, ASSET_DIR, MEMORY_DIR):
        d.mkdir(parents=True, exist_ok=True)
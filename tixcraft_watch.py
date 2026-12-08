"""TixCraft 票區監控：兩個票區任一個不再是 Sold out 就發 Telegram。

用法：
  python tixcraft_watch.py                 # 抓線上頁面，有票才通知
  python tixcraft_watch.py --html FILE     # 用本機存下來的 HTML 測試（不上網）
  python tixcraft_watch.py --dry-run       # 不發 Telegram，只印訊息、不寫狀態

環境變數：TELEGRAM_TOKEN、TELEGRAM_CHAT_ID、HEADLESS（預設 0 = 有頭瀏覽器）
結束碼：0 正常、2 抓取失敗或頁面結構不符（不會通知）
"""
import argparse
import json
import logging
import os
import sys

import requests
from bs4 import BeautifulSoup

URL = "https://tixcraft.com/ticket/area/27_megaport/24352"
GROUP_IDS = ["group_47041", "group_47042"]  # 兩個票區
STATE_FILE = "tixcraft_state.json"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tixcraft")


def fetch_live() -> str | None:
    from playwright.sync_api import sync_playwright

    headless = os.environ.get("HEADLESS", "0") == "1"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            page = browser.new_page(locale="zh-TW")
            resp = page.goto(URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)  # 讓 Cloudflare 驗證跑完
            status = resp.status if resp else None
            html = page.content()
            browser.close()
    except Exception as e:  # noqa: BLE001
        log.error("抓取失敗: %s", e)
        return None
    if status and status >= 400:
        log.error("HTTP %s（可能被 Cloudflare 擋）", status)
        return None
    return html


def parse(html: str) -> dict[str, dict] | None:
    """回傳 {group_id: {"text": 文字, "sold_out": bool}}；找不到票區就回 None。"""
    soup = BeautifulSoup(html, "html.parser")
    result = {}
    for gid in GROUP_IDS:
        ul = soup.find("ul", id=gid)
        if ul is None:
            log.error("找不到 %s，頁面結構不符或被擋，視為抓取失敗", gid)
            return None
        text = ul.get_text(" ", strip=True)
        result[gid] = {"text": text, "sold_out": "sold out" in text.lower()}
    return result


def load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        log.error("缺少 TELEGRAM_TOKEN / TELEGRAM_CHAT_ID")
        return False
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": text},
        timeout=15,
    )
    return r.ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", help="使用本機 HTML 檔而不是上網抓")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.html:
        with open(args.html, "rb") as f:
            html = f.read().decode("utf-8", errors="replace")
    else:
        html = fetch_live()
    if not html:
        return 2

    groups = parse(html)
    if groups is None:
        return 2

    state = load_state()
    new_state = {}
    for gid, info in groups.items():
        available = not info["sold_out"]
        new_state[gid] = available
        log.info("%s: %s | %s", gid, "有票！" if available else "Sold out", info["text"])
        # 只在「Sold out → 有票」或第一次就有票時通知，避免每次都吵
        if available and not state.get(gid, False):
            msg = f"🎫 TixCraft 大港開唱票區有票了！({gid})\n{info['text']}\n{URL}"
            if args.dry_run:
                log.info("[dry-run] 會發送：\n%s", msg)
            elif not send_telegram(msg):
                log.error("Telegram 發送失敗，不更新此票區狀態以便下次重試")
                new_state[gid] = False

    if not args.dry_run:
        save_state(new_state)
    return 0


if __name__ == "__main__":
    sys.exit(main())

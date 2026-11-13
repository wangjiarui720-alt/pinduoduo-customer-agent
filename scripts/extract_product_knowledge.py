"""商品知识离线提取（mms 商家后台 Playwright + LLM 压缩）。

用途：店铺商品知识为空时，批量从拼多多商家后台抓「商品属性/规格与库存」，
用 LLM 压成客服知识（FAQ 结构）写入 product_knowledge。

用法：
    python -X utf8 scripts/extract_product_knowledge.py 21            # 店21，最多 20 个新商品
    python -X utf8 scripts/extract_product_knowledge.py 21 50         # 最多 50 个
    python -X utf8 scripts/extract_product_knowledge.py 21 --dry      # 只列出待处理 goods_id
    python -X utf8 scripts/extract_product_knowledge.py 21 50 --all   # 忽略已有知识，全部重抓

说明：
- 用 accounts 表的 cookies 在独立 Playwright 上下文里登录 mms（不碰应用会话，
  也不会触发平台账号风控之外的登录流程）；页面自己生成 anti-content，无需逆向。
- 详情页就绪判定：有「商品属性」或「规格与库存」区块（卖家常不填属性栏）。
- 提示词要求输出 FAQ 结构（## 分节 + 问法/答案），与
  KnowledgeService._rank_product_faq_content 的切片格式对齐。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DB_PATH = ROOT / "temp/channel_shop.db"
CHROME_CANDIDATES = (
    Path.home() / "AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe",
)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36")
LIST_URL = "https://mms.pinduoduo.com/goods/goods_list"
DETAIL_URL = "https://mms.pinduoduo.com/goods/goods_detail?goods_id={gid}"

PROMPT = """你是电商客服知识整理员。下面是一个商品的后台属性与规格库存文本，请提炼成客服知识（供回答买家"什么面料/穿多大码/什么颜色"用）。严格按照下述格式输出，每个分节内用「问法：」和「答案：」两行：

## 面料成分
问法：什么面料的；什么材质；起球吗；掉色吗
答案：<_只用文本中的事实，未标注写“页面未标注”_>

## 版型与细节
问法：版型怎么样；显瘦吗；什么领型
答案：<版型/领型/袖长/风格等，未标注写“页面未标注”>

## 尺码与库存
问法：穿多大码；有货吗；什么颜色；多少钱
答案：<颜色；尺码与斤数区间逐项列；价格；未标注写“页面未标注”>

## 货号与风格
问法：货号多少；什么风格
答案：<货号/风格，未标注写“页面未标注”>

要求：不要编造；不用语气词；不用"亲"；答案总长控制在 260 字内。

商品文本：
"""


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if candidate.exists():
            return str(candidate)
    raise SystemExit("未找到 chromium，请先运行 scripts/install_playwright.py 或调整路径")


def load_account(shop_db_id: int) -> tuple[str, str, list[dict]]:
    conn = sqlite3.connect(str(DB_PATH))
    row = conn.execute(
        "SELECT shop_id, user_id, cookies FROM accounts WHERE shop_id=?",
        (shop_db_id,)).fetchone()
    conn.close()
    if not row:
        raise SystemExit(f"accounts 表无 shop_id={shop_db_id} 的账号")
    official_id, user_id, raw = row
    cookies = json.loads(raw)
    if isinstance(cookies, dict):
        cookies = [{"name": k, "value": v} for k, v in cookies.items()]
    return official_id, user_id, cookies


def existing_goods(shop_db_id: int) -> set[int]:
    conn = sqlite3.connect(str(DB_PATH))
    rows = {r[0] for r in conn.execute(
        "SELECT goods_id FROM product_knowledge WHERE shop_id=?", (shop_db_id,))}
    conn.close()
    return rows


def slice_detail(text: str) -> str:
    """截取商品属性+规格与库存段落，控制 prompt 体量。"""
    out = []
    i = text.find("商品属性")
    if i >= 0:
        j = text.find("商品详情图", i)
        out.append(text[i:j if j > 0 else i + 2500])
    k = text.find("规格与库存")
    if k >= 0:
        out.append(text[k:k + 1800])
    return "\n".join(out) if out else text[:2500]


def llm_extract(text: str) -> str:
    from config import get_config
    from openai import OpenAI

    client = OpenAI(api_key=get_config("llm.api_key", ""),
                    base_url=get_config("llm.api_base", None), timeout=60)
    resp = client.chat.completions.create(
        model=get_config("llm.model_name", "gpt-4o"),
        messages=[{"role": "user", "content": PROMPT + text}],
        temperature=0.2,
    )
    return (resp.choices[0].message.content or "").strip()


def collect_goods_ids(page, existing: set[int], limit: int, include_existing: bool) -> list[int]:
    page.goto(LIST_URL, timeout=30000, wait_until="domcontentloaded")
    page.wait_for_timeout(6000)
    if "登录" in page.title():
        raise SystemExit("会话失效：cookies 已过期，请先在应用内重新登录该店铺")
    try:
        page.get_by_text("在售", exact=False).first.click(timeout=5000)
        page.wait_for_timeout(8000)
    except Exception as exc:  # 列表默认视图通常也是在售
        print("点击「在售」失败（继续）:", str(exc)[:60])
    gids: list[int] = []
    for match in re.finditer(r"goods[_-]?id[\"'=:\s]+(\d{10,})", page.content()):
        gid = int(match.group(1))
        if gid not in gids:
            gids.append(gid)
    if not include_existing:
        gids = [g for g in gids if g not in existing]
    return gids[:limit]


def extract_one(page, svc, shop_db_id: int, gid: int) -> dict | None:
    page.goto(DETAIL_URL.format(gid=gid), timeout=30000, wait_until="domcontentloaded")
    text = ""
    for attempt in range(3):
        page.wait_for_timeout(11000 if attempt == 0 else 8000)
        text = page.inner_text("body")
        if len(text) >= 1500 and ("商品属性" in text or "规格与库存" in text):
            break
        try:
            page.reload(timeout=30000, wait_until="domcontentloaded")
        except Exception:
            pass
    if len(text) < 1500 or ("商品属性" not in text and "规格与库存" not in text):
        print(f"  {gid} 详情未就绪(len={len(text)})，跳过")
        return None
    name_m = re.search(r"([^\n]{8,60}(?:上衣|衫|T恤|裙|裤|外套|马甲))", text)
    goods_name = name_m.group(1) if name_m else f"商品{gid}"
    knowledge = llm_extract(slice_detail(text))
    if not knowledge:
        print(f"  {gid} LLM 返回空，跳过")
        return None
    svc.add_or_update_product(shop_id=shop_db_id, goods_id=gid,
                              goods_name=goods_name, specifications=None,
                              extracted_content=knowledge)
    try:
        # OneDesk 1:1（E03 商品学习）：知识落库成功即视为已学习。
        conn = sqlite3.connect(str(DB_PATH))
        conn.execute(
            "UPDATE product_knowledge SET learn_status='learned' "
            "WHERE shop_id=? AND goods_id=?", (shop_db_id, gid))
        conn.commit()
        conn.close()
    except Exception:
        pass  # 旧库未迁移 learn_status 列时忽略，知识内容仍已保存
    print(f"  {gid} OK {goods_name[:24]} 知识{len(knowledge)}字")
    return {"goods_id": gid, "goods_name": goods_name, "knowledge_len": len(knowledge)}


def main() -> None:
    parser = argparse.ArgumentParser(description="批量提取店铺商品知识")
    parser.add_argument("shop_db_id", type=int, help="店铺内部 ID（accounts.shop_id / shops 表）")
    parser.add_argument("max_goods", type=int, nargs="?", default=20, help="本次最多处理多少商品")
    parser.add_argument("--dry", action="store_true", help="只列出待处理 goods_id")
    parser.add_argument("--all", action="store_true", help="忽略已存在的商品知识，全部重抓")
    parser.add_argument("--goods-id", type=int, default=None,
                        help="只学习指定商品（跳过商品列表扫描；对应知识库页的「学习」按钮）")
    args = parser.parse_args()

    official_id, user_id, cookies = load_account(args.shop_db_id)
    existing = existing_goods(args.shop_db_id)
    print(f"店{args.shop_db_id}(官方{official_id}) 账号{user_id} "
          f"cookies={len(cookies)} 已有商品知识={len(existing)}")

    from playwright.sync_api import sync_playwright

    chrome = find_chrome()
    profile = str(ROOT / f"runtime/_pw_kb_profile_{args.shop_db_id}")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            profile, headless=True, executable_path=chrome, user_agent=UA,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
        for cookie in cookies:
            try:
                ctx.add_cookies([{**cookie,
                                  "domain": cookie.get("domain") or ".pinduoduo.com",
                                  "path": cookie.get("path", "/")}])
            except Exception:
                pass
        page = ctx.new_page()
        if args.goods_id is not None:
            # 单商品学习模式（OneDesk 1:1「学习」按钮）：跳过列表页扫描，
            # 直接打开该商品详情页提取知识并标记已学习。
            gids = [int(args.goods_id)]
        else:
            gids = collect_goods_ids(page, existing, args.max_goods, args.all)
        print(f"待处理 goods_id: {len(gids)} -> {gids[:30]}")
        if args.dry or not gids:
            ctx.close()
            return

        from database.knowledge_service import KnowledgeService

        svc = KnowledgeService()
        done, failed = [], []
        for idx, gid in enumerate(gids, 1):
            print(f"[{idx}/{len(gids)}] {gid}")
            try:
                result = extract_one(page, svc, args.shop_db_id, gid)
                (done if result else failed).append(result or gid)
                time.sleep(1.5)
            except Exception as exc:
                failed.append(gid)
                print(f"  {gid} 失败 {type(exc).__name__}: {str(exc)[:70]}")
        ctx.close()

    print(f"\n完成: 成功 {len(done)} 失败 {len(failed)}")
    report = ROOT / "runtime" / (
        f"product_knowledge_extract_{args.shop_db_id}_"
        f"{datetime.now():%Y%m%d_%H%M%S}.json")
    report.write_text(json.dumps(
        {"shop_db_id": args.shop_db_id, "ok": done, "failed": failed},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print("报告:", report.name)


if __name__ == "__main__":
    main()

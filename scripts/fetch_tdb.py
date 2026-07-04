#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
帝国データバンク「食品主要195社」価格改定動向調査の最新レポートを見つけて、
data/data.json の月別品目数・カテゴリ別品目数を自動更新するスクリプト。

やっていること：
  1. TDBの「物価・価格」タグ一覧ページから、レポートへのリンクを探す
  2. URL のパターン（例: 20260630-neage26y07）から対象の年月を判定
  3. レポート本文から「合計◯,◯◯◯品目」のような文と、カテゴリ別の品目数を
     正規表現で抜き出す
  4. data/data.json を上書き更新する（既存の itemsByMonth など個別品目の
     手動データはそのまま残す）

注意（重要）：
  - このスクリプトは帝国データバンクのサイトの「書き方」に依存した
    簡易的な正規表現マッチングです。レポートの言い回しが変わると
    抽出に失敗することがあります。失敗した場合は何も書き換えずに
    終了するので、既存データが壊れることはありません。
  - 個別の商品名・メーカー名・値上げ率（itemsByMonth）は自動抽出の対象外です。
    ニュース記事の構造がサイトごとに異なり、安定して自動抽出するのが難しいためです。
    こちらは今後も手動で data/data.json の itemsByMonth に追記する運用を想定しています。
  - 帝国データバンクのサイトの利用規約・利用範囲を確認の上、常識的な範囲
    （高頻度アクセスをしない・出典を明記する・営利目的での再配布をしない等）
    でご利用ください。本スクリプトは月1〜2回程度の実行を想定しています。
"""

import json
import re
import sys
import time
import urllib.request
from pathlib import Path

LISTING_URL = "https://www.tdb.co.jp/report/search/?tags=%E7%89%A9%E4%BE%A1%E3%83%BB%E4%BE%A1%E6%A0%BC"
DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "data.json"
USER_AGENT = "Mozilla/5.0 (compatible; price-hikes-calendar-bot/1.0; +for personal non-commercial use)"

REPORT_URL_RE = re.compile(r"https://www\.tdb\.co\.jp/report/economic/(\d{8})-neage(\d{2})y(\d{2})/?")

CATEGORY_NAMES = ["加工食品", "調味料", "酒類・飲料", "菓子", "パン", "飲料", "酒類", "原材料"]


def fetch(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        charset = res.headers.get_content_charset() or "utf-8"
        return res.read().decode(charset, errors="ignore")


def find_report_links(listing_html: str):
    """一覧ページから帝国データバンクの値上げレポートへのリンクを抜き出す"""
    links = set()
    for m in REPORT_URL_RE.finditer(listing_html):
        links.add(m.group(0).rstrip("/") + "/")
    return sorted(links)


def parse_month_from_url(url: str):
    m = REPORT_URL_RE.search(url)
    if not m:
        return None
    yy = int(m.group(2))
    mm = int(m.group(3))
    return {"year": 2000 + yy, "month": mm}


def strip_tags(html: str) -> str:
    # script/style を除去してからタグを除去する簡易処理
    html = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    html = re.sub(r"<style[\s\S]*?</style>", " ", html, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text


def extract_total_count(text: str):
    """本文から『合計◯,◯◯◯品目』などの総品目数を抜き出す"""
    patterns = [
        r"合計\s*([0-9,]{2,7})\s*品目",
        r"計\s*([0-9,]{2,7})\s*品目(?:となった|の値上げ|が判明)",
        r"([0-9,]{2,7})\s*品目(?:の値上げが判明|が値上げ)",
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            try:
                return int(m.group(1).replace(",", ""))
            except ValueError:
                continue
    return None


def extract_categories(text: str):
    """『調味料（450品目）』のようなカテゴリ別の品目数を抜き出す"""
    results = []
    for name in CATEGORY_NAMES:
        pat = re.escape(name) + r"[（(]\s*([0-9,]{1,7})\s*品目[)）]"
        m = re.search(pat, text)
        if m:
            try:
                results.append([name, int(m.group(1).replace(",", ""))])
            except ValueError:
                pass
    return results


def load_data():
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_data(data):
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    try:
        listing_html = fetch(LISTING_URL)
    except Exception as e:
        print(f"[warn] 一覧ページの取得に失敗しました: {e}", file=sys.stderr)
        return 0  # 失敗してもエラー終了はさせない（Actionsを毎回赤くしないため）

    report_urls = find_report_links(listing_html)
    if not report_urls:
        print("[info] レポートへのリンクが見つかりませんでした。サイト構成が変わった可能性があります。")
        return 0

    data = load_data()
    data.setdefault("monthlyTotals", {})
    data.setdefault("categoryTotalsByMonth", {})
    data.setdefault("sourceLog", {})

    updated = False

    for url in report_urls:
        info = parse_month_from_url(url)
        if not info:
            continue
        month_key = str(info["month"])

        try:
            time.sleep(1)  # 連続アクセスを避ける
            page_html = fetch(url)
        except Exception as e:
            print(f"[warn] {url} の取得に失敗: {e}", file=sys.stderr)
            continue

        text = strip_tags(page_html)
        total = extract_total_count(text)
        categories = extract_categories(text)

        if total is None:
            print(f"[info] {url} から品目数を抽出できませんでした。文言が変わったかもしれません。")
            continue

        prev_total = data["monthlyTotals"].get(month_key)
        if prev_total != total:
            print(f"[update] {info['year']}年{info['month']}月: {prev_total} -> {total} 品目 ({url})")
            data["monthlyTotals"][month_key] = total
            data["sourceLog"][month_key] = url
            updated = True

        if categories:
            data["categoryTotalsByMonth"][month_key] = categories
            updated = True

    if updated:
        from datetime import date
        data["lastUpdated"] = date.today().isoformat()
        save_data(data)
        print("[done] data/data.json を更新しました。")
    else:
        print("[done] 変更はありませんでした。")

    return 0


if __name__ == "__main__":
    sys.exit(main())

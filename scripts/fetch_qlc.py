#!/usr/bin/env python3
"""
七乐彩历史数据抓取脚本
数据源：500.com kaijiang XML 接口

用法:
    python scripts/fetch_qlc.py            # 全量抓取
    python scripts/fetch_qlc.py --update   # 增量更新
"""

import argparse
import json
import os
import re
import time
from datetime import datetime

import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = "datas"
OUTPUT = "qlc_all_data.json"

# 500.com 七乐彩开奖 XML 接口
# 全量：list.xml（整包约 375KB）；增量：单期 <5位期号>.xml（约 850B，文件名为 YYNNN，存储为 YYYYNNN）
URL = "https://www.500.com/static/info/kaijiang/xml/qlc/list.xml"
SINGLE_URL = "https://www.500.com/static/info/kaijiang/xml/qlc/{issue_5}.xml"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.500.com/",
}


def data_path(filename: str) -> str:
    return os.path.join(REPO_ROOT, DATA_DIR, filename)


def load_existing(path: str) -> list:
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def save_data(path: str, data: list):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def fetch_xml(retries: int = 3) -> str:
    """抓取 500.com 七乐彩 XML 数据"""
    for attempt in range(retries):
        try:
            resp = requests.get(URL, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            resp.encoding = "utf-8"
            return resp.text
        except Exception as e:
            print(f"  抓取失败: {e}，重试 {attempt + 1}/{retries}")
            time.sleep(2 * attempt)
    raise RuntimeError("failed to fetch qlc xml")


def fetch_single(issue_5: str, retries: int = 3) -> str | None:
    """抓取单期 XML。HTTP 404 视为该期尚未开奖，返回 None；
    其他请求失败重试后抛 RuntimeError（区别于「未开奖」）。"""
    url = SINGLE_URL.format(issue_5=issue_5)
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                print(f"  单期 {issue_5} 404（尚未开奖）")
                return None
            resp.raise_for_status()
            resp.encoding = "utf-8"
            return resp.text
        except Exception as e:
            print(f"  单期 {issue_5} 抓取失败: {e}，重试 {attempt + 1}/{retries}")
            time.sleep(1 + attempt)
    raise RuntimeError(f"failed to fetch qlc {issue_5}")


def parse_single(xml_text: str):
    """解析单期 XML，未开奖（Result 为空）返回 None"""
    result = re.search(r'<Result>([^<]*)</Result>', xml_text)
    special = re.search(r'<ResultSpecial>([^<]*)</ResultSpecial>', xml_text)
    time_m = re.search(r'<ResultTime>([^<]*)</ResultTime>', xml_text)
    pno = re.search(r'<PeriodicalNO>([^<]*)</PeriodicalNO>', xml_text)
    if not result or not result.group(1).strip():
        return None
    if not time_m or not pno or not special:
        return None
    front = [n.strip().zfill(2) for n in result.group(1).split(",")]
    back = [special.group(1).strip().zfill(2)]
    expect = pno.group(1).strip()
    issue = f"20{expect}" if len(expect) == 5 else expect
    return {
        "date": time_m.group(1).split(" ")[0],
        "issue_no": issue,
        "front": front,
        "back": back,
    }


def next_issue_5(issue_7: str) -> str:
    """下一个期号的 5 位形式（YYNNN）：YYYY + 3 位流水，跨年重置为 YY001"""
    year, seq = int(issue_7[:4]), int(issue_7[4:])
    if seq >= 999:
        return f"{(year + 1) % 100:02d}001"
    return f"{year % 100:02d}{seq + 1:03d}"


def fetch_incremental_single(last_issue_7: str, max_steps: int = 30) -> list:
    """
    增量抓取：从 last_issue 的下一个期号起逐期请求单期 XML，
    直到遇到未开奖的空骨架或达到 max_steps 上限。
    """
    collected = []
    issue_5 = next_issue_5(last_issue_7)
    for _ in range(max_steps):
        xml_text = fetch_single(issue_5)
        if xml_text is None:
            print(f"  单期 {issue_5} 未开奖，停止（新增 {len(collected)} 期）")
            break
        record = parse_single(xml_text)
        if record is None:
            print(f"  单期 {issue_5} 未开奖，停止（新增 {len(collected)} 期）")
            break
        collected.append(record)
        print(f"  单期 {record['issue_no']} 已开奖")
        issue_5 = next_issue_5(record["issue_no"])
    else:
        print(f"  警告: 达到单次增量上限 {max_steps} 期，剩余请再次运行或全量抓取")
    return collected


def parse_xml(xml_text: str) -> list:
    """解析 XML，返回项目格式数据"""
    rows = re.findall(
        r'<row\s+expect="(\d+)"\s+opencode="([^"]*)"\s+opentime="([^"]*)"', xml_text
    )

    records = []
    for expect, opencode, opentime in rows:
        # opencode 格式: "06,08,14,17,19,23,26|28" （7正选|1特选）
        if "|" not in opencode:
            continue
        front_str, back_str = opencode.split("|", 1)
        front = [n.strip().zfill(2) for n in front_str.split(",")]
        back = [back_str.strip().zfill(2)]

        # 验证
        if len(front) != 7:
            continue
        front_nums = [int(n) for n in front]
        if len(set(front_nums)) != 7 or not all(1 <= n <= 30 for n in front_nums):
            continue
        if not (1 <= int(back[0]) <= 30):
            continue

        # 期号 5位 YYNNN -> 7位 YYYYNNN
        issue = f"20{expect}" if len(expect) == 5 else expect
        date = opentime.split(" ")[0] if " " in opentime else opentime

        records.append({
            "date": date,
            "issue_no": issue,
            "front": front,
            "back": back,
        })

    return records


def merge_data(existing: list, new_items: list) -> tuple:
    """按 issue_no 合并去重（新覆盖旧），按期号升序"""
    merged = {}
    for item in list(existing) + list(new_items):
        merged[item["issue_no"]] = item
    result = sorted(merged.values(), key=lambda x: int(x["issue_no"]))
    added = len(result) - len({item["issue_no"] for item in existing})
    return result, added


def print_summary(data: list):
    print(f"\n完成! 共 {len(data)} 条")
    if data:
        print(f"期号范围: {data[0]['issue_no']} - {data[-1]['issue_no']}")
        print(f"日期范围: {data[0]['date']} - {data[-1]['date']}")


def main():
    parser = argparse.ArgumentParser(description="七乐彩历史数据抓取")
    parser.add_argument("--update", action="store_true", help="增量更新模式")
    args = parser.parse_args()

    output_file = data_path(OUTPUT)
    print("=== 七乐彩 数据抓取 ===")
    print(f"数据源: {URL}")
    print(f"输出: {output_file}")

    existing_data = load_existing(output_file)
    if existing_data:
        print(f"已有数据: {len(existing_data)} 条")

    if args.update and existing_data:
        fresh = fetch_incremental_single(existing_data[-1]["issue_no"])
    else:
        xml_text = fetch_xml()
        fresh = parse_xml(xml_text)
        print(f"  解析到 {len(fresh)} 条")

    all_data, added = merge_data(existing_data, fresh)
    if existing_data:
        print(f"  新增 {added} 条")

    save_data(output_file, all_data)
    print_summary(all_data)


if __name__ == "__main__":
    main()

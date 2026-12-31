#!/usr/bin/env python3
"""
快乐8历史数据抓取脚本
数据源：500.com kaijiang XML 接口

快乐8：每期从 01-80 中摇出 20 个号码

用法:
    python scripts/fetch_kl8.py            # 全量抓取
    python scripts/fetch_kl8.py --update   # 增量更新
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
OUTPUT = "kl8_all_data.json"

# 500.com 快乐8开奖 XML 接口
# 全量：list.xml（整包约 288KB）；增量：单期 <7位期号>.xml（已开奖约 2.7KB，未开奖为空骨架）
URL = "https://www.500.com/static/info/kaijiang/xml/kl8/list.xml"
SINGLE_URL = "https://www.500.com/static/info/kaijiang/xml/kl8/{issue}.xml"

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
    """抓取 500.com 快乐8 XML 数据"""
    for attempt in range(retries):
        try:
            resp = requests.get(URL, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            resp.encoding = "utf-8"
            return resp.text
        except Exception as e:
            print(f"  抓取失败: {e}，重试 {attempt + 1}/{retries}")
            time.sleep(2 * attempt)
    raise RuntimeError("failed to fetch kl8 xml")


def fetch_single(issue: str, retries: int = 3) -> str | None:
    """抓取单期 XML。HTTP 404 视为该期尚未开奖，返回 None；
    其他请求失败重试后抛 RuntimeError（区别于「未开奖」）。"""
    url = SINGLE_URL.format(issue=issue)
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            if resp.status_code == 404:
                print(f"  单期 {issue} 404（尚未开奖）")
                return None
            resp.raise_for_status()
            resp.encoding = "utf-8"
            return resp.text
        except Exception as e:
            print(f"  单期 {issue} 抓取失败: {e}，重试 {attempt + 1}/{retries}")
            time.sleep(1 + attempt)
    raise RuntimeError(f"failed to fetch kl8 {issue}")


def parse_single(xml_text: str):
    """解析单期 XML，未开奖（Result 为空）返回 None"""
    result = re.search(r'<Result>([^<]*)</Result>', xml_text)
    time_m = re.search(r'<ResultTime>([^<]*)</ResultTime>', xml_text)
    pno = re.search(r'<PeriodicalNum>([^<]*)</PeriodicalNum>', xml_text)
    if not result or not result.group(1).strip():
        return None
    if not time_m or not pno:
        return None
    numbers = [n.strip().zfill(2) for n in result.group(1).split(",")]
    return {
        "date": time_m.group(1).split(" ")[0],
        "issue_no": pno.group(1).strip(),
        "numbers": numbers,
    }


def next_issue(issue: str) -> str:
    """下一个期号：YYYY + 3 位流水，跨年重置为 YYYY001"""
    year, seq = int(issue[:4]), int(issue[4:])
    if seq >= 999:
        return f"{year + 1}001"
    return f"{year}{seq + 1:03d}"


def fetch_incremental_single(last_issue: str, max_steps: int = 30) -> list:
    """
    增量抓取：从 last_issue 的下一个期号起逐期请求单期 XML，
    直到遇到未开奖的空骨架或达到 max_steps 上限。
    """
    collected = []
    issue = next_issue(last_issue)
    for _ in range(max_steps):
        xml_text = fetch_single(issue)
        if xml_text is None:
            print(f"  单期 {issue} 未开奖，停止（新增 {len(collected)} 期）")
            break
        record = parse_single(xml_text)
        if record is None:
            print(f"  单期 {issue} 未开奖，停止（新增 {len(collected)} 期）")
            break
        collected.append(record)
        print(f"  单期 {record['issue_no']} 已开奖")
        issue = next_issue(issue)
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
        numbers = [n.strip().zfill(2) for n in opencode.split(",")]

        # 验证：20个号码、01-80、不重复
        if len(numbers) != 20:
            continue
        nums = [int(n) for n in numbers]
        if len(set(nums)) != 20:
            continue
        if not all(1 <= n <= 80 for n in nums):
            continue

        # 期号：7位 YYYYNNN（快乐8 2021年上市，期号即 YYYYNNN）
        issue = expect if len(expect) == 7 else f"20{expect}"
        date = opentime.split(" ")[0] if " " in opentime else opentime

        records.append({
            "date": date,
            "issue_no": issue,
            "numbers": numbers,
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
    parser = argparse.ArgumentParser(description="快乐8历史数据抓取")
    parser.add_argument("--update", action="store_true", help="增量更新模式")
    args = parser.parse_args()

    output_file = data_path(OUTPUT)
    print("=== 快乐8 数据抓取 ===")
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

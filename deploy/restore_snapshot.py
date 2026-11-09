import argparse
import gzip
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def restore(snapshot, destination, expected_hash=None):
    compressed = snapshot.read_bytes()
    if expected_hash and hashlib.sha256(compressed).hexdigest() != expected_hash.lower():
        raise ValueError("快照校验值不匹配")
    data = json.loads(gzip.decompress(compressed))
    sections = {"news", "calendar", "quotes", "macro", "macro_history", "options", "board_memberships"}
    if not {"news", "calendar", "quotes", "chinese"} <= data.keys():
        raise ValueError("快照缺少必需数据")
    state = [
        (key, json.dumps(value, ensure_ascii=False, allow_nan=False))
        for key, value in data.items()
        if key in sections or key.startswith(("listing_", "boards_", "chart3_"))
    ]
    translations = list(data["chinese"].items())
    destination.mkdir(parents=True, exist_ok=False)
    with closing(sqlite3.connect(destination / "market.sqlite3")) as db, db:
        db.execute("CREATE TABLE state (name TEXT PRIMARY KEY, body TEXT NOT NULL)")
        db.executemany("INSERT INTO state VALUES (?, ?)", state)
    with closing(sqlite3.connect(destination / "news-zh.sqlite3")) as db, db:
        db.execute("CREATE TABLE chinese (key TEXT PRIMARY KEY, body TEXT NOT NULL)")
        db.executemany("INSERT INTO chinese VALUES (?, ?)", translations)
    return len(state), len(translations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="将看板快照恢复到新的后台数据目录")
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    sections, translations = restore(args.snapshot, args.destination, args.sha256)
    print(f"已恢复 {sections} 个数据分区，{translations} 条译文缓存")

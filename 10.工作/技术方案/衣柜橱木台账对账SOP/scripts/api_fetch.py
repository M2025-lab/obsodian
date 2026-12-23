#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Excel 里的全部唯一项目单号丢给 preview-starlord 接口，落盘待比对。

输出（/tmp/kdocs/out/api/）：
  progress-rows.jsonl  接口返回的 progressList 逐行（一行=一个履约子单）
  zero-hit.jsonl       查询成功但无任何 progressList 行的项目单号
  state.json           断点状态（已完成的批）
"""
import json
import os
import sys
import time
import urllib.request

DATA_DIR = "/tmp/kdocs"
OUT_DIR = "/tmp/kdocs/out"
API_DIR = os.path.join(OUT_DIR, "api")
API_URL = "http://preview-starlord.home.ke.com/task-supplier/progress/query-by-plan"
BATCH = 200


def load_ids():
    ids, seen = [], set()
    for fn in sorted(os.listdir(OUT_DIR)):
        if not fn.startswith("records-") or not fn.endswith(".jsonl"):
            continue
        with open(os.path.join(OUT_DIR, fn), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                pid = r.get("project_id")
                if pid and pid not in seen:
                    seen.add(pid)
                    ids.append(pid)
    return ids


def call(batch):
    req = urllib.request.Request(
        API_URL,
        data=json.dumps({"projectOrderIds": batch}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())


def main():
    os.makedirs(API_DIR, exist_ok=True)
    state_path = os.path.join(API_DIR, "state.json")
    done = set()
    if os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as f:
            done = set(json.load(f))

    ids = load_ids()
    batches = [ids[i:i + BATCH] for i in range(0, len(ids), BATCH)]
    print("项目单号 %d 个，%d 批" % (len(ids), len(batches)), flush=True)

    rows_f = open(os.path.join(API_DIR, "progress-rows.jsonl"), "a", encoding="utf-8")
    zero_f = open(os.path.join(API_DIR, "zero-hit.jsonl"), "a", encoding="utf-8")
    try:
        for bi, batch in enumerate(batches):
            if bi in done:
                continue
            for attempt in range(3):
                try:
                    j = call(batch)
                    if j.get("code") != 2000:
                        raise RuntimeError("code=%s msg=%s" % (j.get("code"), j.get("message")))
                    break
                except Exception as e:
                    if attempt == 2:
                        print("[!!] batch %d 三次失败: %s" % (bi, e), flush=True)
                        raise
                    time.sleep(2 * (attempt + 1))
            plist = j.get("data", {}).get("progressList") or []
            hit = set()
            for row in plist:
                rows_f.write(json.dumps(row, ensure_ascii=False) + "\n")
                hit.add(str(row.get("projectOrderId")))
            for pid in batch:
                if pid not in hit:
                    zero_f.write(pid + "\n")
            done.add(bi)
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump(sorted(done), f)
            if bi % 20 == 0:
                print("[%d/%d] batch %d: +%d 行" % (bi + 1, len(batches), bi, len(plist)), flush=True)
    finally:
        rows_f.close()
        zero_f.close()
    print("DONE: %d 批完成" % len(done), flush=True)


if __name__ == "__main__":
    main()

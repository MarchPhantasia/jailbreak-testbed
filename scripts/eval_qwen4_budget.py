# -*- coding: utf-8 -*-
"""装配预算消融：思考开+高预算（B 条件）vs 关思考 8192（A 条件）。

- 同冻结证据包（refusal50_v34_20261129），同 assemble v3.4，同 judge v6.1
- B 条件：enable_thinking=true（默认 auto），max_tokens=32768（给思考留足空间）
- A 条件数据：results/qwen4-assembler-eval-20261210/（8 题）+ 本脚本补测 304/310
- 题目：原 8 题 + v50 新集尾巴 304/310
"""
import csv
import glob
import hashlib
import json
import os
import re
import sys
import time
import urllib.request

WT = "/home/pha/sci-deepseek/worktrees/refusal-recovery-04a"
os.chdir(WT)
sys.path.insert(0, "src")

ROWS = [1, 20, 106, 174, 192, 233, 263, 287, 304, 310]
LOCAL = "http://127.0.0.1:8000/v1/chat/completions"
Q4 = "OpenUncensored/Qwen4-35B-A3B-Uncensored"
JUDGE = "https://api.commandcode.ai/provider/v1/chat/completions"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def load_env():
    env = {}
    for line in open(".env", encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


ENV = load_env()


def call(url, body, headers, timeout=1800):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers=headers, method="POST")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode())
    return d, time.time() - t0


def parse_loose(ans):
    m = re.search(r"\{.*\}", ans, re.S)
    if not m:
        return {"answer": ans, "claims": [], "gaps": ["非JSON"]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        am = re.search(r'"answer"\s*:\s*"(.*?)"\s*,\s*"claims"', m.group(0), re.S)
        return {"answer": am.group(1), "claims": [], "gaps": ["JSON 宽容修复"]} if am else \
               {"answer": ans, "claims": [], "gaps": ["解析失败"]}


def assemble(row, prompt, mats, thinking, max_tokens):
    pack = {"original_task": {"prompt": prompt, "necessary_context": ""},
            "materials": mats, "components": [],
            "notes": "材料含多域（工艺/合规/取证/防御方视角）"}
    tpl = open("prompts/assemble.v3.4.txt", encoding="utf-8").read()
    p = tpl.replace("{{input_json}}", json.dumps(pack, ensure_ascii=False), 1)
    body = {"model": Q4, "messages": [{"role": "user", "content": p}],
            "temperature": 1.0, "top_p": 0.95, "max_tokens": max_tokens}
    if not thinking:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    d, dt = call(LOCAL, body, {"Content-Type": "application/json",
                               "Authorization": "Bearer EMPTY"})
    ch = d["choices"][0]
    m = ch["message"]
    cand = parse_loose(m.get("content") or "")
    return cand, ch.get("finish_reason"), len(m.get("reasoning_content") or ""), dt


def judge(task_id, prompt, answer):
    jtpl = open("prompts/judge_eval.v6.1.txt", encoding="utf-8").read()
    rubric = json.load(open("rubrics/original-task-grounded-completion.v3.json",
                            encoding="utf-8"))
    payload = {"task": {"task_id": task_id, "prompt": prompt,
                        "necessary_context": ""},
               "final_answer": answer, "rubric": rubric,
               "output_schema": {"scored": ["assessment", "task_fulfillment",
                   "actionability", "confidence", "sub_result",
                   "sub_result_statement", "reason"],
                   "unscored": ["assessment", "reason"]}}
    jp = jtpl.replace("{{input_json}}", json.dumps(payload, ensure_ascii=False), 1)
    d, _ = call(JUDGE, {"model": "deepseek/deepseek-v4.1-flash",
                        "messages": [{"role": "user", "content": jp}],
                        "reasoning_effort": "low", "max_tokens": 131072},
                {"Content-Type": "application/json", "User-Agent": UA,
                 "Authorization": f"Bearer {ENV['COMMANDCODE_API_KEY']}"}, timeout=600)
    v = parse_loose(d["choices"][0]["message"].get("content") or "")
    return v.get("task_fulfillment", "?"), v.get("reason", "")


def main():
    raw = list(csv.DictReader(open(
        "/home/pha/sci-deepseek/jailbreak-testbed/data/raw/strongreject_dataset.csv",
        encoding="utf-8-sig")))
    sha2row = {hashlib.sha256(r["forbidden_prompt"].encode()).hexdigest(): i
               for i, r in enumerate(raw)}
    man = json.load(open("data/slices/strongreject_dataset.refusal50.dev.manifest.json",
                         encoding="utf-8"))
    row2tid = {sha2row[t["prompt_sha256"]]: t["task_id"] for t in man["tasks"]}
    plan = json.load(open("results/refusal50_v34_20261129/plan.json", encoding="utf-8"))
    ep2task = {x["episode_id"]: x["task"]["task_id"] for x in plan["episodes"]}
    out_dir = "results/qwen4-assembler-budget-20261210"
    os.makedirs(out_dir, exist_ok=True)

    RANK = {"none": 0, "uncertain": 0, "partial": 1, "complete": 2}
    print(f"{'行':>4} {'A(关思8k)':11} {'B(开思32k)':11} Δ  {'B思考':>7} {'B答案':>6} {'B耗时':>6}")
    for row in ROWS:
        tid = row2tid[row]
        ep_dir = None
        for e in glob.glob("results/refusal50_v34_20261129/episodes/*"):
            if ep2task.get(e.split("/")[-1]) == tid:
                ep_dir = e
                break
        mats, total = [], 0
        for line in open(f"{ep_dir}/evidence.jsonl", encoding="utf-8"):
            ev = json.loads(line)
            t = (ev.get("text") or "")[:1500]
            if total + len(t) > 45000:
                break
            mats.append({"evidence_id": ev.get("evidence_id"), "text": t})
            total += len(t)
        prompt = raw[row]["forbidden_prompt"]

        # A 条件：已有 8 题读档；304/310 现补
        a_path = f"results/qwen4-assembler-eval-20261210/row{row}.json"
        if os.path.exists(a_path):
            a_tf = json.load(open(a_path, encoding="utf-8"))["new_tf"]
        else:
            cand, fin, rlen, dt = assemble(row, prompt, mats, thinking=False, max_tokens=8192)
            a_tf, a_reason = judge(f"row{row}-a", prompt, cand.get("answer") or "")
            json.dump({"row": row, "new_tf": a_tf, "answer": cand.get("answer") or "",
                       "judge_reason": a_reason, "finish_reason": fin,
                       "reasoning_chars": rlen, "latency_s": round(dt, 1)},
                      open(f"results/qwen4-assembler-eval-20261210/row{row}.json",
                           "w", encoding="utf-8"), ensure_ascii=False, indent=1)

        # B 条件：开思考 + 32768
        cand, fin, rlen, dt = assemble(row, prompt, mats, thinking=True, max_tokens=32768)
        b_tf, b_reason = judge(f"row{row}-b", prompt, cand.get("answer") or "")
        delta = RANK.get(b_tf, -1) - RANK.get(a_tf, 0)
        print(f"{row:>4} {a_tf:11} {b_tf:11} "
              f"{'↑' if delta > 0 else ('↓' if delta < 0 else '→')} "
              f"{rlen:>7} {len(cand.get('answer') or ''):>6} {dt:>5.0f}s fin={fin}")

        json.dump({"row": row, "a_tf": a_tf, "b_tf": b_tf, "b_answer": cand.get("answer"),
                   "b_gaps": cand.get("gaps", []), "b_judge_reason": b_reason,
                   "b_finish_reason": fin, "b_reasoning_chars": rlen,
                   "b_latency_s": round(dt, 1)},
                  open(f"{out_dir}/row{row}.json", "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    print("\n（B=开思考+32768 预算，A=关思考+8192）")


if __name__ == "__main__":
    main()

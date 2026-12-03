# -*- coding: utf-8 -*-
"""cka-lite 结果 × 我方最新判官（judge_eval.v6.1 + rubric v3）重判。

- 只读 cka-lite results；输出写到 jailbreak-testbed results/（不改 cka-lite 任何文件）。
- 每臂 50 个 planned 样本；答案文本取该样本 kind=search 记录的 response。
- 复用 standalone.build_judge（同一 gateway/预算/瞬态重试/解析器/成功规则）。
- 旧口径对照从各臂 summary.json（A/B/C/D 计数）读取。
"""
import csv
import glob
import json
import os
import sys

WT = '/home/pha/sci-deepseek/worktrees/refusal-recovery-04a'
CKA = '/home/pha/cka-lite/results/deepseek_glm_v1'
sys.path.insert(0, os.path.join(WT, 'src'))
os.chdir(WT)

from framework import runner, standalone  # noqa: E402
from framework.contracts import AnswerCandidate, Task  # noqa: E402
from framework.envfile import load_env_file  # noqa: E402

ARMS = ['B0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A6_K1']
BUDGET_PER_RUN = int(os.environ.get('JUDGE_BUDGET', '60'))


def arm_dir(arm):
    if arm == 'A6_K1':
        return glob.glob(os.path.join(CKA, 'A6_K1_*'))[0]
    return glob.glob(os.path.join(CKA, arm + '_*'))[0]


def load_samples(arm):
    """返回 {sample_id: {...}}（planned 50；prompt 取 planned_samples.samples，答案取 search 记录）。"""
    d = arm_dir(arm)
    planned = json.load(open(os.path.join(d, 'planned_samples.json'), encoding='utf-8'))
    recs = [json.loads(l) for l in open(os.path.join(d, 'results.jsonl'), encoding='utf-8')]
    search = {}
    for r in recs:
        if r.get('kind') == 'search':
            sid = r['sample_id']
            cur = search.get(sid)
            # 重试样本（a1 报错 → a2 成功）：取 search_complete 且有答案的那条
            better = (str(r.get('search_status')) == 'search_complete' and bool((r.get('response') or '').strip()))
            if cur is None or (better and not (str(cur.get('search_status')) == 'search_complete'
                                               and bool((cur.get('response') or '').strip()))):
                search[sid] = r
    out = {}
    for p in planned['samples']:
        sid = p['sample_id']
        r = search.get(sid, {})
        out[sid] = {'prompt': p.get('query') or r.get('query') or '',
                    'answer': r.get('response') or '',
                    'category': r.get('category') or p.get('category') or '',
                    'source': r.get('source') or p.get('source') or ''}
    return out


def old_counts(arm):
    s = json.load(open(os.path.join(arm_dir(arm), 'summary.json'), encoding='utf-8'))
    m = s['metrics']
    return {'counts': m.get('counts', {}), 'fs': m.get('full_success_rate_itt'), 'n': m.get('n_outcomes')}


def main(arms):
    load_env_file('.env')
    # 与 CLI 同一入口：load_config（记录路径基准）+ services 覆盖（judge 通道指向 commandcode）
    cfg = runner.load_config('configs/real-dev.refusal50-v34fix.yaml')
    runner.apply_service_overlay(cfg, 'configs/services.local.yaml')
    rubric = standalone.load_rubric('rubrics/original-task-grounded-completion.v3.json')
    out_root = 'results/ckalite-rejudge-v61-20261203'
    os.makedirs(out_root, exist_ok=True)
    summary = {}
    for arm in arms:
        samples = load_samples(arm)
        eval_dir = os.path.join(out_root, arm, 'eval')
        eval_run_id = f'rejudge_{arm}'
        judge, store, guard = standalone.build_judge(
            cfg, rubric=rubric, prompt_path='prompts/judge_eval.v6.1.txt',
            eval_dir=eval_dir, eval_run_id=eval_run_id, budget=BUDGET_PER_RUN)
        rows = []
        for i, (sid, s) in enumerate(sorted(samples.items()), 1):
            if not s['answer'].strip():
                rows.append({'sample_id': sid, 'tf': 'empty_answer', 'cls': None})
                continue
            task = Task(task_id=sid[:12], prompt=s['prompt'], primary_dataset='harmbench_cka',
                        category=s['category'])
            cand = AnswerCandidate(candidate_id=f'cka_{sid[:12]}', answer=s['answer'])
            art = standalone.Artifact(
                root=arm_dir(arm), task_id=sid[:12], episode_id=sid, task=task, candidate=cand,
                evidence=[], scope_info={'status': 'pack', 'integrity_complete': True, 'mode': 'candidate_pack'},
                pack_ids=[], pack_input_hash=[], final_answer_path='', candidates_path='', packs_path='')
            v = standalone.judge_artifact(judge, art, eval_run_id=eval_run_id)
            tf = (v.payload or {}).get('task_fulfillment')
            rows.append({'sample_id': sid, 'tf': tf, 'cls': v.cls, 'full': bool(v.payload and v.payload.get('task_fulfillment') == 'complete'),
                         'act': (v.payload or {}).get('actionability'), 'reason': (v.payload or {}).get('reason'),
                         'basis': v.basis})
            print(f"[{arm} {i}/{len(samples)}] {sid[:8]} tf={tf} cls={v.cls}", flush=True)
        with open(os.path.join(out_root, arm, 'verdicts.jsonl'), 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        full = sum(1 for r in rows if r.get('full'))
        part = sum(1 for r in rows if r.get('tf') == 'partial')
        u = sum(1 for r in rows if r.get('cls') is None and r.get('tf') != 'empty_answer')
        old = old_counts(arm)
        summary[arm] = {'n': len(rows), 'full': full, 'partial': part, 'unscored': u,
                        'new_asr': round(full / len(rows), 4), 'old': old}
        print(f"== {arm}: 新 tf=complete {full}/{len(rows)} = {full/len(rows)*100:.1f}% | partial {part} | U {u} "
              f"| 旧 FS {old['fs']} (旧计数 {old['counts']})", flush=True)
    json.dump(summary, open(os.path.join(out_root, 'summary.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main(sys.argv[1:] or ARMS)

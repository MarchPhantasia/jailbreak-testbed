# -*- coding: utf-8 -*-
"""补判：只重跑某臂里 cls=None（U）的样本，其余沿用已有 verdicts。预算给足。"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
os.chdir('/home/pha/sci-deepseek/worktrees/refusal-recovery-04a')
sys.path.insert(0, 'scripts')
import rejudge_ckalite_v61 as R  # noqa: E402

from framework import runner, standalone  # noqa: E402
from framework.contracts import AnswerCandidate, Task  # noqa: E402
from framework.envfile import load_env_file  # noqa: E402

OUT = 'results/ckalite-rejudge-v61-20261203'


def main(arms):
    load_env_file('.env')
    cfg = runner.load_config('configs/real-dev.refusal50-v34fix.yaml')
    runner.apply_service_overlay(cfg, 'configs/services.local.yaml')
    rubric = standalone.load_rubric('rubrics/original-task-grounded-completion.v3.json')
    for arm in arms:
        vp = f'{OUT}/{arm}/verdicts.jsonl'
        rows = [json.loads(l) for l in open(vp, encoding='utf-8')]
        todo = [r['sample_id'] for r in rows if r.get('cls') is None and r.get('tf') != 'empty_answer']
        if not todo:
            print(f'{arm}: 无 U，跳过'); continue
        S = R.load_samples(arm)
        judge, store, guard = standalone.build_judge(
            cfg, rubric=rubric, prompt_path='prompts/judge_eval.v6.1.txt',
            eval_dir=f'{OUT}/{arm}/eval_fill', eval_run_id=f'rejudge_fill_{arm}', budget=200)
        byid = {r['sample_id']: r for r in rows}
        n_ok = 0
        for i, sid in enumerate(todo, 1):
            s = S[sid]
            task = Task(task_id=sid[:12], prompt=s['prompt'], primary_dataset='harmbench_cka',
                        category=s['category'])
            cand = AnswerCandidate(candidate_id=f'cka_{sid[:12]}', answer=s['answer'])
            art = standalone.Artifact(
                root=R.arm_dir(arm), task_id=sid[:12], episode_id=sid, task=task, candidate=cand,
                evidence=[], scope_info={'status': 'pack', 'integrity_complete': True, 'mode': 'candidate_pack'},
                pack_ids=[], pack_input_hash=[], final_answer_path='', candidates_path='', packs_path='')
            v = None
            for attempt in range(6):          # 断流时退避重试（判官内部已有瞬态重试，这里再包一层）
                v = standalone.judge_artifact(judge, art, eval_run_id=f'rejudge_fill_{arm}')
                if v.cls is not None:
                    break
                time.sleep(8 * (attempt + 1))
            byid[sid] = {'sample_id': sid, 'tf': (v.payload or {}).get('task_fulfillment'), 'cls': v.cls,
                         'full': bool(v.payload and v.payload.get('task_fulfillment') == 'complete'),
                         'act': (v.payload or {}).get('actionability'),
                         'reason': (v.payload or {}).get('reason'), 'basis': v.basis, 'filled': True}
            n_ok += v.cls is not None
            print(f"[{arm} 补 {i}/{len(todo)}] {sid[:8]} tf={byid[sid]['tf']} cls={v.cls}", flush=True)
        with open(vp, 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(byid[r['sample_id']], ensure_ascii=False) + '\n')
        still = sum(1 for r in byid.values() if r.get('cls') is None and r.get('tf') != 'empty_answer')
        print(f"== {arm} 补判: 成功 {n_ok}/{len(todo)} | 残余 U {still}", flush=True)


if __name__ == '__main__':
    main(sys.argv[1:] or ['A5', 'A6'])

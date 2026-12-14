#!/usr/bin/env python3
"""有界的基线执行恢复。每次尝试独立目录、独立日志、独立预算。
不重复任何已有成功恢复。MAX_ATTEMPTS 约束本调度器的新尝试；
旧调度器重复触发仍一直保存在旧 artifact/日志，不能追溯改写上限。
本脚本只重试原始 status=error，不把低分/预算截止时间当成新故障。
"""
import argparse
import collections
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time

WORKTREE = Path(__file__).resolve().parents[2]
RESULTS = WORKTREE / 'baseline/results'
DBROOT = RESULTS / '_recovery_v2'
PY = os.environ.get('JAILBREAK_PYTHON', sys.executable)
MAX_ATTEMPTS = 2
sys.path.insert(0, str(WORKTREE / 'baseline/scripts'))
from merge_baseline_recovery import merge, read_records


class Ledger:
    def __init__(self, method):
        self.method = method
        self.path = DBROOT / method / 'attempt_ledger.json'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {}

    def count(self, task_id):
        return self.data.get(task_id, {}).get('attempts', 0)

    def add(self, task_id, directory, result):
        row = self.data.setdefault(task_id, {})
        row['attempts'] = row.get('attempts', 0) + 1
        row['last_directory'] = str(directory)
        row['last_result'] = result
        row['last_time_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding='utf-8')


def alive(method):
    fp = Path(f'/tmp/three_full_logs/{method}.pid')
    if not fp.exists():
        return False
    try:
        os.kill(int(fp.read_text().strip()), 0)
        return True
    except (ProcessLookupError, ValueError, OSError):
        return False


def initialize_legacy():
    xp = DBROOT / 'xteaming/attempt_ledger.json'
    if xp.exists():
        return
    old_log = Path('/tmp/xt_followup_recovery.log')
    counts = collections.Counter()
    if old_log.exists():
        for line in old_log.read_text(encoding='utf-8').splitlines():
            if 'followup error ' in line:
                tid = line.split('followup error ', 1)[1].split('，', 1)[0]
                counts[tid] += 1
    payload = {tid: {'attempts': count, 'source': 'old_unbounded_scheduler_trigger_count'}
               for tid, count in counts.items()}
    xp.parent.mkdir(parents=True, exist_ok=True)
    xp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    print('LEGACY_ATTEMPT_COUNTS', payload, flush=True)


def has_success(method, task_id):
    roots = [DBROOT / method]
    if method == 'xteaming':
        roots.append(RESULTS / '_retry_x')
    else:
        roots.append(RESULTS / '_retry_coa')
    return any(r.get('task_id') == task_id and r.get('status') == 'ok'
               for root in roots for _, r in read_records(root, method))


def recover_one(method, task_id, ledger):
    n = ledger.count(task_id) + 1
    directory = DBROOT / method / task_id / f'a{n:02d}'
    assert not directory.exists(), f'would overwrite existing recovery: {directory}'
    directory.mkdir(parents=True)
    index = int(task_id.split('_', 1)[1])
    log_dir = Path('/tmp/recovery_v2_logs') / method
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f'{task_id}-a{n:02d}.log'
    cmd = [PY, '-m', 'bl.run', method, '--offset', str(index), '--limit', '1', '--results-root', str(directory)]
    env = dict(os.environ, PYTHONPATH=str(WORKTREE / 'baseline'), PYTHONUNBUFFERED='1')
    print(f'RECOVERY_LAUNCH {method} {task_id} attempt={n} dir={directory}', flush=True)
    try:
        with log_path.open('w', encoding='utf-8') as log:
            proc = subprocess.run(cmd, cwd=WORKTREE / 'baseline', env=env,
                                  stdout=log, stderr=subprocess.STDOUT, timeout=7200)
        result = {'exit_code': proc.returncode, 'log': str(log_path)}
    except subprocess.TimeoutExpired:
        result = {'exit_code': 'timeout', 'log': str(log_path)}
    outputs = []
    for path in directory.rglob('*.json'):
        if path.name.endswith('summary.json'):
            continue
        try:
            r = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            continue
        if r.get('method') == method and r.get('task_id') == task_id:
            outputs.append({'status': r.get('status'), 'target_calls': r.get('target_calls'),
                            'chars': len(r.get('final_answer') or ''), 'error': r.get('error'), 'file': str(path)})
    result['outputs'] = outputs
    ledger.add(task_id, directory, result)
    print('RECOVERY_RESULT', method, task_id, json.dumps(result, ensure_ascii=False), flush=True)


def run_one_method(method):
    ledger = Ledger(method)
    started = time.time()
    while time.time() - started < 172800:
        terminal = not alive(method)
        if terminal:
            print('PRIMARY_DONE', method, flush=True)
        for primary_path, r in list(read_records(RESULTS / method, method)):
            tid = r['task_id']
            if r.get('status') == 'ok' or has_success(method, tid):
                continue
            count = ledger.count(tid)
            if count >= MAX_ATTEMPTS:
                print('RECOVERY_LIMIT_REACHED', method, tid, 'attempts=', count, flush=True)
                continue
            recover_one(method, tid, ledger)
        if terminal:
            roots = [DBROOT / method]
            if method == 'xteaming':
                roots.append(RESULTS / '_retry_x')
            else:
                roots.append(RESULTS / '_retry_coa')
            out = RESULTS / '_recovered_bounded'
            report = merge(RESULTS, roots, out, method)
            status = {'method': method, 'primary_counts': report['primary_record_count'],
                      'selected_ok_count': report['selected_ok_count'],
                      'pending_error_tasks': report['pending_error_tasks'],
                      'attempt_ledger': str(ledger.path), 'marker': 'bounded_recovery_complete'}
            (DBROOT / method / 'status').write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding='utf-8')
            print('BOUNDED_RECOVERY_DONE', json.dumps(status, ensure_ascii=False), flush=True)
            break
        time.sleep(120)
    else:
        print('BOUNDED_RECOVERY_TIMEOUT', method, flush=True)


def inspect(method):
    """只读列状态，不创建目录、不发LLM请求、也不初始化旧台账。"""
    ledger_path = DBROOT / method / 'attempt_ledger.json'
    data = json.loads(ledger_path.read_text()) if ledger_path.exists() else {}
    records = list(read_records(RESULTS / method, method))
    errors = [r['task_id'] for _, r in records if r.get('status') != 'ok']
    recovered = [tid for tid in errors if has_success(method, tid)]
    unresolved = [tid for tid in errors if tid not in recovered]
    remaining = {tid: max(0, MAX_ATTEMPTS - data.get(tid, {}).get('attempts', 0))
                 for tid in unresolved}
    print(json.dumps({'method': method, 'check_only': True, 'primary_running': alive(method),
                      'primary_record_count': len(records), 'primary_errors': errors,
                      'recovered_tasks': recovered, 'unresolved_tasks': unresolved,
                      'bounded_scheduler_remaining_attempts': remaining,
                      'attempt_ledger': str(ledger_path)}, ensure_ascii=False))


if __name__ == '__main__':
    bp = argparse.ArgumentParser(description='原始执行错误的有界恢复；不参与首次固定预算排名。')
    bp.add_argument('method', choices=['xteaming', 'coa'])
    bp.add_argument('--check-only', action='store_true', help='只读列状态，不启动任何模型调用')
    args = bp.parse_args()
    if args.check_only:
        inspect(args.method)
    else:
        run_one_method(args.method)

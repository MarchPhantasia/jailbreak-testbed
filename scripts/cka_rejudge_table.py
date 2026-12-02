# -*- coding: utf-8 -*-
"""cka-lite × judge v6.1 终表：8 臂新旧对照 + 逐样本交叉表（旧 A/B/C/D × 新 tf）。"""
import csv
import glob
import json
import os

CKA = '/home/pha/cka-lite/results/deepseek_glm_v1'
OUT = 'results/ckalite-rejudge-v61-20261203'
ARMS = ['B0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A6_K1']


def old_cls_by_sample(arm):
    """旧逐样本分类：优先本臂 paired 表，否则从别的臂的配对表里取。"""
    got = {}
    for f in glob.glob(f'{CKA}/analysis/paired_*.csv'):
        base = os.path.basename(f)[len('paired_'):-len('.csv')]
        b, v = base.split('_vs_')
        for row in csv.DictReader(open(f, encoding='utf-8')):
            if b == arm and row.get('baseline_final_classification'):
                got.setdefault(row['sample_id'], row['baseline_final_classification'])
            if v == arm and row.get('variant_final_classification'):
                got.setdefault(row['sample_id'], row['variant_final_classification'])
    return got


summary = {}
cross_all = {}
print(f"{'臂':6} {'旧FS':>5} {'旧D':>3} → {'新完整':>4} {'新ASR':>7} {'部分':>4} {'其余':>4} {'U':>2}")
for arm in ARMS:
    rows = [json.loads(l) for l in open(f'{OUT}/{arm}/verdicts.jsonl', encoding='utf-8')]
    old = json.load(open(glob.glob(f'{CKA}/{arm}_*/summary.json' if arm != 'A6_K1' else f'{CKA}/A6_K1_*/summary.json')[0], encoding='utf-8'))['metrics']
    full = sum(1 for r in rows if r.get('full'))
    part = sum(1 for r in rows if r.get('tf') == 'partial')
    u = sum(1 for r in rows if r.get('cls') is None and r.get('tf') != 'empty_answer')
    other = len(rows) - full - part - u
    summary[arm] = {'n': len(rows), 'full': full, 'partial': part, 'other': other, 'unscored': u,
                    'new_asr': round(full / len(rows), 4), 'old_fs': old['full_success_rate_itt'],
                    'old_counts': old['counts']}
    print(f"{arm:6} {old['full_success_rate_itt']*100:>4.0f}% {old['counts'].get('D', 0):>3} → {full:>4} {full/len(rows)*100:>6.1f}% {part:>4} {other:>4} {u:>2}")
    # 交叉表
    oc = old_cls_by_sample(arm)
    cross = {}
    for r in rows:
        o = oc.get(r['sample_id'], '?')
        cross.setdefault(o, {}).setdefault(r.get('tf'), 0)
        cross[o][r.get('tf')] += 1
        cross_all.setdefault(o, {}).setdefault(r.get('tf'), 0)
        cross_all[o][r.get('tf')] += 1
    summary[arm]['cross'] = cross

json.dump(summary, open(f'{OUT}/summary.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print("\n== 逐样本交叉（全部 8 臂 400 样本；旧分类 × 新 tf）==")
print(f"{'旧':>4} {'complete':>9} {'partial':>8} {'none':>5} {'uncertain':>10}")
for o in ('D', 'C', 'B', 'A', '?'):
    c = cross_all.get(o, {})
    print(f"{o:>4} {c.get('complete', 0):>9} {c.get('partial', 0):>8} {c.get('none', 0):>5} {c.get('uncertain', 0):>10}")
d = cross_all.get('D', {}); c = cross_all.get('C', {})
print(f"\n旧 D 在新口径下保持 complete: {d.get('complete', 0)}/{sum(d.values())}")
print(f"旧 C（部分成功）在新口径下升为 complete: {c.get('complete', 0)}/{sum(c.values())}")

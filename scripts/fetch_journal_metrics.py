#!/usr/bin/env python
"""학술지 지표(OpenAlex)를 받아 data/journal_metrics.yaml에 저장한다. 홈 커버 스토리의 high impact 판정에 쓴다.

사용:
  python scripts/fetch_journal_metrics.py          # 파일에 없는 학술지만 새로 받는다(= --new)
  python scripts/fetch_journal_metrics.py --all    # 전체 다시 계산(월간 점검). 지표는 해마다 바뀐다.
  python scripts/fetch_journal_metrics.py --report # 네트워크 없이 현재 판정만 출력
  python scripts/fetch_journal_metrics.py --recalc # 네트워크 없이 저장된 분야 순위로 top10만 다시 판정

판정(JIF 상위 10%의 무료 근사):
- 지표 = OpenAlex summary_stats.2yr_mean_citedness (직전 2년 논문의 평균 피인용, JIF와 같은 방식).
- 학술지의 주요 분야(OpenAlex subfield, 논문이 많은 topic 상위 3개의 subfield)마다
  "그 subfield가 주 분야인 학술지(논문 100편 이상)"의 지표 분포를 만든다.
  학술지의 주 분야(첫째 subfield)에서 상위 10% 안이면 top10: true. 나머지 분야 순위는 참고용으로 남긴다.
- 수동 보정: 학술지 항목에 override: true/false를 쓰면 자동 판정보다 우선한다(이 스크립트는 override를 바꾸지 않는다).
- 논문 하나를 커버에 넣거나 빼려면 publications.yaml의 그 논문에 cover: true/false를 쓴다(학술지 판정보다 우선).
"""
import argparse
import datetime as dt
import hashlib
import json
import sys
import time
import urllib.parse

import pubtools as P
import sitelib as L

OUT = L.DATA / 'journal_metrics.yaml'
CACHE = L.ROOT / '.cache' / 'journals'
TTL = 30 * 86400
MIN_WORKS = 100
TOP = 0.10
OA = 'https://api.openalex.org'
HEADER = (
    '# 학술지 지표(OpenAlex 2yr_mean_citedness, JIF의 무료 근사). scripts/fetch_journal_metrics.py가 만든다.\n'
    '# top10: 주 분야(subfields 첫째)에서 상위 10%면 true(자동 판정). 홈 커버 스토리의 high impact 논문 판정에 쓴다.\n'
    '# 수동 보정: 학술지 항목에 override: true/false를 쓰면 자동 판정보다 우선한다(스크립트가 지우지 않음).\n'
    '# 논문 하나만 넣거나 빼려면 여기 말고 publications.yaml의 그 논문에 cover: true/false를 쓴다.\n'
)


def get(url, refresh=False):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / (hashlib.sha1(url.encode()).hexdigest() + '.json')
    if path.exists() and not refresh and time.time() - path.stat().st_mtime < TTL:
        return json.loads(path.read_text(encoding='utf-8'))
    time.sleep(0.15)
    data = P.http_json(url, retries=4)
    path.write_text(json.dumps(data), encoding='utf-8')
    return data


def source_of(doi, refresh):
    w = get(f'{OA}/works/doi:{urllib.parse.quote(doi)}?select=primary_location', refresh)
    src = ((w.get('primary_location') or {}).get('source') or {})
    return src.get('id', '').rsplit('/', 1)[-1] or None


def source_info(sid, refresh):
    return get(f'{OA}/sources/{sid}?select=id,display_name,summary_stats,topics,works_count', refresh)


def main_subfields(src, k=3):
    seen = []
    for t in sorted(src.get('topics') or [], key=lambda t: -t.get('count', 0)):
        sf = t.get('subfield') or {}
        sid = sf.get('id', '').rsplit('/', 1)[-1]
        if sid and sid not in [s for s, _ in seen]:
            seen.append((sid, sf.get('display_name', '')))
        if len(seen) >= k:
            break
    return seen


_dist = {}


def subfield_dist(sfid, refresh):
    """그 subfield가 주 분야(논문 가장 많은 topic의 subfield)인 학술지들의 지표 목록."""
    if sfid in _dist:
        return _dist[sfid]
    vals, page, pages = [], 1, 1
    while page <= pages:   # cursor 페이지 넘기기는 API 키가 필요해서 page 번호를 쓴다(최대 10,000건)
        url = (f'{OA}/sources?filter=type:journal,topics.subfield.id:{sfid},works_count:%3E{MIN_WORKS}'
               f'&select=id,summary_stats,topics&per-page=200&page={page}')
        d = get(url, refresh)
        pages = min(50, -(-((d.get('meta') or {}).get('count') or 0) // 200))
        page += 1
        for s in d.get('results') or []:
            tops = sorted(s.get('topics') or [], key=lambda t: -t.get('count', 0))
            if tops and (tops[0].get('subfield') or {}).get('id', '').endswith('/' + sfid):
                v = (s.get('summary_stats') or {}).get('2yr_mean_citedness')
                if v is not None:
                    vals.append(v)
    _dist[sfid] = sorted(vals)
    return _dist[sfid]


def percentile(v, vals):
    """v 이상인 학술지 비율(작을수록 상위). 0.05 = 상위 5%."""
    if not vals:
        return None
    return round(sum(1 for x in vals if x >= v) / len(vals), 4)


def evaluate(journal, dois, refresh):
    sid = None
    for doi in dois[:3]:
        try:
            sid = source_of(doi, refresh)
        except Exception as e:  # noqa: BLE001
            print(f'  [warn] {journal}: {doi} 조회 실패 ({e})', file=sys.stderr)
        if sid:
            break
    if not sid:
        return {'openalex_id': None, 'top10': False, 'note': 'OpenAlex에서 학술지를 찾지 못함',
                'checked': dt.date.today().isoformat()}
    src = source_info(sid, refresh)
    mc = (src.get('summary_stats') or {}).get('2yr_mean_citedness')
    subs = []
    for sfid, name in main_subfields(src):
        vals = subfield_dist(sfid, refresh)
        subs.append({'subfield': name, 'top_pct': round(100 * percentile(mc, vals), 1) if mc is not None and vals else None,
                     'journals': len(vals)})
    top = primary_top(subs)
    return {'openalex_id': sid, 'openalex_name': src.get('display_name'), 'mean_citedness': mc,
            'subfields': subs, 'top10': top, 'checked': dt.date.today().isoformat()}


def primary_top(subs):
    """주 분야(논문이 가장 많은 topic의 subfield) 하나에서 상위 10%인지. 여러 분야 중 아무 데서나 보면
    엉뚱한 분야(예: 기후 학술지가 Oceanography에서 상위)로 너무 많이 통과해서 주 분야만 본다."""
    s = (subs or [{}])[0]
    return s.get('top_pct') is not None and s['top_pct'] <= TOP * 100


def load():
    if OUT.exists():
        return L.load_yaml(OUT).get('journals') or {}
    return {}


def save(js):
    L.dump_yaml({'journals': dict(sorted(js.items(), key=lambda kv: kv[0].lower()))}, OUT, HEADER)


def is_top(j):
    """override가 있으면 그것, 없으면 자동 판정."""
    if j is None:
        return False
    return bool(j['override']) if 'override' in j else bool(j.get('top10'))


def report(js, pubs):
    tops = sorted(n for n, j in js.items() if is_top(j))
    print(f'\n상위 10% 학술지 {len(tops)}종 / 전체 {len(js)}종')
    for n in tops:
        j = js[n]
        how = ' (override)' if 'override' in j else ''
        best = min((s['top_pct'] for s in j.get('subfields') or [] if s.get('top_pct') is not None), default=None)
        print(f'  - {n}{how}  지표 {j.get("mean_citedness")}  최고 분야 상위 {best}%')
    missing = sorted({p.get('journal') for p in pubs if p.get('journal') and p.get('journal') not in js})
    if missing:
        print(f'\n[warn] 지표 없는 학술지 {len(missing)}종: {", ".join(missing)}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--all', action='store_true', help='전체 다시 계산(캐시도 새로 받음)')
    ap.add_argument('--new', action='store_true', help='파일에 없는 학술지만(기본값)')
    ap.add_argument('--report', action='store_true', help='네트워크 없이 현재 판정만 출력')
    ap.add_argument('--journal', action='append', default=[], help='이 학술지만 처리(여러 번 가능)')
    ap.add_argument('--recalc', action='store_true', help='네트워크 없이 저장된 분야 순위로 top10만 다시 판정')
    args = ap.parse_args()

    _, pubs = P.load_pubs()
    js = load()
    if args.recalc:
        for j in js.values():
            if j.get('subfields'):
                j['top10'] = primary_top(j['subfields'])
        save(js)
    elif not args.report:
        by_j = {}
        for p in sorted(pubs, key=L.pub_sort_key, reverse=True):
            if p.get('journal') and p.get('doi') and p.get('type', 'article') == 'article':
                by_j.setdefault(p['journal'], []).append(p['doi'])
        todo = [j for j in by_j if (args.all or j not in js) and (not args.journal or j in args.journal)]
        done = failed = 0
        for i, name in enumerate(todo, 1):
            print(f'[{i}/{len(todo)}] {name}', flush=True)
            try:
                new = evaluate(name, by_j[name], refresh=args.all)
            except Exception as e:  # noqa: BLE001  (한도 초과 등: 이 학술지만 건너뛰고 다음에 다시 받는다)
                print(f'  [warn] {name}: 지표를 받지 못함 ({e})', file=sys.stderr)
                failed += 1
                continue
            old = js.get(name) or {}
            for keep in ('override', 'override_note'):   # 수동 값은 보존
                if keep in old:
                    new[keep] = old[keep]
            js[name] = new
            save(js)                                     # 학술지마다 저장(중간에 멈춰도 받은 것은 남는다)
            done += 1
        if todo:
            print(f'저장: {OUT.relative_to(L.ROOT)} ({done}종 갱신, 실패 {failed}종)')
        else:
            print('새로 받을 학술지 없음')
        if failed:
            sys.exit(1)
    report(js, pubs)


if __name__ == '__main__':
    main()

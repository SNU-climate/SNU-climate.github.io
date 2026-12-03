#!/usr/bin/env python
"""DOI로 논문을 publications.yaml에 추가한다.

사용: python scripts/add_publication.py 10.1038/s41558-024-01928-0 [DOI ...] [--corresponding] [--featured]
- Crossref에서 메타데이터를 받아 정규화해서 넣는다. 이미 있는 DOI는 건너뛴다.
- 추가 후 build.py와 validate.py를 실행해 확인한다.
"""
import argparse
import sys

import pubtools as P


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('dois', nargs='+')
    ap.add_argument('--corresponding', action='store_true', help='교신저자 논문으로 표시')
    ap.add_argument('--featured', action='store_true', help='주요 논문으로 표시')
    args = ap.parse_args()

    meta, pubs = P.load_pubs()
    have = {P.norm_doi(p['doi']) for p in pubs if p.get('doi')}
    added = failed = 0
    for doi in args.dois:
        doi = P.norm_doi(doi)
        if doi in have:
            print(f'[skip] 이미 있음: {doi}')
            continue
        try:
            entry = P.crossref_to_entry(P.crossref_work(doi))
        except Exception as e:  # noqa: BLE001
            print(f'[error] Crossref 조회 실패: {doi} ({e})', file=sys.stderr)
            failed += 1
            continue
        if entry.get('needs_review'):
            print(f'[warn] 발행일 정보가 없어 needs_review로 넣었습니다(화면에 안 보임): {doi}')
        if args.corresponding:
            entry['corresponding'] = True
        if args.featured:
            entry['featured'] = True
        pubs.append(entry)
        have.add(doi)
        added += 1
        print(f"[add] {entry.get('year')} {entry.get('journal')} — {entry.get('title')[:80]}")
    if added:
        P.save_pubs(meta, pubs)
    print(f'추가 {added}건, 실패 {failed}건, 전체 {len(pubs)}건')
    if added:   # 새 학술지면 지표를 받아 홈 커버(high impact) 판정에 반영한다. 실패해도 추가는 유지.
        import subprocess
        here = P.L.ROOT / 'scripts' / 'fetch_journal_metrics.py'
        r = subprocess.run([sys.executable, str(here), '--new'], capture_output=True, text=True)
        tail = [ln for ln in (r.stdout or '').splitlines() if ln.startswith(('[', '저장', '새로'))]
        print('\n'.join(tail[-5:]) or '학술지 지표 확인 완료')
        if r.returncode:
            print('[warn] 학술지 지표를 받지 못했습니다. 나중에 python scripts/fetch_journal_metrics.py 를 실행하세요.',
                  file=sys.stderr)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()

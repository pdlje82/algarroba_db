"""Complete external-reader text parity, programme coverage and input preservation."""
import hashlib,json,re
from pathlib import Path

edition=Path(__file__).resolve().parent
repo=edition.parents[3]; research=edition/'research'
normalize=lambda s:re.sub(r'\s+',' ',s.replace('\ufeff','')).strip()
expected=normalize((edition/'listening.txt').read_text(encoding='utf-8'))
converted=normalize((research/'calibre-roundtrip.txt').read_text(encoding='utf-8-sig'))
assert expected==converted,'Complete Calibre text does not match manuscript'
baseline=json.loads((research/'preservation-baseline.json').read_text(encoding='utf-8'))
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(repo/'data/knowledge.sqlite')==baseline['database_sha256']
assert digest(repo/'ebooks/funding-primer/editions/2026-11-14/funding-primer.epub')==baseline['first_book_epub_sha256']
sources=json.loads((research/'used-source-hashes.json').read_text(encoding='utf-8'))
for source in sources: assert digest(repo/source['path'])==source['sha256'],source['id']
read=json.loads((research/'funding-reading.json').read_text(encoding='utf-8'))
mapping=json.loads((edition/'programme-map.json').read_text(encoding='utf-8'))
assert {x['topic_id'] for x in mapping}==set(read['programme_branch_ids']) and len(mapping)==16
assert len(list((edition/'chapters').glob('*.md')))==20
book=(edition/'manuscript.md').read_text(encoding='utf-8')
assert not re.search(r'not (?:financial|legal) advice|disclaimer|consult (?:a|your) (?:financial|legal)',book,re.I)
report={'calibre_complete_text_roundtrip':'pass','normalized_characters':len(expected),
        'sixteen_live_branches':'pass','chapters':20,'accepted_database_sha256_unchanged':True,
        'original_primer_epub_sha256_unchanged':True,'used_source_hashes_unchanged':len(sources),
        'disclaimer_screen':'pass'}
(research/'preservation-validation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
print(json.dumps(report,indent=2))

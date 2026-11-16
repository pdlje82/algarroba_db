"""Independent text round-trip and unchanged-input checks for this publication."""
import hashlib
import json
import re
import sqlite3
from pathlib import Path

edition=Path(__file__).resolve().parent
repo=edition.parents[3]
research=edition/'research'
normalize=lambda s: re.sub(r'\s+',' ',s.replace('\ufeff','')).strip()
expected=normalize((edition/'listening.txt').read_text(encoding='utf-8'))
converted=normalize((research/'calibre-roundtrip.txt').read_text(encoding='utf-8-sig'))
assert expected==converted,'Calibre round-trip differs from complete manuscript text'
baseline=json.loads((research/'preservation-baseline.json').read_text(encoding='utf-8'))
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(repo/'data/knowledge.sqlite')==baseline['database_sha256'],'Accepted database changed'
for name,value in baseline['sources_sha256'].items():
    assert digest(repo/'doc_library'/name)==value, name
used=json.loads((research/'used-source-hashes.json').read_text(encoding='utf-8'))
for source in used: assert digest(repo/source['path'])==source['sha256'],source['id']
c=sqlite3.connect((repo/'data/knowledge.sqlite').as_uri()+'?mode=ro',uri=True)
# The database byte identity also covers plans, evidence, memberships and accepted sources.
report={'calibre_complete_text_roundtrip':'pass','normalized_characters':len(expected),
        'accepted_database_sha256_unchanged':True,'baseline_pdf_hashes_unchanged':len(baseline['sources_sha256']),
        'used_source_hashes_unchanged':len(used),'baseline_revision':baseline['revision']}
(research/'preservation-validation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
print(json.dumps(report,indent=2))

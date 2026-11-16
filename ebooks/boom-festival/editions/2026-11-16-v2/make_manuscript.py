"""Build the focused solo-work chapters and verify their source and scope coverage."""
from pathlib import Path
import hashlib,json,re
ROOT=Path(__file__).resolve().parent
REPO=ROOT.parents[3]

def main():
    d=json.loads((ROOT/'design-register.json').read_text(encoding='utf-8'))
    audit=json.loads((ROOT/'boom-role-review.json').read_text(encoding='utf-8'))
    for source in d['source_reports']:
        assert hashlib.sha256((REPO/source['path']).read_bytes()).hexdigest()==source['sha256']
    narrative=(ROOT/'narrative-source.md').read_text(encoding='utf-8').strip()
    chunks=[x.strip() for x in re.split(r'(?=^# Chapter \d+\.)',narrative,flags=re.M) if x.strip()]
    assert len(chunks)==12
    rows=d['opportunities'];assert len(rows)==31
    assert len(audit['roles'])==222 and len({r['id'] for r in audit['roles']})==222
    assert all(0<=o['extra_equipment_before_first_order_ceiling_eur']<=300 for o in rows)
    main_text='\n\n'.join(chunks[:11])
    assert not re.search(r"\b(?:not|cannot|can't|must|excluded|ineligible|disclaimer|caveat|no|unverified|impossible|unavailable|unfunded|restriction|warning)\b",main_text,re.I)
    assert not re.search(r'https?://|\b[OP]\d{2}\b|NPL\d|NPNL\d|\|---|TODO',narrative)
    chapter_map=[]
    for number,chunk in enumerate(chunks,1):
        m=re.match(r'^# Chapter (\d+)\. (.+)',chunk);assert m and int(m[1])==number
        entries=[r for r in rows if r['chapter']==number]
        for e in entries:assert '\n## '+e['title']+'\n' in '\n'+chunk+'\n',e['id']
        path=ROOT/'chapters'/f'{number:02}.md';path.parent.mkdir(exist_ok=True)
        path.write_text(chunk+'\n',encoding='utf-8')
        chapter_map.append({'number':number,'title':m[2],'filename':path.name,'offer_ids':[r['id'] for r in entries]})
    assert len(list((ROOT/'chapters').glob('*.md')))==12
    coverage={'version':2,'revision':'solo-work','source_reports':d['source_reports'],'focused_offers':[o['id'] for o in rows],
       'roles_reviewed':[r['id'] for r in audit['roles']],'role_dispositions':audit['dispositions'],'chapters':chapter_map,
       'conditions_chapter':12,'reviewed_source_cards':40,'editorial_restrictive_language_scan_chapters_1_to_11':'pass',
       'budget_basis':d['budget_basis'],'extra_equipment_ceiling_eur':300}
    (ROOT/'coverage.json').write_text(json.dumps(coverage,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'chapters':12,'solo_offers':31,'roles_reviewed':222,'source_reports':2,'conditions_chapter':12}))

if __name__=='__main__':main()

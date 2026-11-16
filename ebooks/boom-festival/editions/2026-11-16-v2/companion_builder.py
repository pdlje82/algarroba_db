"""Create the focused opportunity catalogue, full Boom review and source companion."""
from pathlib import Path
import hashlib,json,os,re
from urllib.parse import quote,unquote,urlsplit

def build(root,repo,title,render,document,slug):
    d=json.loads((root/'design-register.json').read_text(encoding='utf-8'))
    audit=json.loads((root/'boom-role-review.json').read_text(encoding='utf-8'))
    review=json.loads((root/'reduced-catalogue-review.json').read_text(encoding='utf-8'))
    reports=[repo/s['path'] for s in d['source_reports']]
    definitions=[]
    for p in reports:
        definitions.append(dict(re.findall(r'^\[([^\]]+)\]:\s*(\S+)\s*$',p.read_text(encoding='utf-8'),re.M)))
    def refs(text,defs):
        text=re.sub(r'\[([^\]]+)\]\[([^\]]+)\]',lambda m:'['+m[1]+']('+defs[m[2]]+')',text)
        return re.sub(r'\[([^\]]+)\](?!\()',lambda m:'['+m[1]+']('+defs[m[1]]+')' if m[1] in defs else m[0],text)
    def offer_link(ident,prefix=''):
        o=next(o for o in d['opportunities'] if o['id']==ident)
        return '['+ident+']('+prefix+'#'+slug(ident+'. '+o['title'])+')'
    def join(parts):return re.sub(r'(?<=\|)\n\n(?=\|)','\n','\n\n'.join(parts))
    focused=['## Focused solo offers',
        'These are alternative task-level products for one coherent practice. They are proposed adaptations of Boom functions, not 31 verified Boom contractors or 31 grant entitlements. The small figures below are illustrative incremental equipment/sample ceilings using an existing computer, phone, tools and skills. They exclude registration, social contributions, insurance, qualifications, travel, operating costs and living costs. Client-funded assets must be genuinely available. They are not full startup budgets or supplier quotes.',
        '| Offer | First paid output | Extra equipment/sample ceiling before a first order | Client or partner resources |',
        '|---|---|---:|---|']
    for o in d['opportunities']:
        focused.append('| '+offer_link(o['id'])+' — '+o['title']+' | '+o['first_paid_output']+' | EUR '+str(o['extra_equipment_before_first_order_ceiling_eur'])+' | '+o['asset_access']+' |')
    for o in d['opportunities']:
        focused+=['### '+o['id']+'. '+o['title'],
            '**First paid output:** '+o['first_paid_output']+'.',
            '**Asset access:** '+o['asset_access']+'.',
            '**Original Boom role connections reviewed:** '+', '.join(o['boom_role_ids'])+'. Evidence status and exact scope translation are in the full role review.',
            '**Candidate route for the new service:** '+o['funding_classification']+'. '+o['classification_note'],
            '**Exact anchors in the reduced catalogue:**']
        for ident,route in o['exact_source_routes'].items():focused.append('- **'+ident+'**: '+refs(route,definitions[1]))
    focused_md=join(focused)
    (root/'focus-opportunities.md').write_text('# Small Starts, Useful Work — Focused Offers\n\n'+focused_md+'\n',encoding='utf-8')
    role_parts=['## Complete review of the 222 Boom roles',
        'Every role from BOOM-001 is present once. D means the original activity/facility is documented; I means the original supporting role is inferred. Neither label proves a separate paid contract. The original evidence qualifier is retained. A supporting slice is a proposed small contribution to a larger operation, not the original infrastructure business. A client/partner link identifies a surrounding customer or supplier; a specialist variant requires prior competence and relevant authorisation. Not selected is an editorial scope decision, not proof that a profession cannot be a business.',
        '**Review counts:** '+', '.join(k.replace('_',' ')+': '+str(v) for k,v in audit['dispositions'].items())+'.']
    labels={k:k.replace('_',' ') for k in audit['dispositions']}
    for category in 'ABCDEFGHIJKLM':
        role_parts+=['### Area '+category,
            '| Original role | Evidence as recorded | Review decision | Solo contribution / scope | Related offers |',
            '|---|---|---|---|---|']
        for r in audit['roles']:
            if not r['id'].startswith(category):continue
            links=', '.join(offer_link(i) for i in r['related_offers']) or '—'
            role_parts.append('| **'+r['id']+' — '+r['name']+'**. '+r['original_function']+' | '+refs(r['original_evidence'],definitions[0])+' | '+labels[r['disposition']]+' | '+r['solo_translation']+' | '+links+' |')
    role_md=join(role_parts)
    standalone=re.sub(r'\]\(#(s\d{2}-[^)]+)\)',r'](reference-companion.html#\1)',role_md)
    (root/'boom-role-review.md').write_text('# Complete Boom-to-Solo Review\n\n'+standalone+'\n',encoding='utf-8')
    old_parts=['## Review of all 40 reduced-catalogue cards',
        'The earlier business models were re-evaluated for a solo, low-capital practice. Links identify scoped service adaptations, not retained ownership of the earlier assets or premises. Capital-heavy and clinical operations are not carried into the listening shortlist.',
        '| Original card | Related focused offers | Revised treatment |','|---|---|---|']
    for c in review['cards']:
        links=', '.join(offer_link(i) for i in c['related_solo_offers']) or 'Client/partner or outside this core'
        old_parts.append('| '+c['id']+' — '+c['title']+' | '+links+' | '+c['disposition']+' |')
    old_md=join(old_parts)
    (root/'reduced-catalogue-review.md').write_text('# Reduced Catalogue — Solo Scope Review\n\n'+re.sub(r'\]\(#(s\d{2}-[^)]+)\)',r'](reference-companion.html#\1)',old_md)+'\n',encoding='utf-8')
    legal='''## Legal checks for the focused scope

Checked 16 November 2026 against the [official 2026 LEADER Order](https://www.juntadeandalucia.es/boja/2026/29/1): Article 5.2(c) minimum aid, Article 6 complete operations and timing, Article 7 applicant categories, and Annex I types 2.6 and 2.7. The reduced source report below contains detailed PDF locators for its funding account. Very small equipment costs do not automatically fit reimbursement aid; the new self-employment plan requires its exact applicant and operation conditions. No personal eligibility or available balance is established.

Electrical scope was also checked against [Real Decreto 842/2002, consolidated REBT](https://www.boe.es/eli/es/rd/2002/08/02/842/con), Article 18 and ITC-BT-03/04. The BOE page identifies its latest consolidation as 3 September 2025. Technical documentation, authorised installation and certification responsibilities matter even for small systems. The starter offers distinguish analysis/creative work from regulated execution and sign-off; project-specific professional assessment remains necessary.

The [official AL20 page](https://www.juntadeandalucia.es/organismos/agriculturapescaaguaydesarrollorural/areas/desarrollo-rural/tramitacion-ayudas-dr-2023-2027/paginas/ayudas-leader-intervencion-7119-2-promotores-al-al20.html) links the strategy and local annexes. The final listening chapter collects funding conditions, qualifications, excluded startup models and unresolved checks. The two complete stored source reports follow for audit; their broader opportunities are background rather than additional startup recommendations in this edition.
'''
    parts=['# Small Starts, Useful Work — Focused Offers and Full Source Review',
        'Solo Business Ideas from Boom Festival to Almería. Focused revision, 16 November 2026.',
        '[EPUB](al20-funding-opportunities-v2.epub) · [Listening HTML](listening.html) · [Edition notes](edition-notes.md)',
        focused_md,role_md,old_md,legal]
    for report,defs in zip(reports,definitions):
        md=report.read_text(encoding='utf-8')
        md=re.sub(r'^\[[^\]]+\]:\s*\S+\s*$','',md,flags=re.M)
        md=refs(md,defs)
        def adjust(m):
            url=m[2]
            if urlsplit(url).scheme or url.startswith('#'):return m[0]
            target=(report.parent/unquote(url)).resolve();assert target.is_file(),target
            return '['+m[1]+']('+quote(Path(os.path.relpath(target,root)).as_posix(),safe='/#:')+')'
        md=re.sub(r'\[([^\]]+)\]\(([^\s)]+)\)',adjust,md)
        md=re.sub(r'^(#{1,5}) ',r'#\1 ',md,flags=re.M)
        link=quote(Path(os.path.relpath(report,root)).as_posix(),safe='/')
        parts+=['[Library original: '+report.name+']('+link+')',md.strip()]
    combined='\n\n'.join(parts)+'\n'
    (root/'reference-companion.md').write_text(combined,encoding='utf-8')
    markup=render(combined)
    heads=re.findall(r'<h2 id="([^"]+)">(.+?)</h2>',markup)
    nav='<nav aria-label="Reference sections"><h2>Contents</h2><ol>'+''.join('<li><a href="#'+ident+'">'+label+'</a></li>' for ident,label in heads)+'</ol></nav>'
    pos=markup.find('</h1>')+5
    markup=markup[:pos]+nav+markup[pos:]
    (root/'reference-companion.html').write_text(document(title+' — References',markup,body_class='companion'),encoding='utf-8')
    return [{'path':p.relative_to(repo).as_posix(),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in reports]

"""Build the dated listening publication using Python's standard library only.

Run from this edition directory. Sources and accepted knowledge are read-only inputs.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[3]
TITLE = 'Boom Festival and Rural Enterprise'
SUBTITLE = 'A listening guide to services, suppliers and AL20 opportunities'
EDITOR = 'Algarroba Knowledge Project · prepared with OpenAI Codex'
DATE = '2026-11-16'
UID = 'urn:uuid:' + str(uuid.uuid5(uuid.NAMESPACE_URL, 'algarroba:boom-festival:' + DATE))
CSS = '''
:root { color-scheme: light dark; --paper:#faf8f2; --ink:#252a28; --muted:#586861;
 --line:#d8dfd8; --accent:#285949; --blue:#365f85; }
html { background:var(--paper); color:var(--ink); }
body { margin:0 auto; padding:2.5rem 1.25rem 5rem; max-width:46rem;
 font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
 font-size:1.05rem; line-height:1.72; overflow-wrap:break-word; }
h1,h2,h3 { line-height:1.25; font-weight:650; color:var(--accent); }
h1 { font-size:2rem; margin:0 0 1.4rem; } h2 { font-size:1.4rem; margin:2.4rem 0 1rem; }
h3 { font-size:1.13rem; margin:1.8rem 0 .8rem; }
p { margin:0 0 1.1rem; } a { color:var(--blue); text-underline-offset:.16em; }
nav { border-block:1px solid var(--line); padding:1rem 0; margin:2rem 0 3rem; }
nav ol { padding-left:1.5rem; } nav li { margin:.65rem 0; }
section.chapter { margin-top:4rem; padding-top:1.5rem; border-top:1px solid var(--line); }
.subtitle { font-size:1.3rem; color:var(--muted); } .edition { color:var(--muted); }
.titlepage { padding:3rem 0; } .table-scroll { overflow-x:auto; margin:1.5rem 0; }
table { border-collapse:collapse; width:100%; font-size:.94rem; line-height:1.5; }
th,td { padding:.75rem; border:1px solid var(--line); vertical-align:top; text-align:left; }
th { background:#e8eeea; color:#243f34; } code { font-size:.9em; overflow-wrap:anywhere; }
li { margin:.5rem 0; } .companion { max-width:76rem; }
@media(max-width:600px) { body{padding:1.4rem 1rem 3rem;font-size:1rem;}
 h1{font-size:1.65rem;} h2{font-size:1.28rem;} th,td{min-width:10rem;padding:.6rem;} }
@media(prefers-color-scheme:dark) { :root{--paper:#202724;--ink:#eceee8;--muted:#b5c5bd;
 --line:#47574e;--accent:#b5d1c1;--blue:#a8c7e8;} th{background:#304237;color:#e1eee5;} }
@media print { body{max-width:none;font-size:11pt;} nav{break-after:page;}
 section.chapter{break-before:page;} a{color:inherit;} .table-scroll{overflow:visible;} }
'''
EPUB_CSS = '''
body { font-family:serif; line-height:1.6; margin:0 5%; }
h1,h2 { font-family:sans-serif; line-height:1.25; font-weight:bold; }
h1 { font-size:1.6em; margin:1.5em 0 1em; }
h2 { font-size:1.2em; margin:1.8em 0 .8em; }
p { margin:0 0 1em; text-indent:0; }
nav ol { padding-left:1.5em; } nav li { margin:.6em 0; }
'''

def slug(text):
    value = unicodedata.normalize('NFKD', text).encode('ascii','ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', value).strip('-') or 'section'

def inline(text):
    # Escape all source text first. Only these deliberate Markdown constructs become markup.
    value = html.escape(text, quote=False)
    value = re.sub(r'\[([^\]]+)\]\(([^\s)]+)\)', lambda m:
                   '<a href="'+html.escape(html.unescape(m[2]),quote=True)+'">'+m[1]+'</a>', value)
    value = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', value)
    return re.sub(r'`([^`]+)`', r'<code>\1</code>', value)

def render(md):
    lines = md.splitlines(); out=[]; i=0; counts={}
    while i < len(lines):
        line=lines[i].strip()
        if not line: i+=1; continue
        heading=re.match(r'^(#{1,6}) (.+)$',line)
        if heading:
            level=len(heading[1]); ident=slug(heading[2]); counts[ident]=counts.get(ident,0)+1
            if counts[ident]>1: ident+='-'+str(counts[ident])
            out.append(f'<h{level} id="{ident}">{inline(heading[2])}</h{level}>'); i+=1; continue
        if line.startswith('|'):
            rows=[]
            while i<len(lines) and lines[i].strip().startswith('|'):
                cells=[x.strip() for x in lines[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r':?-+:?',x) for x in cells): rows.append(cells)
                i+=1
            width=len(rows[0]); assert all(len(r)==width for r in rows), rows
            table='<div class="table-scroll" role="region" aria-label="Reference table" tabindex="0"><table><thead><tr>'
            table+=''.join('<th scope="col">'+inline(c)+'</th>' for c in rows[0])+'</tr></thead><tbody>'
            table+=''.join('<tr>'+''.join('<td>'+inline(c)+'</td>' for c in row)+'</tr>' for row in rows[1:])
            out.append(table+'</tbody></table></div>'); continue
        if re.match(r'^(?:- |\d+\. )',line):
            ordered=bool(re.match(r'^\d+\. ',line)); tag='ol' if ordered else 'ul'; items=[]
            pattern=r'^\d+\. ' if ordered else r'^- '
            while i<len(lines) and re.match(pattern,lines[i].strip()):
                items.append(re.sub(pattern,'',lines[i].strip())); i+=1
            out.append('<'+tag+'>'+''.join('<li>'+inline(x)+'</li>' for x in items)+'</'+tag+'>'); continue
        para=[line]; i+=1
        while i<len(lines) and lines[i].strip(): para.append(lines[i].strip()); i+=1
        out.append('<p>'+inline(' '.join(para))+'</p>')
    return '\n'.join(out)

def document(title, body, css_href=None, epub=False, body_class=''):
    namespace=' xmlns="http://www.w3.org/1999/xhtml"'
    if epub: namespace+=' xmlns:epub="http://www.idpf.org/2007/ops"'
    style='<link rel="stylesheet" href="'+css_href+'" />' if css_href else '<style>'+CSS+'</style>'
    return ('<?xml version="1.0" encoding="utf-8"?>\n' if epub else '<!doctype html>\n') + \
        f'<html{namespace} lang="en" xml:lang="en"><head><meta charset="utf-8" />'+ \
        '<meta name="viewport" content="width=device-width, initial-scale=1" />'+ \
        '<title>'+html.escape(title)+'</title>'+style+'</head><body class="'+body_class+'">'+body+'</body></html>'

def text_nodes(markup):
    root=ET.fromstring(markup)
    return [''.join(e.itertext()) for e in root.iter() if e.tag.split('}')[-1] in ('h1','h2','h3','p')]

def plain(md):
    return '\n\n'.join(re.sub(r'^#{1,6} ','',p.strip()) for p in md.split('\n\n') if p.strip())


def companion():
    import os
    reports=sorted((REPO/'doc_library'/'Boom Festival').glob('BOOM-*.md'))
    assert len(reports)==2
    parts=['# Boom Festival and Rural Enterprise — Reference Companion\n\nEdition: 16 November 2026. This companion preserves the complete two research reports, including all evidence labels, exact EDLL and rule citations, tables, source URLs and caveats. It is separate from the listening EPUB. The library originals remain authoritative for this edition.\n\n[Listening HTML](listening.html) · [EPUB](boom-festival-al20.epub) · [Edition notes](edition-notes.md)']
    source_hashes=[]
    for report in reports:
        md=report.read_text(encoding='utf-8')
        definitions=dict(re.findall(r'^\[([^\]]+)\]:\s*(\S+)\s*$',md,re.M))
        md=re.sub(r'^\[[^\]]+\]:\s*\S+\s*$','',md,flags=re.M)
        md=re.sub(r'\[([^\]]+)\]\[([^\]]+)\]',lambda m:'['+m[1]+']('+definitions[m[2]]+')',md)
        md=re.sub(r'\[([^\]]+)\](?!\()',lambda m:'['+m[1]+']('+definitions[m[1]]+')' if m[1] in definitions else m[0],md)
        def adjust(m):
            url=m[2]
            if urlsplit(url).scheme or url.startswith('#'): return m[0]
            target=(report.parent/unquote(url)).resolve()
            assert target.is_file(),target
            return '['+m[1]+']('+quote(Path(os.path.relpath(target,ROOT)).as_posix(),safe='/#:')+')'
        md=re.sub(r'\[([^\]]+)\]\(([^\s)]+)\)',adjust,md)
        # Each original document gets a second-level title in this combined companion.
        md=re.sub(r'^(#{1,5}) ',r'#\1 ',md,flags=re.M)
        rel=quote(Path(os.path.relpath(report,ROOT)).as_posix(),safe='/')
        parts+=['\n\n[Library original: '+report.name+']('+rel+')\n\n'+md.strip()]
        source_hashes.append({'path':report.relative_to(REPO).as_posix(),'sha256':hashlib.sha256(report.read_bytes()).hexdigest()})
    combined='\n\n'.join(parts)+'\n'
    (ROOT/'reference-companion.md').write_text(combined,encoding='utf-8')
    rendered=render(combined)
    heads=re.findall(r'<h[23] id="([^"]+)">(.+?)</h[23]>',rendered)
    nav='<nav aria-label="Companion sections"><h2>Contents</h2><ol>'+''.join('<li><a href="#'+ident+'">'+label+'</a></li>' for ident,label in heads)+'</ol></nav>'
    split=rendered.find('</h1>')+5
    rendered=rendered[:split]+nav+rendered[split:]
    (ROOT/'reference-companion.html').write_text(document(TITLE+' — References',rendered,body_class='companion'),encoding='utf-8')
    return source_hashes


def build():
    paths=sorted((ROOT/'chapters').glob('*.md')); assert len(paths)==29
    texts=[p.read_text(encoding='utf-8').strip() for p in paths]
    titles=[t.splitlines()[0][2:] for t in texts]
    front=f'# {TITLE}\n\n{SUBTITLE}\n\n{EDITOR}\n\nEdition: 16 November 2026.'
    manuscript=front+'\n\n'+'\n\n'.join(texts)+'\n'
    (ROOT/'manuscript.md').write_text(manuscript,encoding='utf-8')
    (ROOT/'listening.txt').write_text(plain(manuscript)+'\n',encoding='utf-8')
    toc='<nav aria-label="Chapters"><h2>Contents</h2><ol>'+''.join('<li><a href="#chapter-'+str(i)+'">'+html.escape(t)+'</a></li>' for i,t in enumerate(titles,1))+'</ol></nav>'
    main='<header class="titlepage">'+render(front)+'</header>'+toc+'<main>'+''.join('<section class="chapter" id="chapter-'+str(i)+'">'+re.sub(r'id="([^"]+)"',lambda m:'id="ch'+str(i)+'-'+m[1]+'"',render(t))+'</section>' for i,t in enumerate(texts,1))+'</main>'
    (ROOT/'listening.html').write_text(document(TITLE,main),encoding='utf-8')
    source_hashes=companion()
    files={'OEBPS/style.css':EPUB_CSS,'OEBPS/title.xhtml':document(TITLE,render(front),'style.css',True)}
    for i,(t,md) in enumerate(zip(titles,texts),1):
        files[f'OEBPS/chapter-{i:02}.xhtml']=document(t,render(md),'style.css',True)
    nav='<nav epub:type="toc" id="toc"><h1>Contents</h1><ol><li><a href="title.xhtml">Title</a></li>'+''.join(f'<li><a href="chapter-{i:02}.xhtml">{html.escape(t)}</a></li>' for i,t in enumerate(titles,1))+'</ol></nav>'
    nav+='<nav epub:type="landmarks" aria-label="Landmarks"><h2>Landmarks</h2><ol><li><a epub:type="bodymatter" href="chapter-01.xhtml">Start reading</a></li></ol></nav>'
    files['OEBPS/nav.xhtml']=document('Contents',nav,'style.css',True)
    files['META-INF/container.xml']='<?xml version="1.0" encoding="utf-8"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/package.opf" media-type="application/oebps-package+xml" /></rootfiles></container>'
    ncx='<?xml version="1.0" encoding="utf-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="'+UID+'" /></head><docTitle><text>'+html.escape(TITLE)+'</text></docTitle><navMap>'
    for i,(name,href) in enumerate([('Title','title.xhtml')]+[(t,f'chapter-{j:02}.xhtml') for j,t in enumerate(titles,1)],1):
        ncx+=f'<navPoint id="nav-{i}" playOrder="{i}"><navLabel><text>{html.escape(name)}</text></navLabel><content src="{href}" /></navPoint>'
    files['OEBPS/toc.ncx']=ncx+'</navMap></ncx>'
    manifest='<item id="css" href="style.css" media-type="text/css" /><item id="title" href="title.xhtml" media-type="application/xhtml+xml" /><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" /><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml" />'
    manifest+=''.join(f'<item id="ch{i}" href="chapter-{i:02}.xhtml" media-type="application/xhtml+xml" />' for i in range(1,30))
    spine='<itemref idref="title" />'+''.join(f'<itemref idref="ch{i}" />' for i in range(1,30))
    modified=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    metadata='<dc:identifier id="book-id">'+UID+'</dc:identifier><dc:title>'+html.escape(TITLE)+'</dc:title><dc:language>en</dc:language><dc:creator>'+html.escape(EDITOR)+'</dc:creator><dc:date>'+DATE+'</dc:date><dc:description>'+html.escape(SUBTITLE)+'</dc:description><meta property="dcterms:modified">'+modified+'</meta>'
    files['OEBPS/package.opf']='<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id" xml:lang="en"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'+metadata+'</metadata><manifest>'+manifest+'</manifest><spine toc="ncx">'+spine+'</spine></package>'
    with zipfile.ZipFile(ROOT/'boom-festival-al20.epub','w') as z:
        z.writestr('mimetype','application/epub+zip',compress_type=zipfile.ZIP_STORED)
        for name,content in files.items(): z.writestr(name,content.encode('utf-8'),compress_type=zipfile.ZIP_DEFLATED)
    report=validate(texts,front)
    words=len(re.findall(r"\b[\w]+(?:[’'-][\w]+)*\b",manuscript))
    coverage=json.loads((ROOT/'coverage.json').read_text(encoding='utf-8'))
    assert len(set(coverage['roles']))==222 and len(set(coverage['opportunities']))==40
    assert not re.search(r'https?://|\[B\d|\b[OP]\d{2}\b|NPL\d|NPNL\d|\|---|TODO',manuscript)
    report.update(chapters=29,roles=222,commercial_opportunities=35,public_nonprofit_opportunities=5,
        word_count_including_title=words,estimated_minutes_at_145_wpm=round(words/145,1),
        epub_bytes=(ROOT/'boom-festival-al20.epub').stat().st_size,source_reports=source_hashes,
        epubcheck='Not run: Java/EPUBCheck unavailable',elevenreader_import='Not performed',audio_generation='Not performed; text EPUB for reader narration')
    (ROOT/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='source_reports'},indent=2))


def validate(texts,front):
    import posixpath
    with zipfile.ZipFile(ROOT/'boom-festival-al20.epub') as z:
        assert z.testzip() is None
        assert z.infolist()[0].filename=='mimetype' and z.infolist()[0].compress_type==zipfile.ZIP_STORED
        assert z.read('mimetype')==b'application/epub+zip'
        names=z.namelist(); assert len(names)==len(set(names))
        xmls={n:ET.fromstring(z.read(n)) for n in names if n.endswith(('.xml','.xhtml','.opf','.ncx'))}
        ids={}
        for name,root in xmls.items():
            values=[e.get('id') for e in root.iter() if e.get('id')]
            assert len(values)==len(set(values)),name
            ids[name]=set(values)
        links=0
        for name,root in xmls.items():
            for e in root.iter():
                for attr in ('href','src','full-path'):
                    value=e.get(attr)
                    if not value: continue
                    part=urlsplit(value); assert not part.scheme
                    target=unquote(part.path)
                    target=target if attr=='full-path' else posixpath.normpath(posixpath.join(posixpath.dirname(name),target)) if target else name
                    assert target in names,(name,target)
                    if part.fragment: assert part.fragment in ids.get(target,set())
                    links+=1
        opf=xmls['OEBPS/package.opf']; ns={'o':'http://www.idpf.org/2007/opf'}
        manifest={e.get('id'):e for e in opf.findall('o:manifest/o:item',ns)}
        spine=opf.findall('o:spine/o:itemref',ns)
        assert len(spine)==30
        assert [e.get('idref') for e in spine]==['title']+[f'ch{i}' for i in range(1,30)]
        assert manifest['nav'].get('properties')=='nav'
        assert len(xmls['OEBPS/nav.xhtml'].findall('.//{http://www.w3.org/1999/xhtml}nav[@id="toc"]/{http://www.w3.org/1999/xhtml}ol/{http://www.w3.org/1999/xhtml}li'))==30
        expected=text_nodes(document('Front',render(front),epub=True))
        actual=text_nodes(z.read('OEBPS/title.xhtml').decode('utf-8'))
        assert actual==expected
        for i,md in enumerate(texts,1):
            actual+=text_nodes(z.read(f'OEBPS/chapter-{i:02}.xhtml').decode('utf-8'))
            expected+=text_nodes(document('Chapter',render(md),epub=True))
        assert actual==expected
    listening=ET.fromstring((ROOT/'listening.html').read_text(encoding='utf-8').replace('<!doctype html>',''))
    nsx='{http://www.w3.org/1999/xhtml}'
    htmltext=[]
    for parent in [listening.find('.//'+nsx+'header'),listening.find('.//'+nsx+'main')]:
        htmltext += [''.join(e.itertext()) for e in parent.iter() if e.tag in [nsx+x for x in ('h1','h2','h3','p')]]
    assert htmltext==expected
    return {'zip_crc':'pass','mimetype_first_uncompressed':'pass','xml_documents':len(xmls),'internal_epub_links_checked':links,'spine_and_navigation':'pass','epub_html_manuscript_text_parity':'pass','coverage':'pass'}


if __name__=='__main__': build()

"""Create a complete spoken adaptation; keep exact citations in the companion."""
from pathlib import Path
import json, re

ROOT=Path(__file__).resolve().parent
REPO=ROOT.parents[3]
LIB=REPO/'doc_library'/'Boom Festival'
TAXONOMY=LIB/'BOOM-001 - Boom Festival - Business and Supplier Taxonomy - 2026-11-16.md'
OPPORTUNITIES=LIB/'BOOM-002 - AL20 - Boom Inspired Opportunity Catalogue - 2026-11-16.md'

def clean(text):
    text=re.sub(r'\*\*(?:Rules|EDLL|Call PDF)\s+pp?\.[^*]+\*\*','',text)
    text=re.sub(r'\[([^\]]+)\]\[[^\]]+\]',r'\1',text)
    text=re.sub(r'\[([^\]]+)\]\([^\n)]+\)',r'\1',text)
    text=re.sub(r'\[[A-Z][A-Z0-9]{0,8}\]','',text)
    text=text.replace('**','').replace('`','')
    text=re.sub(r'\b(?:on\s+)?pp?\.\s*\d+(?:[-–]\d+)?','',text)
    text=re.sub(r'\((?:arts?\.|pp?\.)[^)]*\)','',text)
    text=re.sub(r'\b(?:EDLL\s+)?pp?\.\s*\d+(?:\s*[-–]\s*\d+)?(?:,\s*(?:item\s*)?\d+)?','',text)
    text=re.sub(r'\b(?:Companion\s+)?[A-M]\d{2}(?:\s*[-–/]\s*[A-M]?\d{2})*(?:\s*[:;,])?','',text)
    text=re.sub(r'\bNPL\d+(?:/\d+)*','the relevant local priorities',text)
    text=re.sub(r'\bNPNL(\d+)\b',r'non-LEADER need \1',text)
    text=re.sub(r'\bOE\d+(?:\.\d+)?\b','the relevant specific goal',text)
    text=re.sub(r'\bOG\d+\b','the general goal',text)
    text=re.sub(r'\bL1\.11\b','Line one, type one point eleven',text)
    text=re.sub(r'\bL([1-5])\.(\d+)\b',lambda m:'Line '+['','one','two','three','four','five'][int(m[1])]+', type '+['','one','two','three','four','five'][int(m[1])]+' point '+m[2],text)
    text=re.sub(r'\bL([1-5])\b',lambda m:'Line '+['','one','two','three','four','five'][int(m[1])],text)
    text=re.sub(r'\bAL20\b','A L twenty',text)
    text=re.sub(r'\bEDLL\b','local development strategy',text)
    text=re.sub(r'\bGDR\b','local rural development group',text)
    text=re.sub(r'\bLEADER\b','Leader',text)
    expansions={'BESS':'battery energy storage','PV':'photovoltaic','PA':'public-address',
                'CNC':'computer-controlled cutting','AV':'audio and visual', 'SME':'small or medium-sized enterprise',
                'SMEs':'small and medium-sized enterprises','RETA':'self-employment social security',
                'CNAE':'Spanish economic activity classification','SMI':'Spanish minimum wage','DIY':'do-it-yourself',
                'DJ':'D J','DJs':'D Js','VJ':'visual-performance','IT':'information technology',
                'ROC':'Regenerative Organic Certified'}
    for key,value in expansions.items(): text=re.sub(r'\b'+key+r'\b',value,text)
    numbers={'1.7':'one point seven','1.8':'one point eight','1.9':'one point nine','1.10':'one point ten',
             '1.11':'one point eleven','2.6':'two point six','2.7':'two point seven','3.1':'three point one',
             '3.3':'three point three','3.4':'three point four','3.5':'three point five','3.6':'three point six'}
    for key,value in sorted(numbers.items(),key=lambda x:-len(x[0])):
        text=re.sub(r'(?<![\d.])'+re.escape(key)+r'(?!\d|\.\d)',value,text)
    text=re.sub(r'\bEUR (\d(?:[\d,]*\d)?)',r'\1 euros',text)
    text=re.sub(r'(\d+)%',r'\1 percent',text)
    text=text.replace('60/100','60 out of 100').replace('24/7','twenty-four hours a day')
    text=text.replace('and/or','and or').replace('nonagriculture','non-agriculture')
    text=text.replace('an small or medium-sized enterprise','a small or medium-sized enterprise')
    text=text.replace('O02/F','the agricultural-service route').replace('O14/F','the agricultural-processing route')
    text=re.sub(r'(?<=\w)/(?=\w)',' or ',text)
    text=re.sub(r'\bRules art\.[^.]+\.[^.]+\([^)]*\)(?:\(\d+\))?,?\s*','',text)
    text=re.sub(r'\bart\.\s*\d+(?:\.\d+)*(?:\([^)]*\))*','the applicable rules',text)
    text=re.sub(r'\(\s*\)','',text)
    text=re.sub(r'\s+',' ',text).strip()
    text=re.sub(r'\s+([,.;:])',r'\1',text)
    text=re.sub(r'\.\s*\.','.',text)
    return text.strip(' ;,')

def section(text,start,end):
    return text.split(start,1)[1].split(end,1)[0].strip()

def paragraphs_from_source(md):
    result=[]
    for block in md.split('\n\n'):
        if not block.strip() or block.startswith('#'): continue
        if block.startswith('|'): raise ValueError('A table requires an authored spoken adaptation')
        lines=block.splitlines()
        if all(re.match(r'^(?:- |\d+\. )',line) for line in lines if line.strip()):
            for line in lines:
                line=re.sub(r'^(?:- |\d+\. )','',line)
                # Bibliographic rule labels are retained only in the companion.
                line=re.sub(r'\s*\[R\].*$','',line)
                result.append(clean(line))
        else: result.append(clean(block))
    return '\n\n'.join(p for p in result if p)

VERBS={'organises':'organise','coordinates':'coordinate','arranges':'arrange','recruits':'recruit',
       'collects':'collect','lays':'lay','sets':'set','checks':'check','designs':'design','calculates':'calculate',
       'fabricates':'fabricate','builds':'build','uses':'use','provides':'provide','supplies':'supply',
       'installs':'install','produces':'produce','maintains':'maintain','creates':'create','secures':'secure',
       'makes':'make','constructs':'construct','protects':'protect','stores':'store','lifts':'lift',
       'removes':'remove','selects':'select','sell':'sell','sells':'sell','manufactures':'manufacture',
       'displays':'display','powers':'power','moves':'move','prepares':'prepare','offers':'offer',
       'feeds':'feed','keeps':'keep','consolidates':'consolidate','evaluates':'evaluate','cleans':'clean',
       'matches':'match','deploys':'deploy','measures':'measure','samples':'sample','operates':'operate',
       'handles':'handle','reuses':'reuse','converts':'convert','salvages':'salvage','plans':'plan',
       'propagates':'propagate','establishes':'establish','diagnoses':'diagnose','manages':'manage',
       'tracks':'track','reduces':'reduce','mixes':'mix','plays':'play','supports':'support','delivers':'deliver',
       'contracts':'contract','integrates':'integrate','teaches':'teach','carries':'carry','directs':'direct',
       'assists':'assist','accommodates':'accommodate','safekeeps':'safekeep','adapts':'adapt','trains':'train',
       'controls':'control','transfers':'transfer','monitors':'monitor','issues':'issue','validates':'validate',
       'processes':'process','returns':'return','connects':'connect','documents':'document','publishes':'publish',
       'receives':'receive','translates':'translate','records':'record','assesses':'assess',
       'assembles':'assemble','defines':'define','sorts':'sort','preserves':'preserve',
       'allocates':'allocate','retails':'retail','identifies':'identify','distributes':'distribute',
       'communicates':'communicate','buffers':'buffer','treats':'treat','tunes':'tune',
       'performs':'perform','schedules':'schedule','presents':'present','transports':'transport',
       'programmes':'programme','repairs':'repair','retrieves':'retrieve','reunites':'reunite',
       'links':'link','analyses':'analyse','reconciles':'reconcile'}

def gerund(base):
    if base in ('set','plan','run','cut','put'): return base+base[-1]+'ing'
    if base.endswith('e') and not base.endswith('ee'): return base[:-1]+'ing'
    return base+'ing'

def function_sentence(role,description,status,index):
    role=clean(role)
    description=clean(description).rstrip('.')
    first=re.match(r'\w+',description)[0].lower()
    action=description[:1].lower()+description[1:]
    if first in VERBS and not description.startswith(('Contracts, permissions','Contracts, timesheets')):
        action=re.sub(r'(^|,\s+|\band\s+|\bor\s+)([A-Za-z]+)',lambda m:m[1]+(gerund(VERBS[m[2].lower()]) if m[2].lower() in VERBS else m[2]),action)
    if status=='I':
        templates=[f'A plausible supporting business is {role[:1].lower()+role[1:]}. Its work could include {action}.',
                   f'{role} could be another service, with work including {action}.']
    else:
        templates=[f'One documented area is {role[:1].lower()+role[1:]}. The work includes {action}.',
                   f'Another documented function is {role[:1].lower()+role[1:]}, with work including {action}.',
                   f'The evidence also establishes {role[:1].lower()+role[1:]}. This function includes {action}.']
    return templates[index%len(templates)]

CATEGORY_INTROS={
'A':('Organisation and the people behind the event',
     'Before any stage is built, the event needs an organisation that can make decisions, raise revenue and coordinate people. For an independent rural business, these functions also show why the person selling a technical service must understand procurement, scheduling and customer responsibility.'),
'B':('Land, stages, stalls and the construction chain',
     'A stage is the visible end of a chain of work. Design connects to engineering, engineering to fabrication, and fabrication to lifting, assembly and inspection. Much of the opportunity sits in ordinary trades and reliable maintenance. A small rural workshop does not need to build a huge dance pavilion to use the same skills.'),
'C':('Clothing, crafts and the infrastructure of a market',
     'A market includes the people who make and sell products, and the people who create a workable place to trade. The clothes and jewellery are the visible products. Counters, awnings, power, stock handling and online fulfilment create other business functions. Their separation here helps reveal complementary services without assuming each needs its own company.'),
'D':('Food, drinks and the work behind a meal',
     'Food service extends from growing or manufacturing ingredients through storage, transport and preparation to hygiene and waste handling. It is useful to distinguish the restaurant, the supplier and the equipment business. Each earns money differently and has different operating requirements.'),
'E':('Power, batteries and electrical services',
     'The attractive idea is to replace noisy generator use with a better energy service. A viable service starts with loads and operating hours, then considers storage, charging, distribution, transport and maintenance. Boom documents a hybrid battery pilot. It does not demonstrate that all combustion generation disappeared.'),
'F':('Water, toilets, showers and treatment',
     'Water services have a complete chain. Supply must connect to distribution, use, collection, treatment and a lawful final destination. A dry toilet changes that chain; it does not remove the need to manage it. The distinction between a documented installation and an inferred specialist contractor is especially important in this chapter.'),
'G':('Cleaning, circular materials, gardens and land care',
     'Circular systems depend on practical handling, separation, storage and maintenance. Gardens and planting create related land-based functions, some present throughout the year. The existence of a regeneration project does not establish every specialist survey, plant nursery or ecological service as a separate purchase.'),
'H':('Sound, light and technical production',
     'Good sound and visual production depend on design, equipment, installation and skilled operation. The named sound suppliers establish some of this chain. Other technical roles are sensible inferences. The useful rural question is what scale local clients actually need and can afford.'),
'I':('Artists, learning, wellbeing and families',
     'The cultural programme brings together artists, teachers, performers and facilitators. Their work creates further needs for exhibition production, storage and coordination. Some activities are commercial services; others may be collective or voluntary contributions. None of these descriptions is a claim about clinical effectiveness.'),
'J':('Transport, freight, parking and repairs',
     'People, materials and equipment must arrive at the right time and place. Passenger transport, specialist access, road freight and small repairs are different services. Their economics often depend on route density, timing and return journeys rather than on the size of the event alone.'),
'K':('Camping, accommodation and visitor services',
     'Accommodation is more than a tent. It includes booking, reception, equipment handling, accessibility and ongoing maintenance. Some services are advertised directly by Boom. Other surrounding hospitality functions are possible economic effects whose exact contracts were not verified.'),
'L':('Safety, medical care and public services',
     'A large gathering brings together commercial services, nonprofit care and statutory public responsibilities. These should not be collapsed into one supplier category. Portuguese authorisation for a specific activity, particularly drug checking, does not become permission to operate the same service in Spain.'),
'M':('Tickets, payments, software and communications',
     'Digital tools connect public information, transactions, appointments and crew coordination. The existence of an app does not reveal every company or device behind it. The privacy disclosures identify several service providers, while the visitor guide explicitly says there is no public Wi-Fi offer.'),
}

# The route prose explains the actual proposed activity. Precise codes and locators stay in BOOM-002.
ROUTES={
1:'This addresses water-cycle management and construction-service needs. A non-agricultural service could be assessed under Line two, through the business investment route or, for a qualifying new self-employed founder, the business-plan route. Proximity services are the main goal; a technical green-economy goal can also be relevant.',
2:'This addresses sustainable agriculture, water efficiency and soil-related needs. A business primarily serving farmers belongs for assessment in Line one, under the agricultural and forestry service category. An owner buying equipment for their own agricultural holding may instead need the holding-investment category.',
3:'This adapts the strategy’s explicit water, sanitation and construction-service needs. A private non-agricultural operation could be assessed under Line two’s business investment or eligible new self-employment route. A public service installation has different applicants and belongs in the public-interest discussion later.',
4:'This is a proposed solution within the strategy’s renewable-energy, bioeconomy and climate priorities. Line two’s green-economy goal supplies the strategic connection. Business investment and eligible new self-employment are candidate routes, but the exact energy-business classification must be resolved.',
5:'The strategy explicitly names electrical work among construction-related trades. A resident-serving installation and maintenance company could be assessed under Line two’s proximity-service goal, using the business investment route or the conditional new self-employment route.',
6:'The strategy explicitly names carpentry. Local manufacturing and circular reuse provide further connections. Line two’s proximity-service or green, industrial and creative goals can be relevant. Business investment and eligible new self-employment are the candidate routes.',
7:'Masonry, construction services, rural heritage and accessible attractive settlements provide the explicit strategy anchors. A private contractor would generally be assessed under Line two. A qualifying public heritage project can be a customer, but follows its own Line three route.',
8:'Circular economy and nonfood industry are explicit priorities. A repair, recovery and rental company could be assessed under Line two’s green-economy goal, through business investment or eligible new self-employment.',
9:'Circular economy, bioeconomy and basic waste services provide the strategy connection. A private waste-related service could be assessed under Line two. Public service improvements may instead require a competent public or nonprofit applicant under Line three.',
10:'Circular economy, bioeconomy and soil improvement provide the explicit needs. Line two’s green-economy route is plausible for a non-agricultural business. Agricultural or forestry production and support activities require separate Line one classification.',
11:'Sustainable production, rural natural heritage, soil recovery and bioeconomy support this adaptation. The activity must be classified carefully: own agricultural or forestry nursery production, sector supply and ordinary landscaping retail are different operations. Line one is relevant for qualifying production or sector services; a genuinely non-agricultural business may belong in Line two.',
12:'Rural heritage, soil recovery and climate action are explicit needs. A qualifying forestry-service company investment may fall under Line one. A genuinely non-agricultural technical company may be assessed under Line two. A nonproductive heritage-restoration project instead belongs in Line three. These are separate possibilities, not interchangeable labels.',
13:'Regenerative agriculture and food sovereignty are explicit priorities. This is a primary-production proposal, generally assessed under Line one’s agricultural holding category. It is not a generic non-agricultural self-employment grant.',
14:'Agrifood promotion and industry are explicit strategy needs. A qualifying agricultural processing or marketing business belongs for assessment in Line one’s processing and commercialisation category. Forestry products have their corresponding separate category.',
15:'The strategy expressly identifies agricultural logistics and auxiliary services as an innovation aspect under qualified geographic conditions. A business primarily supporting agricultural customers may be assessed under Line one’s service-company route. This is a rural adaptation of the logistics functions, not an assertion that Boom operates a farm-logistics company.',
16:'Local retail, mobile access and food sovereignty provide the strategy connection. A resident-serving mixed-goods shop or mobile service may be assessed under Line two’s proximity-service goal, through business investment or eligible new self-employment. Exclusively agricultural-product trade has a different boundary.',
17:'The strategy explicitly seeks hospitality serving residents, alongside cultural and tourism services. Line two’s proximity-service or tourism goals can apply. Business investment and eligible new self-employment are the candidate routes.',
18:'Resident-serving hospitality and cultural leisure provide the explicit connection. A commercial cafe could be assessed under Line two’s proximity-service goal, with tourism as an additional goal where justified. The candidate routes are business investment and eligible new self-employment.',
19:'The strategy explicitly calls for mobile and multiservice access in small municipalities, other proximity services and construction trades. Line two’s proximity-service routes are candidates. The specific mobile-service innovation condition requires reliable provision in municipalities at risk of depopulation.',
20:'The explicit strategy categories are nonfood industry, local commerce and locally developed e-commerce. Clothing and jewellery are proposed products within those categories. Manufacturing and creative work can support Line two’s industrial and creative goal; local retail can support its proximity-service goal.',
21:'Creative enterprise, nonfood industry and cultural services provide the strategy connection. A private design and fabrication workshop could be assessed under Line two’s investment or eligible new self-employment route. The commissioning authority’s project is a separate operation.',
22:'Cultural services, creative enterprise and nonfood industrial services supply the explicit categories. A suitably scaled sound, lighting and projection business could be assessed under Line two. Business investment and eligible new self-employment are candidate routes.',
23:'Youth leisure, cultural services and, where appropriate, education and skills provide the explicit needs. A commercial production or learning business can be assessed under Line two. This differs from applying under a standalone training category that the local strategy has not selected.',
24:'Connectivity, attracting professionals, suitable workspaces and technology-based enterprise provide the explicit connection. Line two’s technical-enterprise goal, and sometimes its proximity-service goal, are relevant. A real local service and operation must support the chosen business-investment or self-employment route.',
25:'Locally developed e-commerce and local retail are explicit needs, with agrifood promotion relevant to some clients. A non-agricultural digital service can be assessed under Line two. A predominantly agricultural support operation may instead require Line one classification.',
26:'Rural heritage, sustainable use of protected-area resources, tourism services and cultural tourism are explicit priorities. Line two’s tourism goal and business routes are candidates. Integrated walking services and genuine tourism cooperation have particular innovation conditions.',
27:'Tourism accommodation and related visitor services are explicit needs. A lawful accommodation business could be assessed under Line two’s tourism goal, using its investment or conditional new self-employment route.',
28:'This is an adapted leisure or proximity-service proposal. Properly qualified healthcare may address the separate health-access need, but nonclinical wellbeing should not be relabelled as healthcare. Line two’s proximity or tourism business routes are the candidates.',
29:'Other proximity services, inclusive access, mobile services and tourism provide explicit categories. A repair workshop or mobile service could be assessed under Line two’s proximity-service or tourism goal, using its business routes.',
30:'Disability-related quality of life, accessible settlements and basic-service access are explicit priorities. A private adaptation or specialised visitor service could be assessed under Line two. General public-transport routes and frequency are separately identified as outside Leader’s addressable needs.',
31:'Education, family reconciliation and youth leisure are explicit priorities. A private family-service business could be assessed under Line two’s proximity-service goal. Licensed childcare is an adjacent adaptation with requirements beyond an accompanied creative workshop.',
32:'Access to health services is the main explicit need. Disability support or gender-violence services are relevant only when the proposed qualified service actually addresses them. Line two’s private-service routes are possible; a nonproductive community programme has different Line three conditions.',
33:'Coworking, professional attraction, skills and responses to depopulation are explicit needs. A commercial workspace and learning business could be assessed under Line two’s proximity-service or creative and technology goals. A genuinely nonproductive public workspace has a different route.',
34:'Water efficiency, climate action and circular economy provide the explicit strategy anchors. A non-agricultural technical consultancy can be assessed under Line two. Predominantly agricultural or forestry support may require Line one instead.',
35:'Hardware services, local retail and construction trades are explicitly named needs. A local supply, repair and tool-service business could be assessed under Line two’s proximity-service goal. A farm-input-dominant operation may require Line one’s sector-support route.',
}

MODELS={
1:'The business could survey meters, repair leaks, maintain tanks and pumps, and report consumption for rural accommodation, homes, workshops and municipal clients. It would need a service base and repeat maintenance contracts.',
2:'The business could install and calibrate equipment, detect leaks, check seasonal irrigation and maintain systems for farmers and irrigation users. Paid monitoring subscriptions would be offered only where useful.',
3:'The business could design, install or rent sanitary modules and service them for rural tourism, worksites and small events. Cleaning arrangements and lawful effluent contracts would support the package.',
4:'The business could assess loads, provide temporary distribution, hire out battery equipment and monitor hybrid systems. Customers could include rural contractors, businesses, field operations and events.',
5:'The business could provide authorised electrical work, fault response and efficient lighting for homes, village premises, tourism and temporary installations. Maintenance would provide work alongside events.',
6:'The business could repair joinery and make furniture and reusable stall or shade kits for shops, municipalities, tourism and markets. It would earn from fabrication, installation, storage and repair.',
7:'The business could undertake lawful repairs, stonework, lime- or earth-compatible works and small rural-building adaptations for owners and public clients.',
8:'The business could recover, repair, store and rent furniture, booths, shade materials and small event infrastructure to rural organisations and businesses.',
9:'The business could offer waste audits, separated collection infrastructure and cleaning for tourism, markets and rural enterprises. Licensed treatment would be subcontracted where needed.',
10:'The business could provide controlled composting for approved feedstocks, process garden materials and produce quality-tested output. It could also manage customers’ lawful on-site systems.',
11:'The business could propagate and supply lawful local-provenance plants, with planting and aftercare packages for owners, municipalities and restoration projects.',
12:'The business could provide paid assessment, erosion-control work, planting, aftercare and monitoring. Clear contracts and land rights would underpin each job.',
13:'The business could supply residents, restaurants, accommodation and local food networks with crops suited to lawful water availability. Reliable year-round outlets would be essential.',
14:'The business could operate a licensed small processing or preservation service, or a shared commercial supply chain for local produce. Customers would include hospitality businesses and other buyers beyond festivals.',
15:'The business could consolidate farm deliveries and inputs, move refrigerated produce where lawful, or coordinate machinery and service schedules for dispersed holdings.',
16:'The business could run a resident-serving shop or a scheduled mobile mixed-goods service, with local ordering and delivery. Tourism would provide additional trade.',
17:'The business could provide daily or contract catering for local workers, residents and organisations, alongside celebrations, retreats and visitor groups. Plant-based options are a product choice, rather than a grant condition.',
18:'The business could operate an affordable cafe and meeting venue for residents. Permitted creative activities and local products could complement its food and drink service.',
19:'The business could publish rotating village visits for repairs, hardware delivery, basic technical assistance or other licensed services. Bookings and minimum service commitments would support the route.',
20:'The business could operate a local workshop making or repairing clothing, jewellery or craft products. Local shops, tourism and online buyers would provide outlets, with markets as one sales channel.',
21:'The business could design and fabricate work for visitor centres, businesses, public spaces and cultural organisations. Maintenance and small commissions would complement larger projects.',
22:'The business could provide sound and visual equipment, operation and maintenance at an appropriate scale for municipal events, schools, venues, cultural groups and tourism operators. Repeat service agreements would support utilisation.',
23:'The business could produce small performances, paid courses and cultural interpretation, and provide technical coordination for several towns and clients throughout the year.',
24:'The business could install and support business systems, remote monitoring, local websites, booking tools and administration software. Service subscriptions and real local delivery capacity would support ongoing work.',
25:'A local digital studio could produce images, catalogues, ordering tools and campaigns, and coordinate fulfilment for makers and shops. Alternatively, the business could itself be a genuine local e-commerce seller.',
26:'The business could offer lawful guided nature and heritage experiences and integrated walking packages with local accommodation, food and transport partners.',
27:'The business could operate appropriately authorised accommodation and visitor programmes, using local food, maintenance and guiding services.',
28:'The business could offer resident classes, movement programmes and lawful personal wellbeing sessions. Retreat and visitor work would provide additional demand.',
29:'The business could service equipment through a workshop or mobile visits for residents and visitor businesses. Competent, authorised mobility-aid servicing, maintenance contracts and spare-parts supply could form part of the offer.',
30:'The business could provide access audits with qualified partners, ramps and fit-outs, accessible equipment support and properly authorised visitor transfers.',
31:'The business could offer family creative and nature programmes, after-school activities or properly licensed care where viable. Schools, families and local organisations could be delivery partners.',
32:'The business could provide qualified rural healthcare, first-aid cover, psychological support or authorised preventive-health services. Local organisations and residents would be customers.',
33:'The business could operate a workspace with useful technical services, bookable studios, maker access and viable paid instruction. It would serve actual resident professionals and incoming workers.',
34:'The business could establish defensible baselines, monitor resources and advise on efficiency, with implementation support for rural firms. It must stay within its competence when making certification claims.',
35:'The business could stock practical supplies and spare parts, sharpen and repair tools, offer rentals and provide scheduled delivery for owners, trades and rural enterprises.',
}

def conditions_prose(number,text):
    text=clean(text)
    if number in (2,7,10,11,13,15,17,18,21,26,27,32):
        text='Key operating requirements include '+text[0].lower()+text[1:]
    text=text.replace('Rules the applicable rules and the applicable rules apply. ','')
    text=text.replace('A normal private service company is generally the supplier to such a project, not the Line three grantee.','An ordinary private service company is generally a supplier to such a project; the qualifying organisation is the grant applicant.')
    text=text.replace('Suppliers might include O21-','')
    text=text.replace('a valid N classification','a valid nonproductive-operation classification')
    if number==4:
        text=re.sub(r'\.\s*and the applicable rules,? apply\.','.',text)
    text=text.replace('Key operating requirements include lawful water availability and abstraction or reuse rights; demonstrate measurable water savings.','The operation needs lawful water availability and abstraction or reuse rights, and must demonstrate measurable water savings.')
    text=text.replace('collection or treatment or disposal chain','collection, treatment and disposal chain')
    text=text.replace('Berja or Dalías','Berja and Dalías')
    text=text.replace('P03 or P05','the corresponding public-interest opportunities')
    return text[:1].upper()+text[1:]

def make():
    a=TAXONOMY.read_text(encoding='utf-8')
    b=OPPORTUNITIES.read_text(encoding='utf-8')
    chapters=[]; coverage={'roles':[],'opportunities':[],'source_reports':[str(TAXONOMY.relative_to(REPO)),str(OPPORTUNITIES.relative_to(REPO))]}
    def add(title,body,role_ids=None,opportunity_ids=None):
        number=len(chapters)+1
        body=body.replace('No self-employment social security registration in the same Spanish economic activity classification activity group during the preceding three years.','The applicant must not have been registered as self-employed in the same economic activity group during the preceding three years.')
        body=body.replace('under the applicable rules; it cannot','under the applicable rules; it cannot')
        body=body.replace('studies ();','studies;').replace('awareness ();','awareness;').replace('demonstration ();','demonstration;').replace('heritage ();','heritage;').replace('infrastructure ().','infrastructure.')
        body=body.replace('or the relevant act for land or building investments','or the relevant inspection or record for land or building investments')
        body=body.replace('Formal standalone training is not selected as 3.2.','Formal standalone training under type three point two is unselected.')
        body=body.replace('under the applicable rules', 'under the applicable rules')
        body=re.sub(r'\bLine (one|two|three|four|five)\.2\b',r'Line \1, type \1 point two',body)
        body=re.sub(r'\bitem 11\b','the precision-agriculture innovation aspect',body)
        body=body.replace('agriculture, the precision-agriculture innovation aspect,','agriculture')
        body=body.replace('Line three, type three point 2','Line three, type three point two').replace('Line two, type two point 2','Line two, type two point two')
        body=body.replace('portfolio URL identifies','portfolio identifies').replace('printed / PDF','in the architectural article')
        text=f'# Chapter {number}. {title}\n\n{body.strip()}\n'
        path=ROOT/'chapters'/f'{number:02}.md'
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(text,encoding='utf-8')
        chapters.append({'number':number,'title':title,'filename':path.name,
                         'role_ids':role_ids or [],'opportunity_ids':opportunity_ids or []})
        coverage['roles']+=role_ids or []; coverage['opportunities']+=opportunity_ids or []

    add('A festival as a map of rural work', '''Imagine arriving at a festival and looking first at the things that usually disappear into the background. Someone designed the shade over the dance floor. Someone checked the rigging. Someone supplied the food, ran the water network, cleaned the toilets, moved the equipment and reconciled the payments. The clothing stall depends on a maker or trader, but also on a display, a cover, a delivery and a workable place to sell.

This book follows those connections through Boom Festival, then asks which functions could become independent rural businesses in Alpujarra Sierra Nevada Almeriense. The local rural development territory is known as A L twenty. The aim is to choose sensible first businesses. A future festival or shared demonstration site may eventually become a customer or a place to cooperate, but it does not need to exist for these businesses to begin.

The first part covers every one of the two hundred and twenty-two functions in the research catalogue. One hundred and fifty-five are documented activities or facilities. Sixty-seven are reasonable supporting-role inferences. That distinction matters throughout. A documented toilet, solar installation or art commission does not identify every company behind it. Some work belongs to employees, volunteers, freelancers, public services or internal teams. Each entry is a function, not a claim that there must have been a separate paid contractor.

Within each functional chapter, the documented work comes first. A second section identifies the inferred supporting work. This arrangement makes the evidence boundary audible. If a specialised supplier is inferred, the research is not claiming to have found its invoice or its name. Some services could be bundled, performed internally or unnecessary in a particular edition.

The second part explains the rural strategy and its funding architecture, then develops thirty-five commercial opportunities and five public or nonprofit project opportunities. Each opportunity keeps its own operating conditions and commercial test. A strategy can show that a service is desirable. It cannot tell us, by itself, whether enough local customers will buy it.

Keep three questions separate while listening. Does the idea meet an explicit rural need? Does the real applicant and proposed operation meet the funding rules? And can the business earn sufficient income? A good answer to one question is not an answer to the other two.

The edition is based on research checked on sixteen November twenty twenty-six. Completed festival activity, historical supplier credits and plans for twenty twenty-seven are distinguished. Current-guide descriptions are offers or descriptions available at the research date, not proof that the next festival has already delivered them. The separate reference companion retains the full source register, tables, exact programme codes and page citations. They are kept outside this listening text so that the argument can be followed without hearing a succession of file names and web addresses.''')

    named=section(a,'## Named organisations and credited contributors','## A. Organisation')
    credits=[]
    for line in named.splitlines():
        if not line.startswith('| '): continue
        cells=[x.strip() for x in line.strip('|').split('|')]
        if len(cells)!=3 or cells[0]=='Organisation or contributor': continue
        credits.append(clean(f'{cells[0]}. {cells[1]}. {cells[2]}'))
    add('Origins, contributors and the limits of a supplier list', '''Boom’s own history places its beginning in nineteen ninety-seven. The move to Idanha-a-Nova came in two thousand and two. The move onto the present side of the lake came in twenty ten, and acquisition of the land followed in twenty sixteen. These are different milestones. The organiser Good Mood and the nonprofit IdanhaCulta have different legal and operational roles.

The completed twenty twenty-five edition gives a useful sense of scale. Boom reports forty-five food vendors and five hundred and thirty-eight compost toilets. Its energy story includes a pilot with three battery storage systems alongside generators. These are descriptions of that operation. They are not estimates of the market available to a new business in A L twenty.

The public participation announcement for twenty twenty-seven invites food and chai businesses, Bazaar and Boom Souk traders, artists, facilitators, workers and volunteers. The Souk is described there as the former Pirate Market. These invitations establish planned categories, not completed future work.

There are named contributors in the public record. Historical names do not establish a current appointment, and an equipment brand is not necessarily the legal company that hired out the equipment. With that boundary in mind, the following credits make the ecosystem more concrete.

'''+ '\n\n'.join(credits)+'''

Important gaps remain. The reviewed material does not reliably identify the complete battery-fleet provider, every electrical or water contractor, every food or clothing trader, the security company, every plant-hire firm or the whole haulage chain. The record is useful without inventing those identities. The next chapters therefore organise work by function, rather than presenting an imaginary complete purchasing ledger.''')

    category_sections=re.findall(r'^## ([A-M])\. ([^\n]+)\n(.*?)(?=^## |\Z)',a,re.M|re.S)
    assert len(category_sections)==13
    for letter,heading,body in category_sections:
        rows=[]
        for line in body.splitlines():
            if not re.match(r'^\| '+letter+r'\d{2} \|',line): continue
            cells=[x.strip() for x in line.strip('|').split('|')]
            assert len(cells)==4,(letter,line)
            rows.append((cells[0],cells[1],cells[2],cells[3][0]))
        assert rows
        title,intro=CATEGORY_INTROS[letter]
        parts=[intro,'## Documented functions',
               'The following activities or facilities are established in the sources. Their presence does not, by itself, establish the contracting arrangement.']
        for status in ('D','I'):
            if status=='I':
                parts+=['## Inferred supporting functions',
                        'The next functions are reasonable operational inferences. The underlying activity is documented, but a separate business, contract or exact method is not established.']
            group=[r for r in rows if r[3]==status]
            for i in range(0,len(group),3):
                parts.append(' '.join(function_sentence(role,desc,s,i+j) for j,(_,role,desc,s) in enumerate(group[i:i+3])))
        if letter=='I': parts.append('Young Dragons is an accompanied family activity area. It is not a drop-off childcare service. Any rural childcare adaptation must therefore be treated as a different, appropriately licensed business.')
        if letter=='K': parts.append('Two details prevent misleading assumptions. The advertised valuables service is staffed, rather than a self-service locker bank. Medication refrigeration does not mean that the festival has a public pharmacy. An attendee laundry was not established by this research.')
        if letter=='M': parts.append('The production-connectivity inference is not evidence of attendee Wi-Fi. Boom’s public guide says that public hotspots are not offered. The privacy policy also does not identify every cashless device or every edition’s ticketing contract.')
        add(title,'\n\n'.join(parts),role_ids=[r[0] for r in rows])

    add('What the local development strategy actually selects', '''The local strategy is a five-hundred-and-forty-four-page document. It describes needs, objectives, selected operation categories and a financial plan. It is a starting point for selecting possible businesses, not a list of guaranteed orders. The catalogue includes an idea only when an explicit need, goal or selected category supports it, or when a clearly explained adjacent adaptation connects it to such a category.

There are five lines in the strategy. The first three are the main distinction for a founder. Line one concerns agriculture and forestry. Line two concerns diversification outside those sectors. Line three concerns nonproductive public or nonprofit operations for rural conservation, quality of life and sustainable social development.

Line one’s general goal is to promote economic activity in agriculture and forestry. Its two specific goals concern improving the added value of agricultural activity and forestry activity. The selected operation categories include agricultural holdings, forestry holdings, agricultural processing and marketing, forestry processing and marketing, and businesses providing services to agriculture or forestry. The numbered categories run from one point seven through one point eleven. Earlier categories printed in the table, including standalone training and studies, are not selected simply because their names appear there.

Line two promotes activity outside agriculture and forestry. Its first specific goal is to improve private proximity services. Its second is to improve tourism and day-visitor services. Its third is to develop the green economy, nonfood industry and technology-based or creative enterprise. Two operation categories are selected. Type two point six covers business creation, modernisation and improved competitiveness. Type two point seven covers new economic activity through a business plan for a qualifying new self-employed founder. All selected operations in this line are productive operations.

Line three aims to improve the territory’s habitability and attractiveness. Its specific goals concern locally grounded responses to depopulation, association networks and participation, and the appreciation and communication of rural heritage. It selects studies and plans; information and awareness; demonstrations; heritage conservation and recovery, including environmental heritage; and social or sustainable-development services and infrastructure. Standalone training, type three point two, is not selected. All selected operations in this line are nonproductive.

The same need may support either a private service or a public-interest project. An accessible visitor facility, for example, might belong to a commercial tourism business or to a qualifying public community service. The purpose, applicant, costs and competition conditions decide the route. Similar equipment does not make the routes interchangeable.

Line four concerns the rural development group’s own projects across the territory. Line five concerns Leader cooperation. A private entrepreneur does not become the direct beneficiary of either merely by proposing cooperation. There may be a legitimate supplier relationship, but that requires the appropriate process. The twenty twenty-six rules for the main project intervention expressly leave the separate cooperation intervention outside their scope.

The official twenty twenty-six local annex confirms the selected types in the first three lines. The selection marks are embedded in an image-based document and were checked visually. The practical lesson is to ask which category is actually selected locally, rather than reading the complete regional list as though every category were open.''')

    g=section(b,'### G - General private-business investment route (2.6)','### S - New self-employment/business-plan route (2.7)')
    s=section(b,'### S - New self-employment/business-plan route (2.7)','### F - Agricultural/forestry route (1.7-1.11)')
    add('The private investment and new self-employment routes', '''The investment route and the new self-employment route answer different situations. Both need a real operation and a suitable applicant. Being unemployed does not automatically qualify a person for a grant, and being in employment does not by itself exclude a business from every form of support.

## The business investment route

'''+paragraphs_from_source(g)+'''

## The new self-employment route

'''+paragraphs_from_source(s)+'''

Consider a founder planning to hire out batteries. The financial plan needs to work before a maximum grant is assumed. The founder must establish their eligibility at the right time, identify the lawful business activity and meet its income and job commitments. They must also establish whether the energy model is an eligible service or falls within an exclusion. One attractive technology does not resolve all of those questions.''')

    f=section(b,'### F - Agricultural/forestry route (1.7-1.11)','### N - Nonproductive public/nonprofit route (L3)')
    n=section(b,'### N - Nonproductive public/nonprofit route (L3)','### Conditions applying across the catalogue')
    add('Agricultural services and public-interest projects', '''A pump or a workshop can sit in more than one economic setting. The equipment does not decide the programme line by itself. A farmer improving their own holding, a company maintaining farmers’ irrigation and a non-agricultural rental firm have different activities and may need different routes.

## Agriculture and forestry

'''+paragraphs_from_source(f)+'''

## Nonproductive public and nonprofit operations

'''+paragraphs_from_source(n)+'''

A private carpenter or engineer may supply a qualifying nonprofit project without becoming that project’s grant beneficiary. The carpenter still needs a sound commercial contract. The nonprofit still needs a real purpose, competent management, lawful access and an independently useful result. When both organisations are part of a larger vision, those responsibilities remain concrete rather than disappearing into the vision.''')

    common=section(b,'### Conditions applying across the catalogue','## 4. EDLL needs used as the inclusion test')
    add('Place, timing, budgets and complete operations', '''The official territory covers thirty-two municipalities. Their full list is retained in the reference catalogue. A proposed business must establish the required connection between its location, supported assets, service area and local benefits. A rural postal address alone does not demonstrate that a mobile operation qualifies.

The published strategy allocates about three hundred and thirty thousand euros to Line one, just under nine hundred and ninety thousand to Line two, and about seven hundred and eleven thousand to Line three. The full five-line strategy totals about two point one six million euros. These are rounded descriptions of allocations. Exact values, including two one-cent differences between published tables, are retained in the companion. They are not statements of money still available.

The call was published in April twenty twenty-six. Its published application period begins on the twenty-third of April twenty twenty-six and ends on the thirty-first of December twenty twenty-eight. Available funds and the applicable procedure still matter. The research found published provisional decisions; it did not establish an uncommitted balance.

The financial plan also has cross-cutting commitments for gender equality, rural youth and climate action. Those are programme-budget commitments. They should not be read as an automatic grant percentage, a guaranteed personal bonus or proof of an individual application score.

The following operating conditions apply across the opportunity catalogue.

'''+paragraphs_from_source(common)+'''

A useful first project must stand on its own when it finishes. A small repair workshop with a lawful space, working equipment, real customers and a maintenance service is a complete business operation. A few structures that only become useful after an unfinanced future festival are a different proposition. The larger plan can develop over decades, while the first supported operation must already have a defined and usable purpose.''')

    add('Needs, innovation and the boundary of the strategy', '''The strategy identifies fifty needs that it considers addressable through Leader. Their survey scores express a consultation priority. They are not grant percentages, quantities to procure or proof of customers with purchasing power.

The environmental and resource needs include better water-cycle management and control of consumption; sustainable and regenerative agriculture; cultural and natural rural heritage; soil recovery and reduced erosion and aridity; economic use of protected-area resources; climate adaptation; sustainable livestock; circular economy; renewable energy; and bioeconomy. Protected areas bring both potential and conditions. A desirable activity still needs lawful access and an appropriate project form.

The employment and enterprise needs include new work opportunities, especially for women and young people; attracting professionals; promotion of agrifood products; agrifood industry; skills for employed and unemployed people; visibility for women’s and young people’s entrepreneurship; generational renewal; nonfood industry and its auxiliary activities; local e-commerce; and coworking or other work and public-service spaces. These are broad needs. They do not individually name a battery trailer, a specific clothing collection or a particular software platform.

The population and service needs include care for older people; better access to health and education; locally grounded responses to depopulation; services that help families combine responsibilities; better quality of life for disabled people and their families; hospitality serving residents as well as visitors; youth leisure; basic water, electricity, waste, sanitation, telephone and internet access; street cleaning, gardening and parking; innovative mobile or multiservice access in small municipalities; local retail; additional tourism accommodation; and other proximity services such as hardware and personal services. Construction-related trades are expressly named, including masonry, electricity, carpentry and plumbing.

The social and cultural needs include cultural and heritage tourism; youth participation; food sovereignty; association networks; protected-area awareness; tolerance and diversity; renewal of women’s associations; prevention of and services concerning gender violence; women’s visibility in public and private life; attractive and accessible urban spaces; cooperation between municipalities; cultural and leisure services; lasting public participation, including stewardship and food-sovereignty arrangements; tourism services; equality education; and volunteering. A proposal should state which need it actually serves, rather than claiming all of them.

There is also a separate list of needs that the strategy does not consider addressable by Leader. Important examples are general public-transport routes and frequency, environmental management and protection as framed in that list, and initiatives to earn carbon-sink income. Their presence is negative evidence against an automatic funding claim. A forestry-service company investment or a specific heritage operation needs its own valid basis. A carbon-income feature described elsewhere as innovative does not erase a funding exclusion.

The strategy does not designate a list of innovative economic sectors. It defines five themes and twelve integrated innovation aspects. That makes a real difference to an applicant. Calling something green or digital does not automatically satisfy an innovation criterion.

For mobile proximity services, the relevant aspect requires ensured provision in municipalities at risk of depopulation. An opportunistic van visit is weaker than a published, reliable village route. For a coworking or professional-attraction operation, the relevant aspect asks for evidence that the project facilitates businesses or teleworkers locating in at-risk municipalities. Branding alone is insufficient.

The regenerative-agriculture aspect concerns accreditation through a quality-certification request and specifically refers to Regenerative Organic Certified. The urban-habitability aspect calls for participation or supervision by appropriately qualified architecture-related professionals. The footprint aspect concerns certification and communication of an operation’s own carbon or water footprint, with the required efficiency evidence. Offering consultancy to someone else does not automatically make the consultant satisfy it.

Tourism aspects concern integrated services on the Camino Mozárabe and thematic tourism involving cooperation between different agents. Precision-agriculture innovation is geographically qualified: in Berja and Dalías it applies only to the stated traditional, less-technified agriculture case. The agricultural logistics innovation aspect excludes Berja and Dalías from that designation. This does not mean that every business in those municipalities is excluded from every form of support.

The five themes concern residential attraction, integration of newcomers, senior cohousing, age-friendly municipal certification and child-friendly municipal certification. A technical workshop does not satisfy one of these themes merely by saying that it creates jobs or helps prevent depopulation. The theme must be demonstrated in the operation.''')

    matches=list(re.finditer(r'^### (O\d{2})\. (.+)$',b,re.M))
    cards={}
    for m in matches:
        end=re.search(r'^### [OP]\d{2}\.|^## ',b[m.end():],re.M)
        body=b[m.end():m.end()+end.start()] if end else b[m.end():]
        fields={}
        for line in body.splitlines():
            f=re.match(r'^- \*\*([^*]+):\*\* (.+)$',line)
            if f: fields[f[1]]=f[2]
        assert 'Operating model' in fields and 'Conditions / caveats' in fields,(m[1],fields)
        cards[int(m[1][1:])]={'id':m[1],'title':m[2],'fields':fields}
    assert len(cards)==35
    group_titles=[
      'Water, energy and electrical-service opportunities',
      'Construction, repair and circular-service opportunities',
      'Nurseries, land work, food production and farm logistics',
      'Local shops, food service, mobile routes and crafts',
      'Art, cultural production and digital services',
      'Tourism, accommodation, wellbeing and inclusive mobility',
      'Family services, qualified care, workspaces and practical support']
    for group in range(7):
        ids=[]
        parts=['The following five opportunities translate the functions already described into possible independent rural businesses. The operating models and customer tests are proposals. The local strategy supplies the stated needs and programme categories; it does not certify their commercial viability.']
        for i in range(group*5+1,group*5+6):
            card=cards[i]; ids.append(card['id']); fields=card['fields']
            parts+=['## '+clean(card['title']),clean(ROUTES[i]),MODELS[i],conditions_prose(i,fields['Conditions / caveats'])]
            tests=[v for k,v in fields.items() if k in ('Test','First market test')]
            assert len(tests)==1,(i,fields)
            test=clean(tests[0])
            parts.append('A practical first test is this: '+test[0].lower()+test[1:])
        add(group_titles[group],'\n\n'.join(parts),opportunity_ids=ids)

    public_routes={
      1:'Water management, renewable energy and basic services support this idea. Line three’s local quality-of-life and anti-depopulation goal is relevant. The operation must be classified either as a defined demonstration or as a continuing public service, with the correct separate type and applicant.',
      2:'Rural natural and cultural heritage, soil recovery and climate action supply the needs. Line three’s rural-heritage goal and heritage-conservation operation category are the principal route. Separate studies or awareness work may need a different type and cost allocation.',
      3:'Family services, youth and association participation, disability inclusion and cultural leisure supply the needs. Line three’s local-service or participation goals may apply. Awareness, demonstration and a continuing service are different operation categories, to be selected for the actual work.',
      4:'Disability-related quality of life, basic services and accessible settlements supply the needs. A qualifying plan or a defined implementation project may fit Line three’s public-service and local quality-of-life goal, subject to the corresponding category.',
      5:'Association networks, protected-area awareness, tolerance, lasting public participation, equality education and volunteering provide the explicit needs. Line three’s participation goal, and sometimes its heritage goal, support appropriately defined studies, awareness or demonstration operations.',
    }
    public=section(b,'## 6. Public/nonprofit projects and supplier markets','## 7. Innovation: use the exact conditions')
    parts=['These five opportunities concern competent public or nonprofit applicants and nonproductive projects. They can create legitimate supplier markets for private businesses, but the grant and procurement decisions remain separate. A paid supplier must not describe the project’s grant award as its own.']
    pids=[]
    for match in re.finditer(r'^### (P\d{2})\. ([^\n]+)\n(.*?)(?=^### |\Z)',public,re.M|re.S):
        ident,title,body=match.groups(); i=int(ident[1:]); pids.append(ident)
        parts+=['## '+clean(title),clean(public_routes[i])]
        for label in ('Operate as','Eligibility/caveats'):
            found=re.search(r'^- \*\*'+re.escape(label)+r':\*\* (.+)$',body,re.M)
            assert found,(ident,label)
            value=found[1]
            value=re.sub(r'(?:Supplier opportunities include|Suppliers could be|Suppliers might include|O\d{2}/O\d{2}).*$','',value)
            value=re.sub(r'\bO\d{2}(?:[-/](?:O)?\d{2})*\s+can be suppliers\.','',value)
            value=clean(value)
            if label=='Operate as': value='The proposed operation would be '+value
            elif i in (1,5): value='This requires a '+value
            elif i==2: value='This must be a '+value
            parts.append(value[:1].upper()+value[1:])
    assert len(pids)==5
    parts.append('For every public-interest project, identify the competent applicant, the completed public outcome, lawful access and the ongoing operating budget. Then identify suppliers through the appropriate process. The relationships need to be reviewable even when several organisations share a long-term vision.')
    add('Five public and nonprofit project models','\n\n'.join(parts),opportunity_ids=pids)

    add('Choose the first business with evidence from customers', '''The catalogue is a map of possibilities, not a recommendation to launch all of them. Several exclusions help narrow the choice. A Boom-scale festival is not the organising premise for the first business. General festival security, international freight, insurance, accounting, legal administration, celebrity booking and sponsorship sales do not acquire a demonstrated local shortage merely because they appear in an event ecosystem. Some may be assessable under broad categories, but that case still needs evidence.

Commercial energy generation principally for sale is an explicit funding exclusion. A battery rental or engineering service needs a separately assessed classification. General public bus frequency is listed as outside Leader’s addressable needs. Carbon credits are not assumed as a dependable principal income stream. A large stage, campsite or treatment facility does not become ready for support without appropriate land use, permissions, scale and customers.

Standalone training categories in the first three lines are unselected in the reviewed local documents. This does not rule out every commercial learning business or valid demonstration; it means that the real selected route and its requirements have to be used. Nor does an idea about wellbeing or drug checking authorise an unqualified clinical practice.

There are also limits in the Boom evidence. The research did not establish pyrotechnics, a drone-light show, helicopter services, visitor-wide electric-vehicle charging, desalination, an attendee laundry, a public veterinary clinic or a commercial carbon-credit sale as documented festival services. These examples should not be promoted as facts about Boom. The festival also describes itself as independent of corporate sponsorship, so a sponsorship-selling business should not be inferred from a conventional event-business template.

For phase one, start with services that can be tested through a small complete paid job. Water diagnosis and repair, qualified electrical work, carpentry and repair, digital support, or resource-efficiency work may provide such tests, depending on the founder’s existing skills. This is a research priority, not an official strategy ranking or a personalised financial recommendation.

Capital-intensive fleets need stronger utilisation evidence. For sanitation, batteries or audio equipment, hiring assets for a real pilot can reveal demand, logistics, maintenance time and liability before the founder buys a fleet. Written classification is particularly important for energy, wastewater and waste businesses. The business should not depend on a favourable interpretation that nobody has checked.

Agriculture and restoration need their own operating discipline. Lawful water and land access, the correct production or service classification, recurring purchasing and aftercare contracts, and realistic labour costs matter. A restoration vision can explain purpose without creating cash flow. Likewise, a public demonstration can create useful learning without becoming a hidden private workshop subsidy.

Prepare one page for each serious candidate. Describe the founder’s qualifications and status. Name the actual municipality, workshop or service base. Identify the first customers and competing services. Define the paid output. Include an annual revenue, cost and cash-flow model, with travel, maintenance, asset replacement and quiet-season demand. Establish permissions and use rights. State the proposed programme type and the exact needs actually served. Explain measurable jobs or guaranteed service coverage and show that delivery does not depend on later phases.

That page makes the conversation with the local rural development group concrete. The group can assess programme classification. The local entrepreneurship centre can help test the commercial plan. The customer can say whether the service solves a problem at an acceptable price. These are different sources of evidence, and all three are valuable.

The long-term ecosystem can grow from businesses that work independently and learn to cooperate. A reliable carpenter can supply a cafe, an accessible venue or a public heritage project. A water specialist can serve residents, farms under the appropriate classification and rural tourism. A practical monitoring business can support several of those activities. The first decision is which service can be delivered competently, lawfully and repeatedly now. Subsequent phases can then grow from observed needs and real working relationships.''')

    assert len(coverage['roles'])==222 and len(set(coverage['roles']))==222
    assert len(coverage['opportunities'])==40 and len(set(coverage['opportunities']))==40
    coverage['chapters']=chapters
    (ROOT/'coverage.json').write_text(json.dumps(coverage,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'chapters':len(chapters),'roles':len(coverage['roles']),'opportunities':len(coverage['opportunities'])}))

if __name__=='__main__': make()

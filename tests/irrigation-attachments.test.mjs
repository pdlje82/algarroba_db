import test from 'node:test';
import assert from 'node:assert/strict';
import {irrigationAttachment, initialCommunityPlant, IRRIGATION_FOOTER_HEIGHT} from '../frontend/irrigationAttachment.ts';
import {initialState} from '../frontend/exploration.ts';
import {buildScene, sceneFrame, CARD_HEIGHT} from '../frontend/scene.ts';

const field=value=>({value,origin:'user-set',baseline:null,rationale:'Retained fixture',actor:'Test',changed_at:null});
const plant=(topic_id,irrigation={})=>({topic_id,count:null,notes:'',basis:[],irrigation});
const complete=amount=>({status:'configured',fields:{amount:field(amount),frequency:field('After monitoring'),period:field('First season')}});
const community={id:'community:a',label:'Test community',kind:'working',parent_id:'ecosystem:habitats',plants:[plant('a'),plant('b')]};

test('summary distinguishes zero, unknown and inactive retained doses in phase order',()=>{
 const p=plant('a',{nursery:complete(0),settlement:{status:'configured',fields:{amount:field(12)}},support:{status:'not-applicable',fields:{amount:field(99)}}});
 const before=structuredClone(p),summary=irrigationAttachment(community.id,p);
 assert.equal(summary.state,'partial');
 assert.deepEqual(summary.phases.map(p=>[p.id,p.amount,p.state]),[
  ['nursery','0','configured'],['settlement','12','partial'],['summer-maintenance','—','unconfigured'],['support','N/A','not-applicable'],
 ]);
 assert.deepEqual(p,before);
 assert.equal(irrigationAttachment(community.id,plant('b')).label,'Not configured');
});

test('fully configured requires every applicable phase and all three parameters',()=>{
 const stages=Object.fromEntries(['nursery','settlement','summer-maintenance','support'].map(id=>[id,complete(10)]));
 assert.equal(irrigationAttachment('a',plant('a',stages)).state,'configured');
 stages.support={status:'not-applicable',fields:{}};
 assert.equal(irrigationAttachment('a',plant('a',stages)).state,'configured');
 stages.settlement.fields.period=field(null);
 assert.equal(irrigationAttachment('a',plant('a',stages)).state,'partial');
 assert.equal(irrigationAttachment('a',plant('a',Object.fromEntries(Object.keys(stages).map(id=>[id,{status:'not-applicable',fields:{}}])))).state,'not-applicable');
 for(const value of ['10–20',NaN,Infinity,-1])assert.throws(()=>irrigationAttachment('a',plant('a',{settlement:complete(value)})),/Invalid saved irrigation dose/);
});

test('editor opens the requested member and rejects a missing member rather than substituting the first',()=>{
 assert.equal(initialCommunityPlant(community,'b').topic_id,'b');
 assert.equal(initialCommunityPlant(community).topic_id,'a');
 assert.equal(initialCommunityPlant({...community,plants:[]}),null);
 assert.throws(()=>initialCommunityPlant(community,'missing'),/unavailable/);
});

const topics=['a','b','c','d','e'].map(id=>({id,label:id,kind:'species',domain:'ecosystem',group_id:'species'}));
const catalog={topics,relationships:[],sources:[],findings:[],coverage:[],unresolved:[],browse_groups:[],organization_roots:[],communities:[{...community,plants:topics.map(t=>plant(t.id))}],irrigation_evidence:[],revision:1};
const view={revision:1,scope:'group',group_id:community.id,centre:null,nodes:topics,edges:[],endpoint_ids:topics.map(t=>t.id),routes:[],matches:[],passages:[],notices:[]};
const state={...initialState(),scope:'group',groupId:community.id};

test('community footers enlarge packing and Fit bounds without adding topics or relationships',()=>{
 const before=structuredClone(catalog);
 for(const aspect of [.5,1.6,3]){
  const scene=buildScene(state,view,catalog,aspect),frame=sceneFrame(scene,aspect);
  assert.equal(scene.cards.length,topics.length);assert.deepEqual(scene.links,[]);
  for(const [i,card] of scene.cards.entries()){
   assert.equal(card.height,CARD_HEIGHT+IRRIGATION_FOOTER_HEIGHT);
   assert.equal(card.irrigation.communityId,community.id);assert.equal(card.irrigation.plantId,card.id);
   assert.ok(-card.position.y-card.height/2>frame.minY);
   for(const other of scene.cards.slice(i+1))assert.ok(Math.abs(card.position.x-other.position.x)>=(card.width+other.width)/2 || Math.abs(card.position.y-other.position.y)>=(card.height+other.height)/2);
  }
  assert.deepEqual(buildScene({...state,positions:scene.positions},view,catalog,aspect).positions,scene.positions);
 }
 assert.deepEqual(catalog,before);
 const ordinary=buildScene({...state,groupId:'other'},view,catalog);
 assert.ok(ordinary.cards.every(c=>!c.irrigation&&c.height===CARD_HEIGHT));
});

test('same species keeps separate community decisions and saved changes refresh summaries without changing geometry',()=>{
 const scene=buildScene(state,view,catalog),updated=structuredClone(catalog);
 updated.communities[0].plants[0].irrigation={settlement:complete(17)};
 updated.communities.push({...community,id:'community:b',plants:[plant('a',{settlement:complete(0)})]});
 const refreshed=buildScene({...state,positions:scene.positions},view,updated);
 assert.deepEqual(refreshed.positions,scene.positions);assert.equal(refreshed.key,scene.key);
 assert.equal(refreshed.cards.find(c=>c.id==='a').irrigation.phases[1].amount,'17');
 assert.equal(buildScene({...state,groupId:'community:b'},view,updated).cards.find(c=>c.id==='a').irrigation.phases[1].amount,'0');
});

test('legacy tight rows reflow with footer clearance even during a pending domain preview',()=>{
 const positions=Object.fromEntries(topics.map((t,i)=>[t.id,{x:0,y:i*148}]));
 const scene=buildScene({...state,positions,pendingDomain:'technology'},view,catalog,.5);
 assert.notDeepEqual(scene.positions,positions);
 for(const [i,card] of scene.cards.entries())for(const other of scene.cards.slice(i+1))
  assert.ok(Math.abs(card.position.x-other.position.x)>=(card.width+other.width)/2 || Math.abs(card.position.y-other.position.y)>=(card.height+other.height)/2);
 assert.ok(scene.cards.every(c=>c.outOfDomain));
});

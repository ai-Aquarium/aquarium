for(const n of [...page.children])if(n.name.startsWith('work queue — phone'))n.remove();
const fr=(await figma.getNodeByIdAsync('24:1437')).clone();page.appendChild(fr);fr.name='work queue — phone';fr.x=3080;fr.y=0;
for(const n of [...fr.children])if(!['top-bar','page-header','content'].includes(n.name)&&n.name!=='aquarium-launcher')n.remove();
const hdr=fr.findOne(n=>n.name==='page-header');const set={};for(const k of Object.keys(hdr.componentProperties)){if(k.startsWith('Title#'))set[k]='Work queue';if(k.startsWith('Parent#'))set[k]='Settings';if(k.startsWith('Show action#'))set[k]=false;if(k.startsWith('Subtitle#'))set[k]='Owner and admins only.'}hdr.setProperties(set);
const content=fr.findOne(n=>n.name==='content');for(const c of [...content.children])c.remove();
const sum=F('summary','VERTICAL',12,[16,16,16,16],'color/surface',16,true);A(content,sum);FILL(sum);
const ms=F('stats','HORIZONTAL',8);A(sum,ms);FILL(ms);
for(const [l,v,tok] of [['Running','4 of 4','color/warn-text'],['Waiting','6','color/text'],['Longest','9 min','color/text']]){const c=F('stat','VERTICAL',2);A(c,T(l,12,'Medium','color/muted'),T(v,18,'Semi Bold',tok));A(ms,c);FILL(c)}
const cr=F('capacity','HORIZONTAL',8);cr.counterAxisAlignItems='CENTER';A(sum,cr);FILL(cr);
const sp=F('sp','HORIZONTAL');A(cr,T('Runs at once',13,'Medium','color/muted'),sp,btn('−'),T('4',18,'Semi Bold'),btn('+'),btn('Save','Primary'));sp.layoutGrow=1;
const al=alert('All 4 slots are busy. Waiting work starts from the top; running work is never paused.','Info');A(content,al);FILL(al);
const tabs=F('tabs','HORIZONTAL',8);A(content,tabs);
for(const [l,on] of [['Waiting 6',true],['Running 4',false],['Priority by role',false]]){const t=F('tab','HORIZONTAL',0,[6,12,6,12],on?'color/accent':'color/surface-2',999);A(t,T(l,13,'Medium',on?'color/accent-fg':'color/muted'));A(tabs,t)}
const rows=[[1,'P54 · Check calendar conflicts','Project card · Leo Lau · Owner','20 s',1,null],[2,'Sales pipeline questions','Chat · Priya Shah · Member · watching','7 min',2,'↑ from 3 after 5 min waiting'],[3,'Draft reply to Dino','Chat · Chen Mei · Admin · watching','1 min',2,null],[4,'WhatsApp triage · 14 new messages','Triage · Sam Ho · Member','2 min',3,null],[5,'Skill maintenance','System · all profiles','9 min',4,'↑ from 5 after 5 min waiting'],[6,"What's on my calendar today?",'Chat · Ada Chan · Viewer · watching','1 min',4,null]];
for(const r of rows){const c=F('waiting-card','VERTICAL',8,[16,16,16,16],'color/surface',16,true);A(content,c);FILL(c);
 const top=F('top','HORIZONTAL',8);A(c,top);FILL(top);const tt=T(r[1],14,'Semi Bold');A(top,T('#'+r[0],14,'Semi Bold','color/muted'),tt);tt.layoutGrow=1;tt.textAutoResize='HEIGHT';
 A(c,T(r[2]+' · waited '+r[3],12,'Medium','color/muted',326));if(r[5])A(c,T(r[5],12,'Medium','color/warn-text',326));
 const ar=F('actions','HORIZONTAL',8);A(c,ar);FILL(ar);const s=sel(PRI[r[4]]);A(ar,s);s.layoutGrow=1;A(ar,btn('Cancel','Secondary'))}
fr.primaryAxisSizingMode='AUTO';
const la=fr.findOne(n=>n.name==='aquarium-launcher');if(la){la.layoutPositioning='ABSOLUTE';la.x=390-72;la.y=fr.height-72}
// sheet variant
const f2=fr.clone();page.appendChild(f2);f2.name='work queue — phone — priority sheet';f2.x=3570;f2.y=0;f2.primaryAxisSizingMode='FIXED';f2.resize(390,844);f2.clipsContent=true;const l2=f2.findOne(n=>n.name==='aquarium-launcher');if(l2)l2.remove();
const sc=figma.createRectangle();sc.name='scrim';sc.resize(390,f2.height);sc.fills=[{type:'SOLID',color:{r:11/255,g:13/255,b:18/255},opacity:0.72}];f2.appendChild(sc);sc.layoutPositioning='ABSOLUTE';sc.x=0;sc.y=0;
const sh=F('priority-sheet','VERTICAL',12,[20,16,28,16],'color/surface',0,true);sh.topLeftRadius=16;sh.topRightRadius=16;f2.appendChild(sh);sh.layoutPositioning='ABSOLUTE';W(sh,390);
A(sh,T('Priority for Ada Chan’s chat',16,'Semi Bold'),T('“What’s on my calendar today?” · waiting 1 min · position 6 of 6',12,'Medium','color/muted',358));
for(const p of [1,2,3,4,5]){const o=F('option','HORIZONTAL',10,[12,12,12,12],p===2?'color/surface-2':null,12,p===2);if(p===2){o.strokes=[P('color/accent')];o.strokeWeight=2}o.counterAxisAlignItems='CENTER';A(sh,o);FILL(o);
 const dot=figma.createEllipse();dot.resize(16,16);dot.fills=p===2?[P('color/accent')]:[];dot.strokes=[P(p===2?'color/accent':'color/muted')];dot.strokeWeight=2;const lab=T(PRI[p],14,p===2?'Semi Bold':'Regular');A(o,dot,lab);lab.layoutGrow=1;A(o,T(p===4?'Viewer default':(p===2?'Moves to #4':''),12,'Medium',p===2?'color/accent':'color/muted'))}
A(sh,T('Only this request moves. Ada’s role default stays 4.',12,'Medium','color/muted',358));
const ba=F('sheet-actions','HORIZONTAL',8);ba.primaryAxisAlignItems='MAX';A(sh,ba);FILL(ba);A(ba,btn('Cancel','Ghost'),btn('Set priority 2','Primary'));
sh.x=0;sh.y=f2.height-sh.height;
return {p1:fr.id,p2:f2.id,h:fr.height};

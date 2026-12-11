for(const n of [...page.children])if(n.name.startsWith('work queue — desktop'))n.remove();
const src=await figma.getNodeByIdAsync('24:1171');
const fr=src.clone();page.appendChild(fr);fr.name='work queue — desktop';fr.x=0;fr.y=0;
for(const n of [...fr.children])if(['scrim','confirm-dialog','undo-toast'].includes(n.name))n.remove();
const hdr=fr.findOne(n=>n.name==='page-header');
const props=hdr.componentProperties;const set={};for(const k of Object.keys(props)){if(k.startsWith('Title#'))set[k]='Work queue';if(k.startsWith('Parent#'))set[k]='Settings';if(k.startsWith('Breadcrumb#'))set[k]='Home / Settings / Work queue';if(k.startsWith('Subtitle#'))set[k]='Everything the agent is working on across this Aquarium, and what starts next. Owner and admins only.';if(k.startsWith('Show action#'))set[k]=false}
hdr.setProperties(set);
const content=fr.findOne(n=>n.name==='content');for(const c of [...content.children])c.remove();
content.layoutMode='VERTICAL';content.itemSpacing=20;content.primaryAxisSizingMode='AUTO';content.layoutSizingHorizontal='FIXED';content.resize(1200,content.height);
const body=fr.findOne(n=>n.name==='body');
// summary strip
const strip=F('summary','HORIZONTAL',16);A(content,strip);FILL(strip);
const stat=(label,value,sub,subTok='color/muted')=>{const c=F('stat/'+label,'VERTICAL',4,[16,16,16,16],'color/surface',16,true);A(c,T(label,12,'Medium','color/muted'),T(value,24,'Semi Bold'),T(sub,12,'Medium',subTok));return c};
const s1=stat('Running now','4 of 4','All slots busy','color/warn-text'),s2=stat('Waiting','6','Next: Leo Lau · project card'),s3=stat('Longest wait','9 min','Skill maintenance (system)');
const cap=F('stat/capacity','VERTICAL',8,[16,16,16,16],'color/surface',16,true);
const capRow=F('capacity-row','HORIZONTAL',8);capRow.counterAxisAlignItems='CENTER';
A(capRow,btn('−'),T('4',20,'Semi Bold'),btn('+'),F('sp','HORIZONTAL'),btn('Save','Primary'));
A(cap,T('Runs at once',12,'Medium','color/muted'),capRow,T('Default 4. More at once can hit model rate limits.',12,'Medium','color/muted',240));
A(strip,s1,s2,s3,cap);for(const c of strip.children)FILL(c);
const spc=capRow.children[3];spc.layoutGrow=1;
const al=alert('All 4 slots are busy, so new work waits. It starts from the top of Waiting; work that is already running is never paused.','Info');A(content,al);FILL(al);
// table helper
const table=(name,title,hint,cols,rows)=>{const card=F(name,'VERTICAL',0,[16,16,8,16],'color/surface',16,true);A(content,card);FILL(card);
 const th=F('title-row','HORIZONTAL',8,[0,0,8,0]);th.counterAxisAlignItems='CENTER';A(th,T(title,16,'Semi Bold'),T(hint,12,'Medium','color/muted'));A(card,th);
 const hr=F('header','HORIZONTAL',16,[8,0,8,0]);A(card,hr);FILL(hr);for(const [l,w] of cols)W(A(hr,T(l.toUpperCase(),11,'Semi Bold','color/muted')).children.at(-1),w);
 for(const cells of rows){const r=F('row','HORIZONTAL',16,[12,0,12,0]);r.counterAxisAlignItems='CENTER';r.strokes=[P('color/border')];r.strokeTopWeight=1;r.strokeBottomWeight=0;r.strokeLeftWeight=0;r.strokeRightWeight=0;A(card,r);FILL(r);cells.forEach((c,i)=>{A(r,c);if(c.type==='TEXT'){c.textAutoResize='HEIGHT'}W(c,cols[i][1])})}
 return card};
const two=(a,b,bt='color/muted',at='color/text')=>{const f=F('cell','VERTICAL',2);A(f,T(a,14,'Semi Bold',at),T(b,12,'Medium',bt));return f};
const runRows=[
 ['HKIA T2 tender review','Chat · Default · watching','Leo Lau','Owner','3 min'],
 ['P54 · Scan incoming email, WhatsApp and Telegram','Project card · Default','Leo Lau','Owner','1 min'],
 ['Q4 budget summary','Chat · Finance · watching','Marcus Wong','Admin','6 min'],
 ['Weekly sales digest','Cron job · Sales','Priya Shah','Member','2 min']];
table('running','Running now','4 of 4 slots',[['Work',392],['For',216],['Status',180],['Running for',100],['',200]],
 runRows.map(r=>[two(r[0],r[1]),two(r[2],r[3]),pill('Running','Running'),T(r[4],13,'Regular','color/muted'),btn('Open','Ghost')]));
const W8=[
 [1,'P54 · Check calendar conflicts','Project card · Default','Leo Lau','Owner',1,null,'20 s'],
 [2,'Sales pipeline questions','Chat · Sales · watching','Priya Shah','Member',2,'↑ from 3 after 5 min waiting','7 min'],
 [3,'Draft reply to Dino','Chat · Default · watching','Chen Mei','Admin',2,null,'1 min'],
 [4,'WhatsApp triage · 14 new messages','Triage · Default','Sam Ho','Member',3,null,'2 min'],
 [5,'Skill maintenance','System · all profiles','Aquarium','System',4,'↑ from 5 after 5 min waiting','9 min'],
 [6,"What's on my calendar today?",'Chat · Default · watching','Ada Chan','Viewer',4,null,'1 min']];
let adaSel=null;
const prio=(p,note,isAda)=>{const f=F('priority','VERTICAL',4);const s=sel(PRI[p]);A(f,s);W(s,170);if(isAda){adaSel=s;s.strokes=[P('color/accent')];s.strokeWeight=2}if(note)A(f,T(note,12,'Medium','color/warn-text',170));return f};
const acts=()=>{const f=F('actions','HORIZONTAL',8);A(f,btn('Open','Ghost'),btn('Cancel','Secondary'));return f};
const wt=table('waiting','Waiting','Starts top to bottom · priority 1 first, then longest waiting',[['#',32],['Work',360],['For',200],['Priority',180],['Waited',100],['',200]],
 W8.map(r=>[T(String(r[0]),14,'Semi Bold','color/muted'),two(r[1],r[2]),two(r[3],r[4]),prio(r[5],r[6],r[0]===6),T(r[7],13,'Regular','color/muted'),acts()]));
// role defaults
const rc=F('role-defaults','VERTICAL',12,[16,16,16,16],'color/surface',16,true);A(content,rc);FILL(rc);
A(rc,T('Priority by role',16,'Semi Bold'),T('New work gets the priority of the person it runs for, in the profile it runs in. 1 starts first. Changing these affects new work only; work already waiting keeps its priority.',12,'Medium','color/muted',1100));
const rr=F('roles','HORIZONTAL',16);A(rc,rr);
for(const [r,p] of [['Owner',1],['Admin',2],['Member',3],['Viewer',4],['System work (no person)',5]]){const c=F('role/'+r,'VERTICAL',6);A(c,T(r,12,'Medium','color/muted'));const s=sel(PRI[p]);A(c,s);W(s,200);A(rr,c)}
const ag=F('aging','HORIZONTAL',8);ag.counterAxisAlignItems='CENTER';const agS=sel('5 min');A(ag,T('Waiting work moves up one level every',13,'Regular','color/text'),agS,T('so nothing waits forever.',13,'Regular','color/muted'));W(agS,110);A(rc,ag);
const ra=F('role-actions','HORIZONTAL',8);A(ra,btn('Save defaults','Primary'),btn('Cancel','Ghost'));A(rc,ra);
A(content,T('Updated 3 s ago · refreshes every 5 s while this page is open. Members and viewers don’t see this page; their own chat shows its place in the queue.',12,'Medium','color/muted',1200));
// size frame
body.primaryAxisSizingMode='AUTO';
const H=Math.ceil(body.y+body.height+40);fr.resize(1440,H);
const la=fr.findOne(n=>n.name==='aquarium-launcher');if(la){la.x=1440-88;la.y=H-88}
// priority popover

const pop=F('priority-menu','VERTICAL',2,[8,8,8,8],'color/surface-2',12,true);
pop.effects=[{type:'DROP_SHADOW',color:{r:0,g:0,b:0,a:0.45},offset:{x:0,y:8},radius:24,spread:0,visible:true,blendMode:'NORMAL'}];
A(pop,T('Priority for this request',12,'Semi Bold','color/muted'));
for(const p of [1,2,3,4,5]){const o=F('option','HORIZONTAL',8,[8,10,8,10],p===2?'color/surface':null,8);o.counterAxisAlignItems='CENTER';A(o,T(PRI[p],13,p===4?'Semi Bold':'Regular'),T(p===4?'Viewer default ✓':'',12,'Medium','color/accent'));A(pop,o);W(o,236)}
A(pop,T('Only this request moves. Ada’s role default stays 4.',12,'Medium','color/muted',236));
fr.appendChild(pop);pop.layoutPositioning='ABSOLUTE';const at=adaSel.absoluteTransform,ft=fr.absoluteTransform;pop.x=at[0][2]-ft[0][2];pop.y=at[1][2]-ft[1][2]+adaSel.height+6;
return {id:fr.id,h:H,pop:pop.id};

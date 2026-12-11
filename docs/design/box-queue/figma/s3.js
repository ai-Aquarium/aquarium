// patch capacity card in both desktop frames
for(const fr of page.children.filter(n=>n.name.startsWith('work queue — desktop'))){
 const strip=fr.findOne(n=>n.name==='summary');strip.counterAxisAlignItems='MIN';for(const c of strip.children)c.layoutSizingVertical='FILL';
 const cr=fr.findOne(n=>n.name==='capacity-row');cr.layoutSizingHorizontal='FILL';
 const capT=fr.findOne(n=>n.name==='stat/capacity').children.at(-1);capT.layoutSizingHorizontal='FILL';}
for(const n of [...page.children])if(['chat — waiting in queue','work queue — states','work queue — notes'].includes(n.name))n.remove();
// chat chip
const ch=F('chat — waiting in queue','VERTICAL',16,[24,24,24,24],'color/bg',0);page.appendChild(ch);ch.x=0;ch.y=1900;W(ch,800);
A(ch,T('agent-home chat while the box is full',12,'Semi Bold','color/muted'));
const um=F('user-message','HORIZONTAL',0,[10,14,10,14],'color/surface-2',16);A(ch,um);um.layoutAlign='MAX';A(um,T('What’s on my calendar today?',14));
const chip=F('queue-chip','HORIZONTAL',10,[10,14,10,14],'color/attention-bg',12,true);chip.counterAxisAlignItems='CENTER';A(ch,chip);FILL(chip);
const ck=(await figma.getNodeByIdAsync('2:63')).createInstance();ck.resize(16,16);
const ctext=F('chip-text','VERTICAL',2);A(ctext,T('Waiting in queue · position 3 of 6',14,'Semi Bold','color/warn-text'),T('Aquarium is running 4 things at once. This starts by itself when one finishes; you can keep typing.',12,'Medium','color/muted',520));
A(chip,ck,ctext);ctext.layoutGrow=1;A(chip,btn('Cancel','Ghost'));
const comp=(await figma.getNodeByIdAsync('4:36')).createInstance();A(ch,comp);FILL(comp);
A(ch,T('WhatsApp / Telegram (sent once, only if the wait passes 10 s)',12,'Semi Bold','color/muted'));
const wa=F('gateway-reply','HORIZONTAL',0,[10,14,10,14],'color/surface',16,true);A(ch,wa);A(wa,T('Aquarium is busy right now. Your message is #3 in the queue and will start by itself — no need to send it again.',14,'Regular','color/text',520));
// states
const st=F('work queue — states','HORIZONTAL',24,[24,24,24,24],'color/bg',0);page.appendChild(st);st.x=900;st.y=1900;
const mk=async(id,label,texts)=>{const col=F('state','VERTICAL',8);A(col,T(label,12,'Semi Bold','color/muted'));const i=(await figma.getNodeByIdAsync(id)).createInstance();A(col,i);const ts=i.findAll(n=>n.type==='TEXT');for(const t of ts)await figma.loadFontAsync(t.fontName);texts.forEach((x,k)=>{if(ts[k]&&x!==null)ts[k].characters=x});A(st,col);return ts.map(t=>t.characters)};
const e=await mk('16:133','Empty — nothing waiting',['Nothing is waiting','All 4 slots are free, so new work starts straight away.']);
const l=await mk('52:132','Loading',[]);
const er=await mk('16:143','Error — keeps last good list',['Couldn’t load the queue','The list below may be out of date. Aquarium keeps trying every 5 s.']);
// notes
const no=F('work queue — notes','VERTICAL',8,[24,24,24,24],'color/surface',16,true);page.appendChild(no);no.x=4060;no.y=0;W(no,520);
const L=['Work queue — notes','1. Owner/admin only (/queue). Members and viewers get /not-available; their own chat shows only its position.','2. Order: priority 1 first; same level → watched chats first, then longest waiting. Waiting work moves up 1 level every aging interval (default 5 min).','3. Priority menu changes only that request. Role defaults apply to new work only.','4. Running work is never paused or cancelled here; use the chat’s Stop or the card controls.','5. Cancel asks to confirm; the person’s chat says an admin cancelled it while waiting.','6. Capacity −/+ 1–20, default 4; Save is busy-stated and can’t be pressed twice. Every change is audited.','7. Polls every 5 s while visible; keeps the last good list on error; loading skeleton on first load.','8. Back: Settings button + breadcrumb. Responsive 1440 / 768 (cards like phone) / 390.','9. A turn waiting for a person (approval, question) gives up its slot and rejoins at the head of its level when answered.'];
L.forEach((x,k)=>A(no,T(x,k?13:16,k?'Regular':'Semi Bold',k?'color/text':'color/text',472)));
return {chip:ch.id,states:st.id,notes:no.id,e,l,er};

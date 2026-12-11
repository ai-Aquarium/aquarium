for(const n of [...page.children])if(n.name==='work queue — desktop — cancel confirm')n.remove();
const d1=page.children.find(n=>n.name==='work queue — desktop');
const fr=d1.clone();page.appendChild(fr);fr.name='work queue — desktop — cancel confirm';fr.x=1540;fr.y=0;
fr.findOne(n=>n.name==='priority-menu').remove();
const sc=figma.createRectangle();sc.name='scrim';sc.resize(1440,fr.height);sc.fills=[{type:'SOLID',color:{r:11/255,g:13/255,b:18/255},opacity:0.72}];fr.appendChild(sc);sc.layoutPositioning='ABSOLUTE';sc.x=0;sc.y=0;
const dlg=(await figma.getNodeByIdAsync('16:161')).createInstance();fr.appendChild(dlg);dlg.layoutPositioning='ABSOLUTE';
const txt=dlg.findAll(n=>n.type==='TEXT'&&n.parent===dlg);
for(const t of dlg.findAll(n=>n.type==='TEXT'))await figma.loadFontAsync(t.fontName);
txt[0].characters='Cancel Priya’s waiting request?';
txt[1].characters='“Sales pipeline questions” won’t run. Priya’s chat will say an admin cancelled it while it was waiting, and she can send it again.';
const bs=dlg.findAll(n=>n.type==='INSTANCE'&&n.name==='button');
if(bs[0])bs[0].setProperties({'Label#3:0':'Keep waiting'});if(bs[1])bs[1].setProperties({'Label#3:0':'Cancel request'});
dlg.x=520;dlg.y=1020;
// highlight Priya's cancel button as pressed source
return {id:fr.id,texts:txt.length,btns:bs.length};

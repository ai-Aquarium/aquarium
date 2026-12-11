const VARS={};for(const v of await figma.variables.getLocalVariablesAsync())VARS[v.name]=v;
for(const s of ['Regular','Medium','Semi Bold','Bold'])await figma.loadFontAsync({family:'Inter',style:s});
const P=(tok)=>{const v=VARS[tok];const b={type:'SOLID',color:{r:0,g:0,b:0}};return v?figma.variables.setBoundVariableForPaint(b,'color',v):b};
const T=(c,size=13,style='Regular',tok='color/text',w)=>{const t=figma.createText();t.fontName={family:'Inter',style};t.fontSize=size;t.characters=c;t.fills=[P(tok)];if(w){t.textAutoResize='HEIGHT';t.resize(w,t.height)}return t};
const F=(name,dir='VERTICAL',gap=0,pad=[0,0,0,0],fill=null,r=0,stroke=false)=>{const f=figma.createFrame();f.name=name;f.layoutMode=dir;f.itemSpacing=gap;f.paddingTop=pad[0];f.paddingRight=pad[1];f.paddingBottom=pad[2];f.paddingLeft=pad[3];f.fills=fill?[P(fill)]:[];f.cornerRadius=r;f.primaryAxisSizingMode='AUTO';f.counterAxisSizingMode='AUTO';if(stroke){f.strokes=[P('color/border')];f.strokeWeight=1}return f};
const A=(p,...cs)=>{for(const c of cs)p.appendChild(c);return p};
const W=(n,w)=>{n.layoutSizingHorizontal='FIXED';n.resize(w,n.height);return n};
const FILL=(n)=>{n.layoutSizingHorizontal='FILL';return n};
const setPill=await figma.getNodeByIdAsync('3:39'),setBtn=await figma.getNodeByIdAsync('3:23'),setAlert=await figma.getNodeByIdAsync('15:266');
const selMain=(await figma.getNodeByIdAsync('24:1258')).mainComponent;
const pill=(label,tone)=>{const i=setPill.children.find(c=>c.name==='Tone='+tone).createInstance();i.setProperties({'Label#3:10':label});return i};
const btn=(label,kind='Secondary')=>{const i=setBtn.children.find(c=>c.name==='Kind='+kind).createInstance();const p={'Label#3:0':label};p['Show icon#3:5']=false;i.setProperties(p);return i};
const sel=(v)=>{const i=selMain.createInstance();i.findOne(n=>n.type==='TEXT').characters=v;return i};
const alert=(text,tone='Info')=>{const i=setAlert.children.find(c=>c.name==='Tone='+tone).createInstance();i.setProperties({'Text#15:31':text});return i};
const icon=async(name,size=16)=>{const c=figma.root.findOne?null:null;const comp=(await figma.getNodeByIdAsync('2:2')).findOne(n=>n.type==='COMPONENT'&&n.name==='icon/'+name);const i=comp.createInstance();i.resize(size,size);return i};
let page=figma.root.children.find(p=>p.name==='Inner — Work queue');
if(!page){page=figma.createPage();page.name='Inner — Work queue'}
await page.loadAsync();
const PRI={1:'1 · Highest',2:'2 · High',3:'3 · Normal',4:'4 · Low',5:'5 · Lowest'};

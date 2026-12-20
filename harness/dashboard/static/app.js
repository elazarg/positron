'use strict';
const $ = id => document.getElementById(id);
const icons = {
  map:'M4 3h6v6H4zM14 15h6v6h-6zM4 15h6v6H4zM7 9v6M7 12h10v3',
  cpu:'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3',
  list:'M4 5h1m4 0h11M4 12h1m4 0h11M4 19h1m4 0h11',folder:'M3 5h7l2 2h9v12H3z',
  plus:'M12 5v14M5 12h14',chevron:'m6 9 6 6 6-6',first:'M5 5v14M19 5 9 12l10 7z',
  prev:'m15 5-7 7 7 7',next:'m9 5 7 7-7 7',play:'M6 4v16l13-8z',pause:'M8 4v16m8-16v16',
  expand:'M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6',pulse:'M2 12h5l3-8 4 16 3-8h5',
  chart:'M3 3v18h18M6 15l5-6 4 3 6-8',message:'M4 4h16v12H9l-5 4zM8 8h8m-8 4h5',
  arrow:'M4 12h16m-6-6 6 6-6 6',down:'M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',x:'m6 6 12 12M6 18 18 6',
  shuffle:'M3 6h4c4 0 6 12 10 12h4m-3-3 3 3-3 3M3 18h4l3-3m4-6 3-3h4m-3-3 3 3-3 3',
  check:'m4 12 5 5L20 6',lock:'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3M12 14v3',
  alert:'M12 3 2 21h20zM12 9v5m0 3v.1',mem:'M2 6h20v11H2zM6 10v3m4-3v3m4-3v3m4-3v3M6 17v2m4-2v2m4-2v2m4-2v2',
  link:'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2'
};
const icon = (key,cl='') => `<svg class="ico ${cl}" viewBox="0 0 24 24" aria-hidden="true"><path d="${icons[key]}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach(e=>e.outerHTML=icon(e.dataset.icon));
const esc = s => String(s??'').replace(/[&<>"']/g, t=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[t]));
const num = n => typeof n==='number'?n.toLocaleString('en-US'):hex(n);
const hex = n => Number.isFinite(n)?'0x'+n.toString(16).padStart(8,'0'):/^-?0x[0-9a-f]+$/i.test(n)?n:'—';
const bytes = n => !Number.isFinite(n)?'—':n>=1048576?+(n/1048576).toFixed(2)+' MiB':n>=1024?+(n/1024).toFixed(2)+' KiB':n+' B';
const ms = t => {
  const n=Math.round(Math.max(t,0)*1000);
  return [Math.floor(n/60000),Math.floor(n/1000)%60].map(v=>String(v).padStart(2,'0')).join(':')+'.'+String(n%1000).padStart(3,'0');
};
const priv = v => ({0:'U',1:'S',3:'M'}[v]||'—');
const tag = (txt,cl='blue')=>`<span class="tag ${cl}">${esc(txt)}</span>`;
const panel = (name,symbol,inside,extra='')=>`<section class="panel ${extra}"><div class="section-head"><h2>${icon(symbol)}${name}</h2></div>${inside}</section>`;
const empty = msg=>`<div class="empty">${esc(msg)}</div>`;
const kv = (key,val)=>`<div class="kv"><span>${esc(key)}</span><code>${esc(val)}</code></div>`;
const table = (columns,rows)=>`<div class="tablewrap"><table><thead><tr>${columns.map(x=>`<th>${x}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
const frame=0x80804000,reserve=0x80900000,stream=0x80800000,mail=0x80414000;
const tone = name => getComputedStyle(document.documentElement).getPropertyValue('--px-'+name).trim();
const colors = {green:tone('confirmed'),blue:'#82b8ff',violet:'#baa0ff',amber:tone('attention'),red:tone('fault'),muted:'#8495a9'};
let library=[], owned=null, token, readonly=true, session, rows=[], cursor=0, offset=0, hardware, model;
let tab='overview', following=false, playing=false, generation=0, busy='', lastLoad=0, playTimer, restart=false;
const clock = i=>rows[i]?rows[i].t:0;
const closed = ()=>['rig closed','session aborted'].includes(rows.at(-1)?.args?.text)&&!rows.at(-1)?.args?.source;
const exchange = ()=>session?.kind==='exchange';
const live = ()=>session?.control || (session?.id.startsWith('run/') && !closed() && session.age<6);
const important = r=>r.name==='trap'||!r.ok||r.name==='route'||r.name==='run'||r.name==='note'||
   ['prepare','activate','ack','finalize'].includes(r.name)||(r.name==='sysreg'&&r.args.rw==='w');
const dosFault = r=>['Kernel rejected','session aborted','DOS observer failed','DOS observer unavailable','DOS revision mismatch',
  'DOS operator timeout','DOS intervention failed','DOS rule rejected','DOS receipt mismatch',
  'DOS rule removal failed','DOS rule withdrawn','DOS discovery stopped'].includes(r.args.text);
const fault = r=>r.args.text==='Live optimization'&&r.args.state?.event==='rejected'||r.name==='trap'||!r.ok||r.args.action==='refused'||r.args.text==='user fault'||dosFault(r);
const idle = r => r.ok&&(r.name==='tick'&&r.dir==='evt'||r.name==='peek'||r.name==='poke'||['Unix provider sample','DOS drive sample','DOS decision sample'].includes(r.args.text));
const failureLabel = r=>r.outcome==='refused'?'Refused':'Unknown outcome';
function role(r,prior){
  const a=r.args, p=a.regs||{};
  if (exchange()) {
    if (p.a0===stream && a.hart===1) return 'Producer';
    if (p.a0===stream) return a.hart===3?'Replacement':'Consumer';
    if (p.a0===mail) return 'Planner';
    if (p.a0===0x80a00000) return 'Candidate';
    if (p.a0===0x80424000||p.a0===0x80416000) return 'Buffer job';
    if (p.a0===reserve||p.a0===frame) return 'Write probe';
    if (prior==='Write probe') return a.hart===1?'Producer':'Consumer';
  }
  if (session.kind==='servo') return ['Gate','Clock','Fixed worker','Learner'][a.hart]||'Worker';
  if (session.kind==='dos') return a.hart===3?'Decision relay':'DOS drive';
  if (session.kind==='unix') return 'User relay';
  return prior||'Worker';
}
function reduce(end) {
  const m={cpu:[],routes:new Map(),drivers:new Map(),io:new Map(),points:[],events:[],notes:[],faults:[],
    kernels:[],learning:new Map(),discoveries:new Map(),programs:new Map(),pending:new Map(),messages:[],calls:[],commands:0,ticks:0,reads:0,writes:0,
    hw:hardware&&hardware.seq<=rows[end]?.seq?hardware:null,stages:{}};
  const cpu=i=>m.cpu[i]??=( {id:i,registers:{},state:'Unknown'} );
  for(let i=0;i<=end;i++){
    const r=rows[i],a=r.args,v=r.result;
    if(r.dir==='cmd')m.commands++;
    if(important(r))m.events.push(i);
    if(fault(r))m.faults.push(i);
    if(!r.ok)continue;
    if(r.name==='hello'&&v){
      m.hello=v;m.period=v.tick_us;
      for(let j=0;j<Math.min(64,v.nharts);j++)cpu(j);
    }
    if(r.name==='tick'&&r.dir==='evt'){
      m.ticks++;m.tick=i;
      for(const c of m.cpu)if(c&&c.state!=='Trapped')c.state=a.running_mask&(1<<c.id)?'Running':'Parked';
    }
    if(r.name==='tick'&&r.dir==='cmd')m.period=v;
    if(r.name==='route')m.routes.set(a.vec,{...a.target,vector:r.vector,i});
    if(r.virtio)m.io.set(a.addr,{...r.virtio,i});
    if(Number.isInteger(a.hart)&&a.hart>=0&&a.hart<64){
      const c=cpu(a.hart);
      if(r.name==='run'){
        c.role=role(r,c.role);c.state='Running';c.pc=a.pc;c.priv=a.priv;c.entry=i;
        if(c.role==='Planner')m.stages.plan=i;
        if(c.role==='Candidate')m.stages.test=i;
        if(c.role==='Replacement')m.stages.promote??=i;
        if(c.role==='Buffer job')m.stages.give=i;
      }
      if(r.name==='park'||r.name==='regs'||r.name==='trap'){
        const regs=a.snapshot||v;
        if(regs){c.pc=regs.pc;c.priv=regs.priv;c.snap=i;}
        if(r.name==='park')c.state='Parked';
        if(r.name==='trap'){c.state='Trapped';c.fault=i;if(a.cause===7)m.stages.block=i;}
      }
      if(r.name==='sysreg')c.registers[a.csr]={value:v,i};
    }
    if(r.name==='poke')m.writes+=a.data?.len||0;
    if(r.name==='peek')m.reads+=a.length||0;
    if(r.sample){m.sample=r.sample;m.stages.start??=i}
    if(r.metric?.passes!=null)m.passes=r.metric.passes;
    const verified=r.sample?.verified??r.metric?.verified;
    if(verified!=null)m.points.push({i,t:r.t,y:verified});
    if(r.name==='note'){
      const x=a.inventory;
      if(x?.item)m.drivers.set(x.item,{...x,i});
      if(a.world?.harts)for(const [name,j] of Object.entries(a.world.harts))if(m.cpu[j])m.cpu[j].role=name;
      if(a.source==='controller'&&a.state?.request!=null&&a.text?.startsWith('DOS ')){
        m.lastDos=i;
        const d=a.state;
        if(d.polls!=null){
          const p=m.discoveries.get(d.launch)||{tests:0};
          if(a.text==='DOS input measured')p.tests++;
          if(a.text==='DOS state located')p.located=i;
          m.discoveries.set(d.launch,{...p,...d,i});
        }
        if(a.text==='DOS file accepted')m.delivered=(m.delivered||0)+1;
        if(a.text==='DOS EXEC requested')m.launches=(m.launches||0)+1;
      }
      if(a.state?.rule&&a.text?.startsWith('DOS ')){
        const d=a.state;
        const entry=m.programs.get(d.launch)||{start:i};
        if(a.text==='DOS rule kept'||a.text==='DOS rule restored')entry.saved=i;
        if(a.text==='DOS decision acknowledged')entry.ack=i;
        if(a.text==='DOS interface closed')entry.closed=i;
        m.programs.set(d.launch,{...entry,...d,i});
      }
      if(a.text==='Mission evidence'||a.text==='Mission ended')m.mission=a.state;
      if(a.text==='DOS EXEC requested')m.screen=null;
      if(a.state?.assessment&&a.text?.startsWith('DOS '))m.screen=a.state;
      if(a.text==='session aborted')m.aborted=true;
      if(a.text==='Synthesis client connected')m.synthesis=true;
      if(a.text==='Synthesis client served')m.completed=a.completed;
      if(a.text==='Comparison started')m.strategy=a.mode;
      if(a.text==='Kernel installed'&&a.state)m.kernels.push({...a.state,strategy:m.strategy,i});
      if(a.text==='Client connected')m.client=a.calls;
      if(a.text==='Client served')m.served=a;
      if(a.text==='Live optimization'&&a.state){
        const d=a.state, history=m.learning.get(d.layer)||[];
        history.push({...d,i});
        m.learning.set(d.layer,history);
      }
      if(a.text==='DOS drive sample'){
        m.dos=a;m.provider=i;
        m.calls.push({i,t:r.t,y:a.read+a.written});
      }
      if(a.text==='Unix provider sample'||a.text==='Unix session ended'){
        m.unix=a;m.provider=i;
        m.calls.push({i,t:r.t,y:a.calls??Object.values(a.syscalls||{}).reduce((x,y)=>x+y,0)});
        if(a.provider)m.revision={active:a.provider,revision:a.revision};
      }
      if(a.text==='provider change')m.revision=a;
      if(a.text==='fulfillment pending')m.pending.set(a.id,a);
      if(a.text==='fulfillment resolved')m.pending.delete(a.id);
      if(!idle(r)&&a.text!=='rig closed'&&a.action!=='status')m.notes.push(i);
      if(a.message||a.source||a.text==='provider change'||a.text==='controller reply'||String(a.text).startsWith('fulfillment ')){
        m.latest=i;m.messages.push(i);
        if(a.state&&typeof a.state==='object')m.report=i;
      }
      if(a.action==='tuned')m.stages.tune=i;
    }
  }
  m.cpu=m.cpu.filter(Boolean);
  for(const c of m.cpu){
    c.regions=[];
    for(const reg of ['pmpcell','pmpshared','pmpio']){
      const x=c.registers[reg],v=x?.value;
      if(!v)continue;
      const base=v-v%64, size=2**(v%64);
      c.regions.push({base,size,i:x.i,name:reg,perm:reg==='pmpcell'?'RWX':'RW'});
    }
    for(const driver of m.drivers.values())if(driver.evidence?.entries?.includes(rows[c.entry]?.args.pc))
      c.role=driver.item==='virtio-net-reflex'?'VirtIO net':driver.item==='http-wiring'?'HTTP server':driver.item;
    if(m.unix&&c.entry!=null)c.role='User relay';
  }
  m.running=m.cpu.filter(c=>c.state==='Running').length;
  m.verified=m.points.at(-1)?.y;
  m.planned=m.sample?m.sample.certified.toString(2).split('1').length-1:0;
  return m;
}
function describe(r){
  const a=r.args;
  if(!r.ok)return r.name+' · '+failureLabel(r)+' · '+(r.error||'request failed');
  switch(r.name){
    case 'hello':return 'Gate connected · '+(r.result?.nharts??'?')+' harts';
    case 'session':return 'Recording opened';
    case 'note':
      if(a.state?.request!=null&&a.text?.startsWith('DOS ')){
        const d=a.state;
        return ['#'+d.request,a.text.slice(4),d.role,d.revision?.slice(0,10),
          d.elapsed_ms!=null?num(d.elapsed_ms)+' ms':'',d.samples?num(d.samples)+' samples':'',
          d.failures?num(d.failures)+' failures':'',
          d.site!=null?'poll '+hex(d.site):'',
          d.step?num(d.step)+' px per input':'',
          d.matches!=null?num(d.matches)+' matches · '+num(d.disagreements)+' disagreements':'',
          d.rule?'g'+d.generation+' · '+d.rule.slice(0,10):'',
          d.changed?num(d.changed)+' changed':'',d.evaluations?num(d.evaluations)+' RV64 runs':''].filter(Boolean).join(' · ');
      }
      if(a.text?.startsWith('Kernel ')&&a.state){
        const d=a.state;
        return a.text+' · '+num(d.calls)+' calls · '+hex(d.mask)+(d.fused?' · fused':'')+
          (d.median_ns!=null?' · '+micros(d.median_ns):'');
      }
      if(a.text==='Live optimization'&&a.state){
        const d=a.state;
        return d.layer+' · '+num(d.calls)+' calls · '+d.profile+' → '+d.next+' · '+d.event+
          (d.median_ns!=null?' · '+micros(d.median_ns):'')+(d.admission?' · proposal '+d.admission:'');
      }
      if(a.text==='provider change')return 'Provider revision '+a.revision+' · '+a.action;
      if(a.text==='fulfillment pending')return 'PID '+a.pid+' waiting for '+a.kind;
      if(a.text==='fulfillment resolved')return a.kind+' · '+a.outcome+' in '+(a.elapsed_us/1000).toFixed(1)+' ms';
      if(a.text==='controller reply')return 'System call '+a.nr+' · '+a.outcome;
      if(a.text==='user context moved')return 'PID '+a.pid+' · hart '+a.previous+' → '+a.hart;
      if(a.inventory?.item)return 'Installed · '+a.inventory.item;
      return a.message|| (a.text==='exchange observation'?'Exchange · '+a.action:a.text)||'Controller note';
    case 'trap':return 'Hart '+a.hart+' · '+(a.cause_name||'trap '+a.cause)+' at '+hex(a.tval);
    case 'route':return r.vector+' → '+a.target.kind+(a.target.pc?' '+hex(a.target.pc):'');
    case 'run':return 'Hart '+a.hart+' · '+role(r)+' started at '+hex(a.pc);
    case 'park':return 'Hart '+a.hart+' parked';
    case 'regs':return 'Hart '+a.hart+' register snapshot';
    case 'sysreg':return 'Hart '+a.hart+' · '+a.csr+(a.rw==='w'?' ← ':' → ')+hex(r.result);
    case 'peek':return r.sample?num(r.sample.verified)+' frames verified':'Read '+bytes(a.length)+' at '+hex(a.addr);
    case 'poke':return 'Write '+bytes(a.data?.len)+' at '+hex(a.addr);
    case 'tick':return a.running_mask!=null?'Heartbeat · running mask '+hex(a.running_mask):'Watchdog set to '+a.period_us+' µs';
    default:return r.name.replaceAll('_',' ');
  }
}

function blocks(m) {
  if(exchange())return [
    ['Control page',stream,4096,'violet'],['Shared frame',frame,16384,'green'],
    ['Spare buffer',reserve,16384,'amber'],['Plan mailbox',mail,4096,'blue']
  ].map(([label,addr,size,color])=>({label,addr,size,color,owners:m.cpu.filter(c=>c.regions.some(z=>addr>=z.base&&addr+size<=z.base+z.size))}));
  const entries=[...m.drivers.values()].filter(d=>d.item!=='uart');
  let items=entries.map(d=>({label:d.item.replace('virtio-net-reflex','VirtIO net').replace('http-wiring','HTTP service').replace('-ring-v1',' ring'),
    addr:d.evidence?.regions?.[0]?.addr,i:d.i,owners:m.cpu.filter(c=>d.evidence?.entries?.includes(rows[c.entry]?.args.pc))}));
  if(!items.length){
    const map=new Map();
    for(const c of m.cpu)for(const z of c.regions)if(z.name!=='pmpcell'){
      if(!map.has(z.base))map.set(z.base,{label:z.name==='pmpio'?'I/O grant':'Shared grant',addr:z.base,size:z.size,i:z.i,owners:[]});
      map.get(z.base).owners.push(c);
    }
    items=[...map.values()];
    if(m.dos)for(const b of items)b.label=b.label==='I/O grant'?'Drive cache':'Drive mailbox';
  }
  if(!items.length&&m.unix)items=m.cpu.filter(c=>c.entry!=null).map(c=>({
    label:'Relay mailbox',addr:rows[c.entry].args.regs?.a0,i:c.entry,owners:[c]}));
  if(!items.length)items=[...m.routes.values()].slice(0,4).map(z=>({label:z.vector,addr:z.pc,i:z.i,owners:[]}));
  if(!items.length)items=[{label:'Control port',addr:m.hello?.gate_start,owners:[]}];
  return items.slice(0,4).map((b,i)=>({...b,color:['violet','green','amber','blue'][i]}));
}
function diagram(m){
  const h=m.cpu;
  if(!h.length)return empty('Waiting for the first machine record…');
  const col=858/Math.max(4,h.length),mem=blocks(m),mw=858/mem.length;
  const cx=i=>440+(i-(h.length-1)/2)*col, bx=i=>11+(i+.5)*mw;
  const rect=(x,y,w,height,r,fill,stroke,cl='')=>`<rect x="${x}" y="${y}" width="${w}" height="${height}" rx="${r}" fill="${fill}" stroke="${stroke}" class="${cl}"/>`;
  const txt=(x,y,text,size=13,fill='#e8effa',extra='')=>`<text x="${x}" y="${y}" font-size="${size}" fill="${fill}" ${extra}>${esc(text)}</text>`;
  const dot=(x,y,c,r=3)=>`<circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>`;
  function node(type,id,label,inside){
    return `<g class="node" data-${type}="${id}" tabindex="0" role="button" aria-label="${esc(label)}"><title>${esc(label)}</title>${inside}</g>`;
  }
  function wire(d,color,on=true){
    return `<path d="${d}" stroke="${color}" stroke-opacity="${on?.57:.24}" stroke-width="1.6" fill="none"/>`+
      (on?`<path d="${d}" class="wire" fill="none" stroke-width="2.4" stroke="${color}"/>`:'');
  }
  let board='',connections='';
  const rail='#9cb5d4';
  const short=(s,n)=>s.length>n?s.slice(0,n-1)+'…':s;
  if(window.matchMedia('(max-width:580px)').matches||h.length>4){
    const count=Math.max(h.length,mem.length);
    const row=(i,n)=>92+(i+(count-n)/2)*76;
    board+=node('gate',0,'Inspect the gate',rect(7,5,360,40,7,'#17222e','#35495d','edge')+
      txt(19,30,'Gate v'+(m.hello?.gate_ver??'?')+' · M mode',14,rail)+
      txt(354,30,m.hello?.backend||'Machine port',13,rail,'text-anchor="end"'));
    h.forEach((c,i)=>{
      const y=row(i,h.length),run=c.state==='Running',color=run?colors.green:c.state==='Trapped'?colors.red:rail;
      board+=node('hart',c.id,'Hart '+c.id,rect(7,y-30,143,60,7,run?'#152529':'#18202b',run?'#366459':'#374556','edge')+
        txt(19,y-6,'H'+c.id+' · '+short(c.role||'CPU',11),14,'#edf4ff','class="sans" font-weight="600"')+
        dot(22,y+14,color)+txt(33,y+18,c.state,12,color)+txt(130,y+18,priv(c.priv),12,rail));
    });
    mem.forEach((b,i)=>{
      const y=row(i,mem.length),color=b.owners.length?colors[b.color]:rail;
      board+=node('region',i,b.label,rect(222,y-30,145,60,7,'#161f2a',color+'85','edge')+
        txt(234,y-6,short(b.label,16),14,'#edf4ff','class="sans" font-weight="600"')+
        txt(234,y+18,b.size?bytes(b.size):hex(b.addr),12,color));
      b.owners.forEach((c,k)=>{
        const from=row(h.indexOf(c),h.length)+(i-1.5)*9,to=y+(k-(b.owners.length-1)/2)*9,x=164+i*14;
        connections+=wire('M150 '+from+'H'+x+'V'+to+'H222',color,c.state==='Running')+dot(150,from,color)+dot(222,to,color);
      });
    });
    return '<svg class="compact" viewBox="0 0 374 '+(55+count*76)+'" role="group" aria-label="Machine and resources">'+connections+board+'</svg>';
  }
  board+=node('gate',0,'Inspect the gate',
    rect(28,15,824,46,8,'#17222e','#35495d','edge')+
    `<path d="M49 30l9-4 9 4v8q0 7-9 12-9-5-9-12zM54 37l3 3 6-7" stroke="#a9c5e9" stroke-width="1.8" fill="none"/>`+
    txt(80,44,'Gate v'+(m.hello?.gate_ver??'?'),17,'#eaf3ff','class="sans" font-weight="600"')+
    txt(184,43,'M-MODE',13,rail)+txt(440,43,m.hello?.backend||rows[0]?.args.backend,14,rail,'text-anchor="middle"')+
    txt(825,43,m.period?'Watchdog '+(m.period/1000)+' ms':'Machine port',14,rail,'text-anchor="end"'));
  h.forEach((c,i)=>{
    const x=cx(i),w=col-20,l=x-w/2,run=c.state==='Running',color=run?colors.green:c.state==='Trapped'?colors.red:'#8292a9';
    const name=c.role||(c.id===m.hello?.boot_hart?'Boot hart':'Idle');
    const short=name.length>16?name.slice(0,15)+'…':name;
    connections+=wire(`M${x} 61V98`,run?'#86b2e0':'#61768e',run)+dot(x,61,rail,2.7);
    let chip=rect(l,98,w,109,10,run?'#152529':'#18202b',run?'#366459':'#374556','edge');
    for(let j=-2;j<=2;j++)chip+=rect(x+j*8-2,94,4,4,1,'#425869','none');
    chip+=txt(l+15,122,'HART '+c.id,13,'#b7c5d7','letter-spacing="1"')+
          dot(l+w-17,117,color,4)+dot(l+w-17,117,color+'21',9)+
          txt(l+15,151,short,18,'#eff6fa','class="sans" font-weight="600"')+
          txt(l+15,181,c.state,14,color);
    if(c.priv!=null)chip+=txt(l+w-16,181,priv(c.priv)+' mode',13,'#aab9c9','text-anchor="end"');
    else chip+=txt(l+w-16,181,'—',13,'#8c9cb1','text-anchor="end"');
    board+=node('hart',c.id,'Hart '+c.id+' · '+name,chip);
  });
  mem.forEach((b,i)=>{
    const x=bx(i), w=mw-20, l=x-w/2, col=colors[b.color],ink=b.owners.length?col:'#7d8fa4';
    b.owners.forEach((c,k)=>{
      const from=cx(h.indexOf(c))+(i-1.5)*13,to=x+(k-(b.owners.length-1)/2)*16;
      const y=225+i*11,sign=Math.sign(to-from),r=Math.min(8,Math.abs(to-from)/2);
      connections+=wire(`M${from} 207V${y-r}Q${from} ${y} ${from+sign*r} ${y}H${to-sign*r}Q${to} ${y} ${to} ${y+r}V278`,col,c.state==='Running')+
        dot(from,207,col)+dot(to,278,col);
    });
    let box=rect(l,278,w,69,8,'#161f2a',ink+'85','edge');
    for(let j=0;j<4;j++)box+=rect(l+15+j*6,296,3.5,14,1,ink,'none');
    box+=txt(l+48,309,short(b.label,Math.floor((w-56)/8)),16,'#e4edf8','class="sans" font-weight="560"')+
         txt(l+15,331,b.size?bytes(b.size):hex(b.addr),13,ink)+
         txt(l+w-13,331,b.owners.length?b.owners.map(c=>'H'+c.id).join(' + '):'—',13,'#a3b2c6','text-anchor="end"');
    board+=node('region',i,b.label+' · '+hex(b.addr),box);
  });
  return `<svg viewBox="0 0 880 365" role="group" aria-label="Gate, processor harts and their resource grants">${connections}${board}</svg>`;
}
function controller(m) {
  const s=m.stages, can=session.control && !readonly, here=can&&following;
  const latest=rows[m.latest]?.args;
  const done=s.give!=null, all=m.sample&&m.planned===m.sample.count;
  let title='Monitoring the machine',detail=num(m.commands)+' gate commands · '+num(m.ticks)+' heartbeat events.';
  if(exchange()){
    if(!m.sample){
      title='Starting the stream';detail='Waiting for the first counter reading.';
    }else if(done){
      title='Buffer reassigned';
      detail='The second job owns the spare 16 KiB. '+(s.block!=null?'Hardware blocked a test write by the former owner.':'The stream can continue without the spare copy.');
    }else if(s.promote!=null){
      title='Replacement running';detail='The new worker has a separate grant for the frame.';
    }else if(s.block!=null&&rows[s.block].args.hart===1){
      title='Exclusive transfer';detail='Hardware blocked the producer’s test write while the consumer owned the frame.';
    }else if(s.test!=null){
      title='Testing a new worker';detail='The candidate is processing separate data while the original continues serving frames.';
    }else if(all){
      title='Ready for handoff';detail='Every input layout has an accepted write order. The spare 16 KiB can go to another job.';
    }else if(s.plan!=null){
      title='Checking write orders';detail='The guest validates each proposal before it can change a frame. If copying persists, try a replacement.';
    }else{
      title='Spare buffer in use';detail='Try a different write order to release the buffer without overwriting input too soon.';
    }
  }else if(m.mission){
    const v=m.mission,h=v.retired;
    title='Current contract · '+v.status;
    detail='Controller '+v.worker+' · '+v.revision+' · '+Object.entries(v.checks).map(([name,r])=>
      name+' '+r.status).join(' · ')+'. Earlier generations · '+h.failed+' failed, '+h.unknown+' unresolved.';
  }else if(m.screen){
    const v=m.screen;
    title=(v.scope==='rehearsal'?'Rehearsal':'Live screen')+' · '+v.assessment;
    detail='Launch '+v.launch+' · '+num(v.samples)+' screen samples · '+num(v.failures)+' observed '+(v.failures===1?'failure.':'failures.');
  }else if(m.synthesis){
    title=m.completed?'Comparison complete':m.aborted?'Comparison interrupted':'Generating native code';
    detail=(m.completed?num(m.completed)+' replies sent':'Testing '+m.strategy)+' · '+num(m.kernels.length)+
      ' programs installed. Select Controller to inspect each change on hart 1.';
  }else if(m.dos){
    title='MS-DOS 4.00 · '+(m.cpu[1]?.state==='Parked'?'Stopped':'Drive C:');
    detail='Hart 1 serves the disk for an external DOSBox-X PC. '+num(m.dos.hits)+' cache hits and '+
      num(m.dos.misses)+' misses. '+num(m.dos.denied)+' writes denied.';
    if(m.client){
      title=m.served?'Client served':m.learning.size?'Learning during service':'Measuring fixed service';
      detail=m.served?num(m.served.completed)+' replies sent. Adaptive pass included '+num(m.served.native)+
        ' RV64 decisions and '+num(m.served.reused)+' reused answers.':'One client reads sectors and requests decisions on a single connection.';
      if(m.learning.size)detail+=' Last tested · '+Array.from(m.learning,([name,h])=>name+' '+h.at(-1).profile).join(' · ')+'.';
    }
    if(m.programs.size){
      const p=Array.from(m.programs.values()).at(-1);
      detail='Hart 1 serves the disk. Hart 3 evaluates program decisions. Launch '+p.launch+
        ' · '+num(p.calls)+' calls · '+num(p.changed)+' confirmed changes in generation '+p.generation+'.';
    }
  }else if(m.unix){
    title=m.unix.exit_status!=null?'Session ended':'Unix provider';
    detail=m.unix.exit_status!=null?'The guest exited with status '+m.unix.exit_status+'.':
      (m.unix.tasks||[]).map(t=>'PID '+t.pid+' · '+t.program+(t.pending?' (waiting)':'')).join('   ');
  }else if(m.notes.length){
    title='Operator note';detail=describe(rows[m.notes.at(-1)]);
  }
  // Report the selected observation, even when an earlier stage succeeded.
  const current=rows[cursor];
  let state=done?'confirmed':'info';
  if(fault(current)){
    state='fault';
    title=!current.ok?failureLabel(current):current.name==='trap'?'Trap on hart '+current.args.hart:'Fault';
    detail=describe(current);
  }else if(m.aborted || m.mission?.status==='failed'){
    state='fault';
    if(m.aborted)title='Session aborted';
  }else if(['unknown','paused','blocked'].includes(m.mission?.status)){
    state='attention';
  }
  const steps=exchange()?[['Start the stream',s.start],['Plan writes',s.plan],['Test replacement',s.test],
                    ['Reassign buffer',s.give],['Verify protection',s.block]].filter(([,i])=>i!=null||!done)
                    .sort((a,b)=>(a[1]??Infinity)-(b[1]??Infinity)):
    (m.lastDos!=null?[['Files accepted',m.delivered||0],['Matched launches',m.launches||0],['Observed faults',m.faults.length]]:
      [['Gate commands',m.commands],['Installed routes',m.routes.size],['Observed faults',m.faults.length]])
      .map(([k,v])=>[k,undefined,v]);
  const progress=steps.map(([label,i,count],k)=>`<button class="step ${i!=null?'done':''}" ${i!=null?'data-record="'+i+'"':'disabled'}>
    <span class="stepmark">${i!=null?icon('check'):k+1}</span>${label}<small>${i!=null?'#'+rows[i].seq:count??''}</small></button>`).join('');
  const info=latest?`<div class="latest">${esc(describe(rows[m.latest]))} <button class="link" data-tab="decisions">History →</button></div>`:'';
  let actions='';
  if(can){
    const ops=done?(s.promote!=null?['watch','tune']:['watch']):['auto','plan','reclaim','replace','watch'];
    actions=ops.map((op,k)=>`<button data-op="${op}" class="${k?'':'primary'}" ${!here||busy?'disabled':''}>${op==='auto'?'Auto':op[0].toUpperCase()+op.slice(1)}</button>`).join('');
    if(!here)actions='<button data-follow>Follow live to control</button>';
  }else if(m.faults.length)actions=`<button data-record="${m.faults.at(-1)}">${icon('lock')} Inspect last fault ${icon('arrow')}</button>`;
  else actions='<button data-tab="trace">Inspect trace '+icon('arrow')+'</button>';
  return `<div class="px-monitor" data-tone="${state}">
            <div class="px-label">Now</div>
            <h3 class="px-title">${esc(title)}</h3>
            <p class="px-detail">${esc(detail)}</p>
            <div class="px-next"><div class="px-label">Next</div><div class="actionrow">${actions}</div></div>
          </div><div class="steps">${progress}</div>${info}`;
}

function telemetry(m){
  const isStream=m.points.length>0,unix=m.unix;
  const copy=m.sample?.layouts.reduce((sum,s)=>sum+s.full,0);
  const metrics=isStream?[
    ['Verified frames',m.verified,'green'],[m.passes!=null?'Buffer rewrites':'Full copies',m.passes??copy,'blue'],
    [m.sample?.error?'Error ticket':'Mismatches',m.sample?.error,m.sample?.error?'red':'']
  ]:m.dos?[
    ['Bytes read',m.dos.read,'green'],['Bytes written',m.dos.written,'blue'],['Cache hits',m.dos.hits,'']
  ]:unix?[
    ['System calls',unix.calls??Object.values(unix.syscalls||{}).reduce((a,b)=>a+b,0),'green'],
    ['Migrations',unix.migrations,'blue'],[unix.tasks?'Processes':'Total processes',unix.tasks?.length??(unix.forks??0)+1,'']
  ]:[['Commands',m.commands,'green'],['Bytes read',m.reads,'blue'],['Bytes written',m.writes,'']];
  $('metrics').innerHTML=metrics.map(([label,value,cl])=>`<div><small>${label}</small><div class="number ${cl}">${num(value)}</div></div>`).join('');
  const useCalls=m.calls.length>=2;
  const points=isStream?m.points:useCalls?m.calls:[];
  if(!isStream&&!useCalls){
    let y=0;
    for(let i=0;i<=cursor;i++)if(rows[i].dir==='cmd')points.push({i,t:rows[i].t,y:++y});
  }
  $('counter').textContent=isStream?'Verified frames':useCalls?(m.dos?'Disk traffic in bytes':'System calls'):'Port commands';
  const root=$('chart'),width=Math.max(250,root.clientWidth-32),height=155;
  if(points.length<2){root.innerHTML=empty('Waiting for two counter readings…');return;}
  const left=51,right=width-15,floor=126,end=clock(cursor)||.001;
  const peak=Math.max(1,points.at(-1).y);
  const x=t=>left+t/end*(right-left), y=v=>floor-v/peak*110;
  const compact=n=>n>=1000000?+(n/1e6).toFixed(1)+'M':n>=1000?+(n/1000).toFixed(1)+'k':String(Math.round(n));
  let g='<defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#4ae7b9" stop-opacity=".24"/><stop offset="1" stop-color="#4ae7b9" stop-opacity=".012"/></linearGradient></defs>';
  for(let j=0;j<=4;j++){
    const v=peak*(1-j/4),py=y(v);
    g+=`<path d="M${left} ${py}H${right}" stroke="#2b3541" stroke-dasharray="3 4"/><text x="${left-10}" y="${py+4}" text-anchor="end">${compact(v)}</text>`;
  }
  const ticks=Math.min(6,Math.floor((right-left)/78));
  for(let j=0;j<=ticks;j++){
    const t=end*j/ticks;
    g+=`<text x="${x(t)}" y="146" text-anchor="${j===ticks?'end':j?'middle':'start'}">${+(t.toFixed(end<1?3:2))}s</text>`;
  }
  const line=points.map(p=>x(p.t).toFixed(2)+','+y(p.y).toFixed(2)).join(' ');
  g+=`<polygon points="${x(points[0].t)},${floor} ${line} ${x(points.at(-1).t)},${floor}" fill="url(#area)"/>
    <polyline points="${line}" fill="none" stroke="#5ee3bc" stroke-width="2" stroke-linejoin="round"/>`;
  for(const [key,color] of [['test',colors.violet],['give',colors.amber]]){
    const i=m.stages[key];
    if(i==null)continue;
    const px=x(clock(i));
    g+=`<path d="M${px} 11V${floor}" stroke="${color}" stroke-opacity=".65" stroke-dasharray="4 4"/>
        <circle cx="${px}" cy="11" r="3.5" fill="${color}"><title>${key==='test'?'Shadow test':'Buffer handoff'}</title></circle>`;
  }
  const p=points.at(-1);
  g+=`<circle cx="${x(p.t)}" cy="${y(p.y)}" r="7" fill="#5ee3bc25"/><circle cx="${x(p.t)}" cy="${y(p.y)}" r="3.2" fill="#5ee3bc"/>`;
  root.innerHTML=`<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Cumulative ${$('counter').textContent.toLowerCase()} by elapsed time">${g}</svg><span class="tip" hidden></span>`;
  const svg=root.firstChild,tip=root.lastChild;
  function closest(ev){
    const t=(ev.clientX-svg.getBoundingClientRect().left-left)/(right-left)*end;
    return points.reduce((b,p)=>Math.abs(p.t-t)<Math.abs(b.t-t)?p:b);
  }
  svg.onpointermove=ev=>{
    const p=closest(ev);
    tip.textContent=ms(p.t)+' · '+num(p.y);tip.hidden=false;
    tip.style.left=Math.max(2,Math.min(width-tip.clientWidth+30,x(p.t)-35))+'px';
    tip.style.top=Math.max(0,y(p.y)-33)+'px';
  };
  svg.onpointerleave=()=>tip.hidden=true;
  svg.onclick=ev=>seek(closest(ev).i);
}
function activity(m){
  const list=m.events.filter(i=>!idle(rows[i])&&rows[i].args.action!=='status'&&rows[i].args.text!=='rig closed').slice(-5).reverse();
  $('events').innerHTML=list.map(i=>{
    const r=rows[i], txt=describe(r);
    const [symbol,cl]=fault(r)?['alert','amber']:r.name==='run'?['play','green']:r.name==='note'?['message','violet']:['cpu','blue'];
    return `<button class="entry" data-record="${i}" title="${esc(txt)}">${icon(symbol,cl)}<span class="evt">${esc(txt)}</span><time>${ms(r.t)}</time></button>`;
  }).join('')||empty('No state changes yet.');
}
function devices(m){
  const drivers=[], routes=[], grants=[], devices=[], paths=[];
  function link(i,name,detail,cl){
    return '<button class="'+cl+'" data-record="'+i+'"><b>'+esc(name)+'</b><span>'+esc(detail)+'</span></button>';
  }
  const add=(title,subtitle,how,i)=>drivers.push(`<tr ${i!=null?'data-record="'+i+'"':''}><td>${esc(title)}</td><td class="muted">${esc(subtitle)}</td><td>${tag(how,'green')}</td></tr>`);
  if(m.hello?.backend==='gateport-uart')add('UART','Control port','Connected',rows.findIndex(r=>r.name==='hello'));
  if(m.period)add('Machine timer',m.period/1000+' ms watchdog','Configured',m.tick);
  for(const d of m.drivers.values())if(d.item!=='uart'){
    const owner=m.cpu.find(c=>d.evidence?.entries?.includes(rows[c.entry]?.args.pc));
    add(d.item,owner?'Hart '+owner.id+' entry matched':'Operator inventory',owner?'Launched':'Declared',d.i);
  }
  for(const item of m.notes){
    const w=rows[item].args.world;
    if(w?.harts)for(const [name,h] of Object.entries(w.harts))add(name,'Hart '+h,'Declared',item);
  }
  if(exchange()&&m.stages.start!=null)add('Frame exchange','Shared memory','Observed',m.stages.start);
  if(m.dos)add('C: · FAT16','PC disk via FUSE',m.dos.read?'Observed':'Starting',m.provider);
  for(const p of m.programs.values())add('DOS launch '+p.launch,
    'Hart 3 · '+num(p.calls)+' calls',p.closed!=null?'Closed':p.rule==='local'?'Local':'RV64',p.i);
  if(m.unix)add('Unix provider','Host service','Observed',m.provider);
  for(const [n,r] of m.routes)routes.push(`<tr data-record="${r.i}"><td>${esc(r.vector)}</td><td>${esc(r.kind)}</td><td class="mono">${hex(r.pc)}</td><td>${priv(r.priv)}</td></tr>`);
  for(const c of m.cpu)for(const z of c.regions){
    grants.push(`<tr data-record="${z.i}"><td>H${c.id} · ${esc(c.role||'Hart')}</td><td class="mono">${z.name}</td><td class="mono">${hex(z.base)} – ${hex(z.base+z.size-1)}</td><td>${bytes(z.size)}</td><td>${tag(z.perm,'violet')}</td></tr>`);
  }
  for(const d of m.hw?.devices||[]){
    const address=d.reg?.[0]?.[0],v=m.io.get(address);
    const kind=v?({0:'Empty slot',1:'Network',2:'Block',3:'Console',4:'Entropy'}[v.device]||'VirtIO '+v.device):'';
    const wired=d.interrupts?.map(n=>m.routes.get(256+n)).find(Boolean);
    if(wired){
      const driver=Array.from(m.drivers.values()).find(item=>item.evidence?.routes?.some(route=>
        route.vec===rows[wired.i].args.vec&&route.pc===wired.pc));
      const chain=[link(v?.i??rows.findIndex(r=>r.seq===m.hw.seq),kind||d.path.split('/').pop(),hex(address),'blue'),
        link(wired.i,wired.vector,'Interrupt route','violet'),
        link(wired.i,wired.kind+(wired.priv!=null?' · '+priv(wired.priv)+' mode':''),hex(wired.pc),'amber')];
      if(driver){
        const cpu=m.cpu.find(c=>driver.evidence.entries?.includes(rows[c.entry]?.args.pc));
        chain.push(link(driver.i,driver.item,cpu?'Hart '+cpu.id+' entry matched':'Inventory','green'));
      }
      paths.push('<div class="route-path">'+chain.join(icon('arrow'))+'</div>');
    }
    devices.push(`<tr ${v||wired?'data-record="'+(v||wired).i+'"':''}><td>${esc(d.path)}</td><td class="mono">${esc(d.compatible?.join(' · '))}</td>
      <td class="mono">${hex(address)}</td><td>${esc(d.interrupts?.join(', ')||'—')}</td><td>${v?tag(kind):wired?tag('Routed','green'):tag('Listed','muted')}</td></tr>`);
  }
  return (paths.length?panel('Device interrupt paths','link',paths.join(''),'wide'):'')+
    panel('Drivers & services','cpu',drivers.length?table(['Interface','Evidence','State'],drivers):empty('No driver evidence at this position.'))+
    panel('Interrupt & exception routes','shuffle',routes.length?table(['Vector','Target','Entry','Mode'],routes):empty('No routes recorded at this position.'))+
    panel('Physical memory protection','lock',grants.length?table(['Hart','Register','Physical range','Size','Access'],grants):
      empty('No active PMP cells observed. The gate’s own protection is separate.'),'wide')+
    panel('Device tree · '+devices.length+' nodes','map',devices.length?table(['Node','Compatible','Base address','IRQ','Evidence'],devices):
      empty('No complete device tree was read at this position. Try the HTTP service recording to inspect its VirtIO bus.'),'wide');
}
const micros = ns=>Number.isFinite(ns)?(ns/1000).toFixed(1)+' µs':'—';
function learningPanel(m){
  if(!m.learning.size)return '';
  const lines=Array.from(m.learning,([layer,history])=>{
    const d=history.at(-1), recent=history.slice(-96);
    const bars=recent.map(v=>{
      const height=Math.min(100,Math.max(4,Math.log10(1+(Number(v.median_ns)||0)/1000)*24));
      const color=v.event==='rejected'?'red':v.profile==='advisor'?'violet':v.profile===v.best?'green':'amber';
      const label=esc(describe(rows[v.i]));
      return '<button data-record="'+v.i+'" aria-label="'+label+'" title="'+label+'"><span style="height:'+height+
        '%;background:'+colors[color]+'"></span></button>';
    }).join('');
    const costs=Object.entries(d.costs||{}).sort((a,b)=>a[1]-b[1]).map(([name,value])=>
      '<span>'+esc(name)+' <b>'+micros(value)+'</b></span>').join('');
    return '<div class="training"><div class="training-title">'+tag(layer)+'<strong>'+esc(d.profile)+' → '+esc(d.next)+
      '</strong><span>'+'Next · '+esc(d.event)+' · '+num(d.calls)+' calls · '+num(d.distinct)+' distinct inputs · '+
      num(d.hits)+' hits · median '+micros(d.median_ns)+' · peak '+micros(d.max_ns)+'</span></div>'+
      '<div class="windows">'+bars+'</div><div class="estimates">Estimated cost '+costs+'</div></div>';
  });
  return panel('Learning during service','pulse','<div class="training-guide">Last 96 windows · 8 calls each · median latency on a log scale'+
    ' · <span class="green">Lowest estimated cost</span> · <span class="amber">Other</span> · <span class="violet">Advisor</span> · Select a bar to inspect</div>'+
    lines.join(''),'wide');
}

function decisions(m){
  let status=kv('Session',session.id)+kv('Port commands',num(m.commands))+kv('Heartbeat events',num(m.ticks))+
             kv('Last sample',ms(clock(cursor)))+kv('Issues',num(m.faults.length));
  if(m.report!=null&&rows[m.report].args.text!=='Live optimization'){
    const state=rows[m.report].args.state;
    status=Object.entries(state).map(([k,v])=>kv(k,typeof v==='object'?JSON.stringify(v):v)).join('')+jumpLink(m.report,'Reported state')+status;
  }
  let detail='';
  if(exchange()&&m.sample){
    const s=m.sample;
    status=kv('Spare buffer',m.stages.give!=null?'Second job':m.stages.promote!=null?'Released by stream':'Stream worker')+
      kv('Original layouts accepted',m.planned+' of '+s.count)+kv('Verified frames',num(m.verified))+
      kv('Last error ticket',s.error||'None')+status;
    detail=panel('Original consumer · write orders','shuffle',table(['Layout','Full copies','In place','Peak scratch slots','Write order by tile'],s.layouts.map((v,i)=>
      '<tr><td>'+i+'</td><td>'+num(v.full)+'</td><td>'+num(v.inplace)+'</td><td>'+num(v.peak)+'</td><td class="mono">'+
      (s.certified&(1<<i)?v.order.join(' '):'No accepted order')+'</td></tr>')),'wide');
  }
  if(m.dos){
    const d=m.dos;
    status=kv('Drive C:',d.protected?'Write protected':'Writable')+kv('Read',bytes(d.read))+
      kv('Write grants',bytes(d.granted))+kv('Written',bytes(d.written))+kv('Denied requests',num(d.denied))+
      kv('Cache hits',num(d.hits))+kv('Cache misses',num(d.misses))+jumpLink(m.provider,'Last drive observation')+status;
  }
  if(m.programs.size){
    const link=i=>i==null?'—':'<button class="link" data-record="'+i+'">'+ms(clock(i))+'</button>';
    detail=panel('Program decisions · hart 3','cpu',table(
      ['Launch','Executable','Last rule','Calls','Changed in generation','Latest acknowledgment','Kept or restored','Max RV64 time'],
      Array.from(m.programs.values(),p=>'<tr><td>'+num(p.launch)+'</td><td class="mono">'+esc(p.revision.slice(0,10))+
        '</td><td class="mono">'+esc(p.rule.slice(0,10))+'</td><td>'+num(p.calls)+'</td><td>'+num(p.changed)+' · g'+num(p.generation)+
        '</td><td>'+link(p.ack)+'</td><td>'+link(p.saved)+'</td><td>'+(p.max_us==null?'—':num(p.max_us)+' µs')+'</td></tr>')),'wide');
  }
  if(m.discoveries.size){
    const address=x=>x==null?'—':hex(x);
    const entries=Array.from(m.discoveries.values(),p=>{
      const evidence=p.matches==null?'—':num(p.matches)+' / '+num(p.matches+p.disagreements);
      const state=p.phase==='stopped'?'Stopped':p.located!=null?'Located':p.step?'Tracking':'Testing';
      return '<tr data-record="'+(p.located??p.i)+'"><td>'+num(p.launch)+'</td><td>'+tag(state,state==='Stopped'?'amber':'blue')+
        '</td><td class="mono">'+address(p.site)+'</td><td>'+num(p.tests)+'</td><td>'+(p.step?num(p.step)+' px':'—')+
        '</td><td class="mono">'+address(p.player)+'</td><td class="mono">'+address(p.target)+'</td><td>'+evidence+
        '</td><td>'+(p.narrow==null?'—':num(p.narrow))+'</td></tr>';
    });
    detail=panel('Control discovery · BIOS','map',table(
      ['Launch','State','Poll site','Probes','Step','Player word','Target word','Screen matches','Two-word polls'],entries),'wide')+detail;
  }
  if(m.unix){
    const u=m.unix, rev=m.revision;
    status=kv('Provider',rev?.active??'Unknown')+kv('Revision',rev?.revision??'—')+
      kv('Migrations',u.migrations)+kv('Awaiting fulfillment',m.pending.size)+
      Object.entries(u.dispatches||{}).map(([h,count])=>kv('Hart '+h+' dispatches',num(count))).join('')+
      jumpLink(m.provider,'Last provider observation')+status;
    if(u.tasks)detail=panel('Guest processes','cpu',table(['PID','Program','Hart','State'],u.tasks.map(t=>
      '<tr><td>'+num(t.pid)+'</td><td>'+esc(t.program)+'</td><td>'+num(t.hart)+'</td><td>'+
      (t.pending?'Waiting':t.hart!=null?'Dispatched':'Ready')+'</td></tr>')),'wide');
  }
  function feed(items){
    return '<div class="messages">'+items.slice(-150).reverse().map(i=>{
      const r=rows[i],a=r.args,issuer=a.source||(a.action?'Controller':r.name==='note'?'Note':'Gate');
      return '<button class="entry" data-record="'+i+'">'+icon(fault(r)?'alert':'message',fault(r)?'amber':'violet')+
        '<span><b>'+esc(issuer)+'</b>'+esc(describe(r))+'</span><time>'+ms(r.t)+'</time></button>';
    }).join('')+'</div>';
  }
  const published=new Set(m.messages);
  const events=m.events.filter(i=>!published.has(i)&&!idle(rows[i])&&!['status','boot'].includes(rows[i].args.action)&&rows[i].args.text!=='rig closed');
  if(m.kernels.length){
    const entries=m.kernels.map(k=>{
      const shifts=Array.from({length:24},(_,i)=>i).filter(i=>k.mask&(1<<i));
      return '<tr><td>'+esc(k.strategy||'Drive')+'</td><td>'+num(k.calls)+'</td><td class="mono">'+shifts.join(', ')+
        '</td><td>'+tag(k.fused?'Drive':'Separate',k.fused?'green':'blue')+'</td><td>'+bytes((k.slot.length+k.decision.length)/2)+
        '</td><td><button class="link mono" data-record="'+k.i+'">'+esc(k.digest.slice(0,12))+'</button></td></tr>';
    });
    detail=panel('Generated code · hart 1','cpu',table(
      ['Strategy','After calls','XOR shifts','Decision','Code size','Code receipt'],entries),'wide')+detail;
  }
  return learningPanel(m)+panel('State at cursor','pulse','<div class="state">'+status+'</div>')+
    panel('Controller messages','message',m.messages.length?feed(m.messages):empty('No messages were published by this point. Select a decision below to inspect its evidence.'))+
    detail+panel('Recent decisions & events','list',events.length?feed(events):empty('No events yet.'),'wide');
}
let traceStart=0;
function trace(locate=false,page=0){
  const root=$('records'), scroll=root.scrollTop;
  const query=$('filter').value.toLowerCase(),cat=$('category').value,hide=$('noise').checked;
  const entries=[];
  rows.forEach((r,i)=>{
    if(cat==='fault'?!fault(r):cat&&r.dir!==cat)return;
    if(hide&&idle(r)&&!query&&!fault(r)&&!cat)return;
    if(query&&!((describe(r)+' '+JSON.stringify(r)).toLowerCase().includes(query)))return;
    entries.push(i);
  });
  $('matches').textContent=num(entries.length)+(entries.length===1?' record':' records');
  const near=entries.findIndex(i=>i>=cursor);
  const center=near<0?entries.length:near;
  const start=Math.max(0,Math.min(locate?center-200:traceStart+page*500,entries.length-500));
  traceStart=start;
  $('pages').hidden=entries.length<=500;
  $('older').disabled=start===0;$('newer').disabled=start+500>=entries.length;
  $('window').textContent=num(start+1)+' – '+num(Math.min(entries.length,start+500));
  root.innerHTML=entries.length?table(['Seq','Elapsed','Type','Verb','Details','Result'],entries.slice(start,start+500).map(i=>{
    const r=rows[i];
    return `<tr data-record="${i}" class="${cursor===i?'active-row':''}"><td class="mono">${r.seq}</td>
      <td class="mono muted">${ms(r.t)}</td><td>${tag(r.dir,({cmd:'blue',evt:'green',note:'violet'})[r.dir])}</td>
      <td class="mono">${esc(r.name)}</td><td class="msg">${esc(describe(r))}</td><td>${fault(r)?tag(!r.ok?failureLabel(r):dosFault(r)?'Check':'Trap','amber'):r.dir==='cmd'?tag('OK','green'):'—'}</td></tr>`;
  })):empty('No matching records. Try clearing filters or showing idle traffic.');
  if(locate){
    const selected=root.querySelector('.active-row')||root.querySelectorAll('tbody tr')[Math.min(center-start,entries.length-start-1)];
    if(selected)root.scrollTop=selected.offsetTop-root.querySelector('table').offsetTop-root.clientHeight/2;
  }else root.scrollTop=page?0:scroll;
}

function drawer(title,content){
  $('detail-title').textContent=title;
  $('detail').innerHTML=content;
  $('drawer').showModal();
  $('drawer').scrollTop=0;
}
function jumpLink(i,label){
  return i!=null?`<button class="entry" data-record="${i}">${icon('arrow','green')}<span>${esc(label)}</span><time>#${rows[i].seq}</time></button>`:'';
}
function recordDetail(i){
  const r=rows[i],a=r.args;
  seek(i);
  const regs=(a.snapshot||(r.name==='park'||r.name==='regs'?r.result:null));
  let content=`<p>${esc(describe(r))}</p><button id="copy-link" data-seq="${r.seq}">${icon('link')} Copy record link</button>`+
    kv('Elapsed',ms(r.t))+kv('Source',r.dir==='cmd'?'Operator command':r.dir==='evt'?'Gate event':'Transcript note');
  if(a.hart!=null)content+=kv('Hart',a.hart);
  if(r.name==='trap')content+=kv('Cause',a.cause_name||a.cause)+kv('Faulting instruction',hex(a.epc))+kv('Trap value',hex(a.tval));
  if(r.sample)content+='<h3>Frame counters</h3>'+kv('Produced',num(r.sample.ready))+kv('Completed',num(r.sample.done))+kv('Verified',num(r.sample.verified));
  if(regs?.x)content+='<h3>Captured registers</h3>'+kv('PC',hex(regs.pc))+kv('Privilege',priv(regs.priv))+
    '<details><summary>General registers</summary>'+regs.x.map((value,k)=>kv('x'+k,hex(value))).join('')+'</details>';
  const {t,sample,metric,vector,...raw}=r;
  drawer('#'+r.seq+'   '+r.name,content+'<h3>Decoded record</h3><pre>'+esc(JSON.stringify(raw,null,2))+'</pre>');
}
function inspectHart(id){
  const c=model.cpu.find(v=>v.id===id);
  drawer('Hart '+id+' · '+(c.role||'Processor'),kv('Observed state',c.state)+kv('Privilege',priv(c.priv))+
    kv('Last recorded PC',hex(c.pc))+kv('Address translation',c.registers.satp?.value===0?'Bare at last read':hex(c.registers.satp?.value))+
    '<p>Running instructions are not sampled continuously. The PC comes from a launch, a trap or a saved register snapshot.</p>'+
    jumpLink(c.entry,'Last launch')+jumpLink(c.snap,'Register snapshot')+jumpLink(c.fault,'Last trap')+
    '<h3>Active physical grants</h3>'+(c.regions.map(z=>jumpLink(z.i,z.name+' · '+hex(z.base)+' · '+bytes(z.size)+' · '+z.perm)).join('')||'<p>No explicit cell observed.</p>')+
    '<h3>Recorded registers</h3>'+Object.entries(c.registers).map(([name,x])=>kv(name,hex(x.value))).join(''));
}
function inspectRegion(index){
  const b=blocks(model)[index];
  let s=kv('Base',hex(b.addr))+(b.size?kv('Size',bytes(b.size)):'')+jumpLink(b.i,'Inspect evidence');
  if(exchange())s+='<h3>Physical grants</h3><p>Permission to access this region can be wider than logical ownership.</p>';
  for(const c of b.owners){
    const g=c.regions.find(z=>z.base<=b.addr&&b.addr<z.base+z.size);
    s+=jumpLink(g?.i??c.entry,'Hart '+c.id+' · '+(c.role||'Worker')+' · '+(g?.perm||'entry'));
  }
  if(model.sample&&b.addr===frame){
    s+='<h3>Original consumer counters</h3>'+table(['Layout','Copies','In place','Peak slots'],model.sample.layouts.map((stat,i)=>
      `<tr><td>${i}</td><td>${num(stat.full)}</td><td>${num(stat.inplace)}</td><td>${stat.peak}</td></tr>`));
    s+='<p>These counts freeze when a replacement takes over. The producer continues checking output.</p>';
  }
  drawer(b.label,s);
}
function inspectGate(){
  const v=model.hello||{};
  drawer('Machine gate',kv('Transport',v.backend)+kv('Gate version',v.gate_ver)+kv('Protocol version',v.proto_ver)+
    kv('Boot hart',v.boot_hart)+kv('Protected base',hex(v.gate_start))+kv('Protected span',bytes(v.gate_len||0))+
    kv('Recorded heartbeats',model.ticks)+kv('Control period',model.period?model.period/1000+' ms':'Unknown')+
    (model.hw?kv('Device tree model',model.hw.model)+model.hw.memory.map(z=>kv('RAM at '+hex(z.base),bytes(z.size))).join('')+
      model.hw.warnings.map(msg=>'<p>'+esc(msg)+'</p>').join(''):'')+
    '<h3>Port capabilities</h3><p>'+esc(rows[0]?.args.capabilities?.join(' · '))+'</p>'+jumpLink(model.tick,'Last heartbeat'));
}
function render(locate=false){
  if(!rows.length)return;
  model=reduce(cursor);
  const m=model, connected=live(), edge=following&&connected;
  $('name').textContent=m.unix?'Unix console':session.title;
  $('mode').className='badge '+(edge?'live':connected?'amber':'blue');
  $('mode').textContent=edge?'Live':connected?'Paused':playing?'Playing':'Replay';
  $('path').textContent=session.id;
  $('stop').hidden=owned!==session.id||readonly;
  $('stop').disabled=!!busy;
  $('elapsed').textContent='Record '+num(rows[cursor].seq)+' / '+num(rows.at(-1).seq);
  $('follow').hidden=!connected||edge;
  $('time').textContent=ms(clock(cursor));
  $('total').textContent=ms(clock(rows.length-1));
  $('play').innerHTML=icon(playing||edge?'pause':'play');
  $('play').title=playing||edge?'Pause view':'Play recording';
  $('play').setAttribute('aria-label',$('play').title);
  $('seek').max=rows.length-1;$('seek').value=cursor;
  $('seek').style.setProperty('--pos',(cursor/Math.max(1,rows.length-1)*100)+'%');
  $('previous').disabled=cursor===0;$('next').disabled=cursor===rows.length-1;
  $('footer-source').textContent=(m.hello?.backend||rows[0].args.backend||'Transcript')+'   ·   '+(rows[0].args.t_iso||'');
  $('footer-tip').textContent='← → Step records    ·    Space Play / pause';
  if(tab==='overview'){
    $('diagram').innerHTML=diagram(m);
    $('diagram').classList.toggle('flowing',edge||playing);
    $('legend').innerHTML=`<span><i class="dot green"></i>Running</span><span><i class="dot muted"></i>Parked</span><span><i class="dot red"></i>Trapped</span><span class="end">Select a component to inspect</span>`;
    $('machine-spec').textContent=(m.hello?'RV64   /   ':'')+m.running+' of '+m.cpu.length+' running';
    const scope=busy?busy+'…':edge?(session.control&&!readonly?'Local console':'Observing'):connected?'Paused':'Recorded';
    $('authority').textContent=scope+' · #'+rows[cursor].seq;
    $('controller').innerHTML=controller(m);
    telemetry(m);activity(m);
  }else if(tab==='devices')$('devices').innerHTML=devices(m);
  else if(tab==='decisions')$('decisions').innerHTML=decisions(m);
  else trace(locate);
}
function marks(){
  $('marks').innerHTML=rows.map((r,i)=>fault(r)||r.name==='run'||r.args.message?
    `<i class="${fault(r)?'amber':r.args.message?'violet':'blue'}" style="left:${i/Math.max(1,rows.length-1)*100}%"></i>`:'').join('');
}
function seek(i){
  if(!rows.length)return;
  playing=false;following=false;restart=false;
  cursor=Math.min(Math.max(i,0),rows.length-1);
  render(true);
}
function pauseOnFault(end){
  if(!$('breakpoint').checked)return false;
  for(let i=cursor+1;i<=end;i++){
    if(!fault(rows[i]))continue;
    seek(i);
    toast('View paused at #'+rows[i].seq+' · '+describe(rows[i])+(live()?'\nThe machine is still running.':''));
    return true;
  }
  return false;
}
function follow(){
  playing=false;following=true;restart=false;cursor=rows.length-1;render(true);
}
function play(){
  if(!rows.length)return;
  if(playing||following){seek(cursor);return;}
  clearTimeout(playTimer);
  if(restart||cursor===rows.length-1)cursor=0;
  restart=false;
  playing=true;let last=performance.now(),target=clock(cursor);
  function step(){
    if(!playing)return;
    const now=performance.now();
    target+=(now-last)*Number($('speed').value)/1000;
    last=now;
    let i=cursor;
    while(i<rows.length-1&&clock(i+1)<=target)i++;
    if(pauseOnFault(i))return;
    if(i!==cursor){cursor=i;render(true);}
    if(cursor===rows.length-1){playing=false;render();return;}
    playTimer=setTimeout(step,34);
  }
  render();step();
}
function switchTab(name){
  tab=name;
  for(const id of ['overview','devices','decisions','trace'])$(id).hidden=id!==tab;
  document.querySelectorAll('nav button').forEach(el=>el.classList.toggle('selected',el.dataset.tab===tab));
  render(true);
}
let toastTimer;
function toast(text){
  $('toast').textContent=text;$('toast').hidden=false;clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>$('toast').hidden=true,6500);
}
async function api(path,body){
  const response=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Positron':token},body:JSON.stringify(body)}:{});
  const data=await response.json();
  if(!response.ok)throw Error(data.error||'Request failed');
  return data;
}
function warn(msg){
  $('notice').textContent=msg;$('notice').hidden=!msg;
}
async function catalog(){
  const data=await api('sessions');
  library=data.sessions;owned=data.owned;token=data.token;readonly=data.readonly;
  $('new').hidden=readonly;
  $('new').innerHTML=owned?icon('cpu')+'Current demo':icon('plus')+'New demo';
}
function choices(){
  const q=$('search').value.trim().toLowerCase(),seen=new Set();
  let html='';
  for(const [label,fn] of [['Active sessions',s=>s.control||s.recent],['Featured recordings',s=>s.featured],['Workspace',s=>s.id.startsWith('run/')],['Project archive',()=>true]]){
    const group=library.filter(s=>!seen.has(s.id)&&fn(s)&&(s.id+' '+s.title).toLowerCase().includes(q));
    if(group.length)html+='<h3>'+label+'</h3>';
    for(const s of group){
      seen.add(s.id);
      html+=`<button class="item" data-session="${esc(s.id)}"><span>${esc(s.title)}<small>${esc(s.id)}</small></span>${s.control?tag('Live','green'):s.recent?tag('Recent'):s.id===session?.id?icon('check','green'):icon('next','muted')}</button>`;
    }
  }
  $('choices').innerHTML=html||empty('No matching sessions.');
}
async function pick(){
  await catalog();$('search').value='';choices();$('picker').showModal();
}
async function load(id){
  const key=++generation;
  playing=false;following=false;session=library.find(s=>s.id===id);
  if(!session)return;
  offset=0;cursor=0;rows=[];hardware=null;model=null;restart=false;
  warn('');$('filter').value='';$('category').value='';
  history.replaceState(null,'','#'+encodeURIComponent(id));
  await refresh(key,true);
}
let refreshing=null;
async function refresh(key,initial=false){
  if(!session||key!==generation||refreshing===key)return;
  refreshing=key;
  try{
    const wasLive=live();
    let more,changed=false;
    do{
      const data=await api('trace?id='+encodeURIComponent(session.id)+'&offset='+offset);
      if(key!==generation)return;
      if(data.reset){rows=[];hardware=null;initial=true;}
      if(data.hardware)hardware=data.hardware;
      offset=data.offset;session=data.session;session.age=data.age;more=data.more;
      if(data.warnings.length)warn(data.warnings.join(' · '));
      for(const r of data.rows){
        r.t=Math.max(rows.at(-1)?.t||0,rows.length?r.t_wall-rows[0].t_wall:0);
        rows.push(r);changed=true;
      }
    }while(more);
    if(!rows.length){warn('Waiting for the first gate record.');return;}
    if(initial){
      following=live();
      cursor=rows.length-1;
      if(!following){
        restart=true;
        // Open the last working state, before shutdown parks the harts.
        const last=rows.findLastIndex(r=>r.sample||r.name==='note'&&r.args.text!=='rig closed');
        if(last>0)cursor=last;
        if(!exchange()&&last<0)cursor=Math.max(cursor-1,0);
      }
    }
    if(following&&!pauseOnFault(rows.length-1))cursor=rows.length-1;
    if(!live())following=false;
    if(changed||initial||wasLive!==live()){marks();render(initial);}
    lastLoad=Date.now();
  }finally{if(refreshing===key)refreshing=null;}
}
async function post(type,body){
  if(busy)return;
  busy=body.action||type;
  render();$('new').disabled=true;
  try{
    if(type==='start')toast('Starting a local RISC-V machine…');
    const res=await api(type,body);
    if(res.reply)toast(res.reply);
    await catalog();
    if(res.id){switchTab('overview');await load(res.id);}
    else await refresh(generation);
  }catch(err){toast(err.message);}
  finally{busy='';$('new').disabled=false;render();}
}
document.addEventListener('click',async ev=>{
  const button=ev.target.closest('button,[data-hart],[data-gate],[data-region],[data-record]');
  if(!button)return;
  const d=button.dataset;
  try{
    if('close' in d){button.closest('dialog').close();return;}
    if('session' in d){$('picker').close();await load(d.session);return;}
    if('start' in d){$('demos').close();await post('start',{kind:d.start});return;}
    if('op' in d){await post('command',{id:session.id,action:d.op});return;}
    if('follow' in d)follow();
    if('tab' in d)switchTab(d.tab);
    if('hart' in d)inspectHart(+d.hart);
    if('region' in d)inspectRegion(+d.region);
    if('gate' in d)inspectGate();
    if('record' in d)recordDetail(+d.record);
    switch(button.id){
      case 'sessions':case 'choose':await pick();break;
      case 'new':
        await catalog();
        if(owned){switchTab('overview');await load(owned);}else $('demos').showModal();
        break;
      case 'stop':await post('stop',{id:session.id});break;
      case 'copy-link':{
        const url=new URL(location.href);
        url.hash=encodeURIComponent(session.id)+'?record='+d.seq;
        await navigator.clipboard.writeText(url.href);
        button.textContent='Link copied';
        break;
      }
      case 'locate':trace(true);break;
      case 'older':trace(false,-1);break;
      case 'newer':trace(false,1);break;
      case 'expand':$('overview').classList.toggle('large');telemetry(model);break;
      case 'play':play();break;
      case 'previous':seek(cursor-1);break;
      case 'next':seek(cursor+1);break;
      case 'rewind':seek(0);break;
      case 'follow':follow();break;
      case 'export':{
        const url=URL.createObjectURL(new Blob([rows.map(r=>JSON.stringify(r)).join('\n')+'\n'],{type:'application/x-ndjson'}));
        const a=document.createElement('a');a.href=url;a.download='positron-decoded.jsonl';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        break;
      }
    }
  }catch(err){toast(err.message);}
});
$('seek').oninput=ev=>seek(+ev.target.value);
$('search').oninput=choices;
for(const key of ['filter','category','noise'])$(key).oninput=()=>trace(true);
document.addEventListener('keydown',ev=>{
  if(ev.target.closest('input,select,textarea,button,dialog'))return;
  if(ev.key==='Enter'&&ev.target.matches('.node')){ev.target.dispatchEvent(new MouseEvent('click',{bubbles:true}));return;}
  if(!rows.length)return;
  if(ev.key==='ArrowLeft')seek(cursor-1);
  if(ev.key==='ArrowRight')seek(cursor+1);
  if(ev.key===' '){ev.preventDefault();play();}
});
for(const modal of document.querySelectorAll('dialog'))modal.onclick=ev=>{
  if(ev.target!==modal)return;
  const b=modal.getBoundingClientRect();
  if(ev.clientX<b.left||ev.clientX>b.right||ev.clientY<b.top||ev.clientY>b.bottom)modal.close();
};
window.addEventListener('resize',()=>{if(tab==='overview'&&model)render();});
async function start(){
  try{
    await catalog();
    const [fragment,options]=location.hash.slice(1).split('?');
    const selected=decodeURIComponent(fragment);
    const home=library.find(s=>s.id===selected)||library.find(s=>s.control)||library.find(s=>s.recent)||
      library.find(s=>s.id==='bench/results/exchange-v0/adapt')||library[0];
    if(home){
      await load(home.id);
      const seq=new URLSearchParams(options).get('record');
      if(selected&&selected!==home.id)warn('That recording is unavailable. Showing '+home.id+' instead.');
      else if(seq!=null){
        const i=rows.findIndex(r=>r.seq===Number(seq));
        if(i>=0)recordDetail(i);else warn('That record is unavailable.');
      }
    }else warn('No recordings yet. Start a demo to inspect a machine.');
  }catch(e){warn(e.message);}
  setInterval(async()=>{
    if(!session||document.hidden||!session.id.startsWith('run/')||closed())return;
    try{await refresh(generation);}
    catch(e){if(Date.now()-lastLoad>5000)warn('Cannot refresh this session. '+e.message);}
  },700);
}
start();

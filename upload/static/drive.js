/* Drive upload logic: skip rules, summary, sub-batch split, resume done-list, upload engine, folder walking, streaming SHA-256.
   No DOM here except walkEntries/idbDoneStore (browser APIs). Loaded by the page and by node tests (module.exports). */
(function(root){
'use strict';
const CHUNK=8*1024*1024, MAX=1024**3, GROUP=500, CONCURRENCY=4, TRIES=3;
const TYPES={pdf:'application/pdf',jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',tif:'image/tiff',tiff:'image/tiff'};
const SYS_DIRS=new Set(['$recycle.bin','system volume information','.trashes','.spotlight-v100','.fseventsd']);
const SYS_FILES=new Set(['.ds_store','thumbs.db','desktop.ini']);
const REASONS={hidden:'Hidden files',appledouble:'Mac "._" companion files',system_file:'System files (.DS_Store, Thumbs.db, desktop.ini)',
  system_folder:'Files in system folders',empty:'Empty (zero-byte) files'};

const extOf=n=>{const i=n.lastIndexOf('.');return i>0?n.slice(i+1).toLowerCase():'';};

/* -> {ok:true,ext} | {skip:reason} | {unsupported:ext} | {error:'too_large'}.  path is relative, "/"-separated. */
function classify(path,size){
  const parts=String(path).split('/').filter(Boolean), name=parts[parts.length-1]||'';
  for(const d of parts.slice(0,-1)){ if(SYS_DIRS.has(d.toLowerCase()))return {skip:'system_folder'}; }
  for(const d of parts.slice(0,-1)){ if(d.startsWith('.'))return {skip:'hidden'}; }
  const ln=name.toLowerCase();
  if(name.startsWith('._'))return {skip:'appledouble'};
  if(SYS_FILES.has(ln))return {skip:'system_file'};
  if(name.startsWith('.'))return {skip:'hidden'};
  const ext=extOf(name);
  if(!TYPES[ext])return {unsupported:ext||'(no extension)'};
  if(size===0)return {skip:'empty'};
  if(size>MAX)return {error:'too_large'};
  return {ok:true,ext};
}
const isSysDir=n=>SYS_DIRS.has(String(n).toLowerCase());

/* items: [{path,file}] (file has size, lastModified). -> {items (sorted, uploadable), skipped:{reason:n}, unsupported:{ext:n}, errors:[{path,size,reason}], bytes} */
function summarise(all){
  const out={items:[],skipped:{},unsupported:{},errors:[],bytes:0,seen:0};
  for(const it of all){ out.seen++; const c=classify(it.path,it.file.size);
    if(c.ok){out.items.push(it);out.bytes+=it.file.size;}
    else if(c.skip)out.skipped[c.skip]=(out.skipped[c.skip]||0)+1;
    else if(c.unsupported)out.unsupported[c.unsupported]=(out.unsupported[c.unsupported]||0)+1;
    else out.errors.push({path:it.path,size:it.file.size,reason:'Larger than 1 GB'}); }
  out.items.sort((a,b)=>a.path<b.path?-1:a.path>b.path?1:0);
  return out;
}

function splitGroups(items,size){ size=size||GROUP; const g=[]; for(let i=0;i<items.length;i+=size)g.push(items.slice(i,i+size)); return g; }

/* ---- resume done-list: key = operator|relative path|size|lastModified. Never throws; the server's sha256 dedup is the real guard. ---- */
const doneKey=(who,it)=>`${String(who||'').toLowerCase()}|${it.path}|${it.file.size}|${it.file.lastModified}`;
function memoryDoneStore(){ const s=new Set(); return {async has(keys){return new Set(keys.filter(k=>s.has(k)));}, async add(k){s.add(k);}}; }
function idbDoneStore(idb){
  idb=idb||(typeof indexedDB!=='undefined'?indexedDB:null); let dbp=null;
  const open=()=>dbp||(dbp=new Promise((res,rej)=>{ try{ const r=idb.open('mrd-upload-done',1);
    r.onupgradeneeded=()=>r.result.createObjectStore('done'); r.onsuccess=()=>res(r.result); r.onerror=()=>rej(r.error); r.onblocked=()=>rej(new Error('blocked')); }catch(e){rej(e);} }));
  return {
    async has(keys){ try{ const db=await open(); return await new Promise(res=>{ const found=new Set(); let left=keys.length; if(!left)return res(found);
      const st=db.transaction('done','readonly').objectStore('done');
      for(const k of keys){ const q=st.getKey(k); q.onsuccess=()=>{ if(q.result!==undefined)found.add(k); if(--left===0)res(found); }; q.onerror=()=>{ if(--left===0)res(found); }; } }); }catch(_){ return new Set(); } },
    async add(k){ try{ const db=await open(); await new Promise(res=>{ const t=db.transaction('done','readwrite'); t.objectStore('done').put(Date.now(),k); t.oncomplete=t.onerror=t.onabort=()=>res(); }); }catch(_){} } };
}

/* ---- upload engine ---- */
const retriable=e=>!e||e.status===undefined||e.status>=500||e.status===409||e.status===408||e.status===429;

function makeRun(opts){
  const D={concurrency:CONCURRENCY,groupSize:GROUP,tries:TRIES,who:'',done:memoryDoneStore(),onProgress(){},
    sleep:ms=>new Promise(r=>setTimeout(r,ms)),now:()=>Date.now(),...opts};
  const S={total:0,doneCount:0,bytesTotal:0,bytesCompleted:0,bytesUploaded:0,uploaded:0,already:0,failed:[],
    batches:[],closed:[],unclosed:[],startedAt:null,fatal:null,running:false,inflight:new Map(),resumed:0,groupsMade:0};
  const sleepFor=n=>D.sleep(1000*2**(n-1));
  function snap(){ let fly=0; for(const v of S.inflight.values())fly+=v; const bytesDone=S.bytesCompleted+fly;
    const el=S.startedAt?(D.now()-S.startedAt)/1000:0, rate=el>0?(S.bytesUploaded+fly)/el:0, left=Math.max(0,S.bytesTotal-bytesDone);
    return {total:S.total,doneCount:S.doneCount,failedCount:S.failed.length,bytesTotal:S.bytesTotal,bytesDone,rate,eta:rate>0?left/rate:null,
      uploaded:S.uploaded,already:S.already,resumed:S.resumed,batches:S.batches.length,closed:S.closed.length,unclosed:S.unclosed.length,running:S.running,fatal:S.fatal}; }
  const emit=()=>{ try{D.onProgress(snap());}catch(_){} };
  const prog=(t,p)=>{ S.inflight.set(t,p*t.item.file.size); emit(); };

  async function ensureBatch(g){
    if(!g.creating)g.creating=D.api('/api/batches',{method:'POST',body:JSON.stringify({note:`Drive upload, part ${g.index+1} of ${g.of}`})})
      .then(b=>{g.batch=b.batch_id;S.batches.push(b.batch_id);return g.batch;},e=>{g.creating=null;throw e;});
    return g.creating;
  }
  async function closeGroup(g){
    if(!g.batch)return;
    for(let a=1;a<=D.tries;a++){
      try{ await D.api(`/api/batches/${g.batch}/close`,{method:'POST'}); S.closed.push(g.batch); S.unclosed=S.unclosed.filter(x=>x!==g); emit(); return; }
      catch(e){ if(e.status===401){S.fatal='signed_out';break;} if(a<D.tries)await sleepFor(a); } }
    if(!S.unclosed.includes(g))S.unclosed.push(g); emit();
  }
  function settle(t,ok,why){
    S.inflight.delete(t); const sz=t.item.file.size;
    if(ok){ S.doneCount++; S.bytesCompleted+=sz; } else S.failed.push({item:t.item,sha:t.sha,known:t.known,staged:t.staged,group:t.group,error:why});
    if(--t.group.pending===0)t.group.closing=closeGroup(t.group);
    emit();
  }
  async function attempt(t){
    const it=t.item, f=it.file, ext=extOf(it.path), ct=f.type||TYPES[ext];
    if(!t.sha)t.sha=await D.hash(f,p=>prog(t,p*0.1));
    if(t.staged){ const d=await D.api(`/api/batches/${t.staged}/files/${t.sha}/done`,{method:'POST'}); return d.status==='duplicate'?'already':'uploaded'; }   // bytes already in staging (e.g. "busy"): /done only, never re-upload
    if(!t.known){ const k=await D.api('/api/files/known',{method:'POST',body:JSON.stringify({sha256:[t.sha]})}); t.known=true;
      if((k.known||[]).includes(t.sha))return 'already'; }
    const bid=await ensureBatch(t.group);
    const reg=await D.api(`/api/batches/${bid}/files`,{method:'POST',body:JSON.stringify({sha256:t.sha,name:f.name||it.path.split('/').pop(),bytes:f.size,content_type:ct,source_path:it.path})});
    if(reg.duplicate)return 'already';
    await D.put(reg.session_uri,f,ct,p=>prog(t,0.1+p*0.9)); t.staged=bid;
    const d=await D.api(`/api/batches/${bid}/files/${t.sha}/done`,{method:'POST'});
    return d.status==='duplicate'?'already':'uploaded';
  }
  async function doFile(t){
    let err;
    for(let a=1;a<=D.tries&&!S.fatal;a++){
      try{ const r=await attempt(t); S.inflight.delete(t);
        if(r==='uploaded'){S.uploaded++;S.bytesUploaded+=t.item.file.size;} else S.already++;
        await D.done.add(doneKey(D.who,t.item)); return settle(t,true); }
      catch(e){ err=e; S.inflight.delete(t);
        if(e&&e.status===401){S.fatal='signed_out';break;}
        if(!retriable(e)||a===D.tries)break; await sleepFor(a); } }
    settle(t,false,(err&&err.message)||'Upload failed');
  }
  async function process(items,seeds){
    seeds=seeds||new Map();
    const groups=splitGroups(items,D.groupSize).map((files,i,all)=>({index:i,of:all.length,pending:files.length,batch:null,creating:null,closing:null,files}));
    const queue=[]; for(const g of groups)for(const it of g.files)queue.push({item:it,group:g,...(seeds.get(it)||{})});
    const worker=async()=>{ while(queue.length&&!S.fatal){ await doFile(queue.shift()); } };
    await Promise.all(Array.from({length:Math.max(1,D.concurrency)},worker));
    if(S.fatal){ for(const t of queue)S.failed.push({item:t.item,error:'Signed out'}); }   // never started: keep them for a retry
    await Promise.all(groups.map(g=>g.closing));
  }
  return {
    state:S, snapshot:snap,
    /* items: summarise().items. Files already in the done-list are skipped (resume). */
    async start(items){
      const have=await D.done.has(items.map(it=>doneKey(D.who,it)));
      const todo=items.filter(it=>!have.has(doneKey(D.who,it)));
      S.resumed=items.length-todo.length; S.total=todo.length; S.bytesTotal=todo.reduce((a,it)=>a+it.file.size,0);
      S.startedAt=D.now(); S.running=true; emit();
      try{ await process(todo); } finally{ S.running=false; emit(); }
      return snap();
    },
    async retryFailed(){
      const again=S.failed.splice(0), unclosed=S.unclosed.splice(0); S.fatal=null; S.running=true; if(!S.startedAt)S.startedAt=D.now(); emit();
      try{ await Promise.all(unclosed.map(closeGroup)); await process(again.map(x=>x.item),new Map(again.map(x=>[x.item,{sha:x.sha,known:x.known,staged:x.staged}]))); } finally{ S.running=false; emit(); }
      return snap();
    }
  };
}

/* ---- browser: chunked PUT to the GCS resumable session (resume from what the server has after a drop) ---- */
async function put(uri,f,ct,onp,fetchFn,sleep){ fetchFn=fetchFn||root.fetch.bind(root); sleep=sleep||(ms=>new Promise(r=>setTimeout(r,ms)));
  const total=f.size; let off=0, fails=0;
  while(off<total){ const end=Math.min(off+CHUNK,total);
    try{ const r=await fetchFn(uri,{method:'PUT',headers:{'Content-Range':`bytes ${off}-${end-1}/${total}`},body:f.slice(off,end)});
      if(r.status===200||r.status===201){off=total;} else if(r.status===308){off=end;} else throw new Error('status '+r.status);
      fails=0; onp(off/total);
    }catch(_){ if(++fails>6)throw new Error('The connection kept dropping. Please retry.');
      await sleep(1000*2**fails);
      try{ const q=await fetchFn(uri,{method:'PUT',headers:{'Content-Range':`bytes */${total}`}});
        if(q.status===308){const rg=q.headers.get('Range'); off=rg?parseInt(rg.split('-')[1])+1:0;} else if(q.status===200||q.status===201){off=total;} }catch(__){} } } }

async function sha256(file,onp){ const h=new Sha256();
  for(let o=0;o<file.size;o+=CHUNK){ h.update(new Uint8Array(await file.slice(o,o+CHUNK).arrayBuffer())); onp&&onp(o/file.size); await new Promise(r=>setTimeout(r)); }
  return h.hex(); }

/* ---- folder drag-and-drop: recursive FileSystemEntry walk. Call with dataTransfer.items read SYNCHRONOUSLY into entries first. ---- */
function entriesOf(dataTransfer){ const out=[]; for(const it of dataTransfer.items||[]){ const e=it.webkitGetAsEntry&&it.webkitGetAsEntry(); if(e)out.push(e); } return out; }
async function walkEntries(entries,onCount){
  const out=[]; const readAll=r=>new Promise((res,rej)=>{ const all=[]; const next=()=>r.readEntries(b=>{ if(!b.length)return res(all); all.push(...b); next(); },rej); next(); });
  const getFile=e=>new Promise((res,rej)=>e.file(res,rej));
  async function go(e,prefix){
    if(e.isFile){ try{ out.push({path:prefix+e.name,file:await getFile(e)}); onCount&&onCount(out.length); }catch(_){} }
    else if(e.isDirectory){ if(isSysDir(e.name)){ out.sysDirs=(out.sysDirs||0)+1; return; }   // never descend: counted as a skipped folder
      for(const c of await readAll(e.createReader()))await go(c,prefix+e.name+'/'); } }
  for(const e of entries)await go(e,'');
  return out;
}
/* <input webkitdirectory>: FileList -> [{path,file}] */
const fromFileList=list=>Array.from(list).map(f=>({path:f.webkitRelativePath||f.name,file:f}));

/* ---- formatting ---- */
const gb=b=>(b/1024**3).toFixed(b<1024**3/10?3:2);
function hms(s){ if(s==null||!isFinite(s))return '…'; s=Math.round(s); const h=Math.floor(s/3600),m=Math.floor(s%3600/60); return h?`${h} h ${m} min`:m?`${m} min ${s%60} s`:`${s} s`; }

// Incremental SHA-256 (Web Crypto cannot hash a stream).
class Sha256{constructor(){this.h=[0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];this.buf=new Uint8Array(64);this.n=0;this.len=0;}
 static K=(()=>{const k=[];let c=0;for(let n=2;c<64;n++){let p=true;for(let d=2;d*d<=n;d++)if(n%d==0){p=false;break;}if(p){k.push(Math.floor((Math.cbrt(n)%1)*2**32)>>>0);c++;}}return k;})();
 blk(b,o){const w=new Uint32Array(64),K=Sha256.K;for(let i=0;i<16;i++)w[i]=(b[o+4*i]<<24|b[o+4*i+1]<<16|b[o+4*i+2]<<8|b[o+4*i+3])>>>0;
  const r=(x,n)=>(x>>>n|x<<(32-n))>>>0;for(let i=16;i<64;i++){const s0=r(w[i-15],7)^r(w[i-15],18)^(w[i-15]>>>3),s1=r(w[i-2],17)^r(w[i-2],19)^(w[i-2]>>>10);w[i]=(w[i-16]+s0+w[i-7]+s1)>>>0;}
  let [a,b2,c,d,e,f,g,h]=this.h;for(let i=0;i<64;i++){const S1=r(e,6)^r(e,11)^r(e,25),ch=(e&f)^(~e&g),t1=(h+S1+ch+K[i]+w[i])>>>0,S0=r(a,2)^r(a,13)^r(a,22),mj=(a&b2)^(a&c)^(b2&c),t2=(S0+mj)>>>0;h=g;g=f;f=e;e=(d+t1)>>>0;d=c;c=b2;b2=a;a=(t1+t2)>>>0;}
  const v=[a,b2,c,d,e,f,g,h];for(let i=0;i<8;i++)this.h[i]=(this.h[i]+v[i])>>>0;}
 update(d){this.len+=d.length;let i=0;if(this.n){while(i<d.length&&this.n<64)this.buf[this.n++]=d[i++];if(this.n==64){this.blk(this.buf,0);this.n=0;}}
  for(;i+64<=d.length;i+=64)this.blk(d,i);while(i<d.length)this.buf[this.n++]=d[i++];}
 hex(){const bits=this.len*8,p=new Uint8Array(((this.n<56)?64:128)-this.n);p[0]=0x80;const dv=new DataView(p.buffer);dv.setUint32(p.length-8,Math.floor(bits/2**32));dv.setUint32(p.length-4,bits>>>0);
  const l=this.len;this.update(p);this.len=l;return this.h.map(x=>x.toString(16).padStart(8,'0')).join('');}}

const api={CHUNK,MAX,GROUP,CONCURRENCY,TRIES,REASONS,classify,summarise,splitGroups,doneKey,memoryDoneStore,idbDoneStore,makeRun,put,sha256,Sha256,
  entriesOf,walkEntries,fromFileList,gb,hms,isSysDir,retriable};
if(typeof module!=='undefined'&&module.exports)module.exports=api; else root.MRDDrive=api;
})(typeof globalThis!=='undefined'?globalThis:this);

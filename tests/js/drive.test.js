// node --test tests/js   (synthetic names only)
const test=require('node:test'), assert=require('node:assert/strict'), D=require('../../upload/static/drive.js');
const F=(path,size=10,lm=1)=>({path,file:{size,lastModified:lm,type:'',name:path.split('/').pop()}});

test('skip rules',()=>{
  const c=(p,s=10)=>D.classify(p,s);
  for(const p of ['D/a.pdf','D/x/y.JPG','D/a.JPEG','D/a.Png','D/a.tif','D/a.TIFF'])assert.ok(c(p).ok,p);
  assert.equal(c('D/.hidden.pdf').skip,'hidden');
  assert.equal(c('D/.cache/a.pdf').skip,'hidden');
  assert.equal(c('D/._a.pdf').skip,'appledouble');
  assert.equal(c('D/.DS_Store').skip,'system_file');
  assert.equal(c('D/sub/Thumbs.db').skip,'system_file');
  assert.equal(c('D/DESKTOP.INI').skip,'system_file');
  for(const d of ['$RECYCLE.BIN','System Volume Information','.Trashes','.Spotlight-V100','.fseventsd'])assert.equal(c(`D/${d}/a.pdf`).skip,'system_folder',d);
  assert.equal(c('D/a.pdf',0).skip,'empty');
  assert.deepEqual(c('D/a.pdf',2**30+1),{error:'too_large'});
  assert.ok(c('D/a.pdf',2**30).ok);
  assert.equal(c('D/notes.txt').unsupported,'txt');
  assert.equal(c('D/README').unsupported,'(no extension)');
});
test('summary counts by reason, errors listed',()=>{
  const s=D.summarise([F('D/b.pdf',5),F('D/a.pdf',7),F('D/.DS_Store'),F('D/._a.pdf'),F('D/e.pdf',0),F('D/x.txt'),F('D/x2.txt'),F('D/big.tif',2**30+5),F('D/$RECYCLE.BIN/z.pdf')]);
  assert.deepEqual(s.items.map(i=>i.path),['D/a.pdf','D/b.pdf']); assert.equal(s.bytes,12);
  assert.deepEqual(s.skipped,{system_file:1,appledouble:1,empty:1,system_folder:1});
  assert.deepEqual(s.unsupported,{txt:2}); assert.equal(s.errors.length,1); assert.equal(s.errors[0].reason,'Larger than 1 GB');
});
test('sub-batch split: 1200 -> 500/500/200, 501 -> 500/1, 0 -> none',()=>{
  const n=k=>Array.from({length:k},(_,i)=>i);
  assert.deepEqual(D.splitGroups(n(1200)).map(g=>g.length),[500,500,200]);
  assert.deepEqual(D.splitGroups(n(500)).map(g=>g.length),[500]);
  assert.deepEqual(D.splitGroups(n(501)).map(g=>g.length),[500,1]);
  assert.deepEqual(D.splitGroups([]),[]);
});

// ---- fake server for the engine ----
function server(o={}){
  const s={batches:{},closes:[],puts:0,known:new Set(o.known||[]),calls:[],failFirst:o.failFirst||{},seq:0,hashN:0};
  s.api=async(path,opt={})=>{ s.calls.push(path); const b=opt.body?JSON.parse(opt.body):{}; let m;
    if(path==='/api/batches'){ const id='B'+(++s.seq); s.batches[id]={files:[],closed:false}; return {batch_id:id}; }
    if(path==='/api/files/known')return {known:b.sha256.filter(x=>s.known.has(x))};
    if(m=path.match(/^\/api\/batches\/(\w+)\/files$/)){ const bt=s.batches[m[1]]; if(bt.closed)throw Object.assign(new Error('closed'),{status:409}); bt.files.push(b); return {duplicate:false,session_uri:'u:'+b.sha256}; }
    if(m=path.match(/^\/api\/batches\/(\w+)\/files\/(\w+)\/done$/)){ if(o.doneFail&&o.doneFail(m[2]))throw Object.assign(new Error('boom'),{status:500}); s.known.add(m[2]); return {status:'received'}; }
    if(m=path.match(/^\/api\/batches\/(\w+)\/close$/)){ s.batches[m[1]].closed=true; s.closes.push(m[1]); return {}; }
    throw new Error('unexpected '+path); };
  s.hash=async f=>{ s.hashN++; return f.sha; }; s.put=async(u,f,ct,onp)=>{ const k=s.failFirst[f.sha]; if(k&&(s.failFirst[f.sha]=k-1)>=0)throw Object.assign(new Error('net'),{}); s.puts++; onp(1); };
  return s;
}
const mk=(n,pre='D')=>Array.from({length:n},(_,i)=>{ const it=F(`${pre}/f${String(i).padStart(4,'0')}.pdf`,100,i); it.file.sha=String(i).padStart(64,'0'); return it; });

test('engine: 1200 files -> 3 sub-batches, each closed when its files finish; source_path sent; progress',async()=>{
  const s=server(), items=mk(1200), seen=[]; const run=D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{},onProgress:p=>seen.push(p),who:'a@x'});
  const p=await run.start(items);
  assert.equal(p.doneCount,1200); assert.equal(p.failedCount,0); assert.equal(s.closes.length,3);
  assert.deepEqual(Object.values(s.batches).map(b=>b.files.length),[500,500,200]);
  assert.ok(Object.values(s.batches).every(b=>b.closed));
  assert.equal(s.batches.B1.files[0].source_path,'D/f0000.pdf'); assert.equal(p.bytesDone,120000); assert.equal(seen.at(-1).running,false);
});
test('engine: bounded concurrency (4) and configurable',async()=>{
  for(const c of [4,2]){ let cur=0,max=0; const s=server(); s.put=async(u,f,ct,onp)=>{ cur++; max=Math.max(max,cur); await new Promise(r=>setImmediate(r)); cur--; onp(1); };
    await D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{},concurrency:c}).start(mk(40)); assert.equal(max,c); }
});
test('engine: first batch closes while later files are still uploading',async()=>{
  const s=server(), items=mk(1000); let closedBefore2nd=null;
  const put=s.put; s.put=async(u,f,ct,o)=>{ if(f.lastModified===600&&closedBefore2nd===null)closedBefore2nd=s.closes.length; return put(u,f,ct,o); };
  await D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{},concurrency:4}).start(items); assert.equal(closedBefore2nd,1);
});
test('engine: retry with backoff (3 tries), then failed list, Retry failed',async()=>{
  const items=mk(5), sleeps=[], s=server({failFirst:{[items[1].file.sha]:2,[items[3].file.sha]:99}});
  const run=D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async m=>{sleeps.push(m)}});
  let p=await run.start(items); assert.equal(p.doneCount,4); assert.equal(p.failedCount,1);
  assert.deepEqual(sleeps.sort(),[1000,1000,2000,2000]);   // f1: 1s,2s ; f3: 1s,2s then gives up after 3rd
  assert.equal(run.state.failed[0].item.path,'D/f0003.pdf'); assert.equal(s.hashN,5);
  s.failFirst={}; p=await run.retryFailed(); assert.equal(p.failedCount,0); assert.equal(p.doneCount,5); assert.equal(s.hashN,5,'hash is reused');
  assert.equal(s.closes.length,Object.keys(s.batches).length);   // the retry batch is closed too
});
test('engine: no retry on 400; a staged (busy) file retries /done only, no re-upload',async()=>{
  const items=mk(2), s=server(); const api=s.api; let n=0;
  s.api=async(p,o)=>{ if(p.endsWith('/files')&&JSON.parse(o.body).sha256===items[0].file.sha&&n++<5)throw Object.assign(new Error('bad'),{status:400}); return api(p,o); };
  const run=D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{}}); let p=await run.start(items); assert.equal(p.failedCount,1); assert.equal(n,1);
  const s2=server({doneFail:(()=>{let k=0;return()=>k++<2;})()}); const r2=D.makeRun({api:s2.api,hash:s2.hash,put:s2.put,sleep:async()=>{}});
  p=await r2.start(mk(1)); assert.equal(p.doneCount,1); assert.equal(s2.puts,1,'uploaded once even though /done failed twice');
});
test('engine: server-known sha is skipped without registering; 0 batches created',async()=>{
  const items=mk(10), s=server({known:items.map(i=>i.file.sha)}); const p=await D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{}}).start(items);
  assert.equal(p.doneCount,10); assert.equal(p.already,10); assert.equal(s.puts,0); assert.equal(Object.keys(s.batches).length,0);
});
test('resume: done-list skips files on re-pick (key = who|path|size|mtime)',async()=>{
  const done=D.memoryDoneStore(), items=mk(30), s=server(); const o=()=>({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{},done,who:'A@x.test'});
  // interrupted run: only the first 12 files complete
  await D.makeRun(o()).start(items.slice(0,12)); assert.equal(s.puts,12);
  const run=D.makeRun(o()); const p=await run.start(items); assert.equal(p.resumed,12); assert.equal(p.total,18); assert.equal(s.puts,30);
  const again=await D.makeRun(o()).start(items); assert.equal(again.total,0); assert.equal(s.puts,30); assert.equal(again.resumed,30);
  // changed size or mtime, or another operator, is not skipped
  const ch=mk(1); ch[0].file.size=101; assert.equal((await D.makeRun(o()).start(ch)).total,1);
  assert.equal((await D.makeRun({...o(),who:'b@x.test'}).start(items.slice(0,2))).total,2);
  assert.equal(D.doneKey('A@X.test',items[0]),'a@x.test|D/f0000.pdf|100|0');
});
test('resume: a failed file is not recorded as done',async()=>{
  const done=D.memoryDoneStore(), items=mk(2), s=server({failFirst:{[items[0].file.sha]:99}});
  await D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{},done}).start(items);
  assert.equal((await done.has(items.map(i=>D.doneKey('',i)))).size,1);
});
test('done-list never throws when IndexedDB is missing or broken',async()=>{
  const none=D.idbDoneStore({open(){throw new Error('denied');}}), items=mk(3);
  assert.equal((await none.has(items.map(i=>D.doneKey('a',i)))).size,0); await none.add('k');
  const noidb=D.idbDoneStore(null); assert.equal((await noidb.has(['x'])).size,0); await noidb.add('x');
  const s=server(); const p=await D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{},done:none}).start(items); assert.equal(p.doneCount,3);
});
test('engine: signed out (401) stops the run and keeps the rest for retry',async()=>{
  const items=mk(20), s=server(); const api=s.api; let n=0; s.api=async(p,o)=>{ if(p==='/api/files/known'&&++n>6)throw Object.assign(new Error('x'),{status:401}); return api(p,o); };
  const run=D.makeRun({api:s.api,hash:s.hash,put:s.put,sleep:async()=>{},concurrency:2}); const p=await run.start(items);
  assert.equal(p.fatal,'signed_out'); assert.ok(p.doneCount<20); assert.equal(p.doneCount+p.failedCount,20);
});
test('put(): resumes from the byte the server reports after a drop',async()=>{
  const f={size:20*1024*1024,slice:(a,b)=>({a,b})}, calls=[]; let n=0;
  const fetchFn=async(u,o)=>{ calls.push(o.headers['Content-Range']); if(o.headers['Content-Range'].startsWith('bytes */'))return{status:308,headers:{get:()=>'bytes=0-8388607'}};
    if(++n===2)throw new Error('drop'); return {status:n>=4?200:308}; };
  await D.put('u',f,'x',()=>{},fetchFn,async()=>{}); assert.equal(calls[0],'bytes 0-8388607/20971520'); assert.ok(calls.includes('bytes */20971520'));
});
test('streaming sha256 matches node crypto',async()=>{
  const c=require('node:crypto'); for(const n of [0,1,55,56,64,100000]){ const b=c.randomBytes(n); const f={size:n,slice:(a,e)=>new Blob([b.subarray(a,e)])};
    assert.equal(await D.sha256(f),c.createHash('sha256').update(b).digest('hex'),String(n)); } });
test('walkEntries: recursive, batches of readEntries, system folders not entered',async()=>{
  const file=n=>({isFile:true,isDirectory:false,name:n,file:cb=>cb({size:3,lastModified:1,name:n})});
  const dir=(n,kids)=>({isFile:false,isDirectory:true,name:n,createReader(){ let i=0; return {readEntries(cb){ const b=kids.slice(i,i+2); i+=2; cb(b); }}; }});
  const root=dir('DRIVE',[file('a.pdf'),dir('s',[file('b.pdf'),file('c.jpg'),file('d.png')]),dir('$RECYCLE.BIN',[file('x.pdf')]),file('e.tif')]);
  const out=await D.walkEntries([root]); assert.deepEqual(out.map(o=>o.path).sort(),['DRIVE/a.pdf','DRIVE/e.tif','DRIVE/s/b.pdf','DRIVE/s/c.jpg','DRIVE/s/d.png']); assert.equal(out.sysDirs,1);
});

// Drives the REAL drive.js engine against a running upload.local_dev server, reading a folder tree from disk (stand-in for the browser's picker).
// node sim_drive.js <baseUrl> <cookieHeader> <rootDir> <limit|0> <fresh:0|1>   (done-list persists in this process across calls only via --state file)
const fs=require('fs'), path=require('path'), D=require('../../upload/static/drive.js');
const [base,cookie,root,limit,fresh,stateFile]=process.argv.slice(2);
function walk(dir,rel,out){ for(const e of fs.readdirSync(dir,{withFileTypes:true})){ const p=path.join(dir,e.name), r=rel+'/'+e.name;
  if(e.isDirectory()){ if(D.isSysDir(e.name))continue; walk(p,r,out); } else { const st=fs.statSync(p); const f=new File([fs.readFileSync(p)],e.name,{lastModified:Math.floor(st.mtimeMs)}); out.push({path:r,file:f}); } } return out; }
const api=async(p,o={})=>{ const r=await fetch(base+p,{...o,headers:{'Content-Type':'application/json','X-Requested-With':'mrd',Cookie:cookie}}); const j=await r.json().catch(()=>({}));
  if(!r.ok)throw Object.assign(new Error(j.error||j.detail||String(r.status)),{status:r.status}); return j; };
const put=async(uri,f,ct,onp)=>{ const r=await fetch(base+'/__fake_put?uri='+encodeURIComponent(uri),{method:'PUT',body:f,headers:{'X-Requested-With':'mrd'}}); if(!r.ok)throw new Error('put '+r.status); onp(1); };
(async()=>{
  const dn=path.basename(root), all=walk(root,dn,[]), s=D.summarise(all); let items=s.items; if(+limit)items=items.slice(0,+limit);
  const mem=D.memoryDoneStore(); const saved=!+fresh&&fs.existsSync(stateFile)?JSON.parse(fs.readFileSync(stateFile)):[];
  const done={has:async k=>new Set(k.filter(x=>saved.includes(x))),add:async k=>{saved.push(k);}};
  let puts=0; const run=D.makeRun({api,hash:D.sha256,put:async(...a)=>{puts++;return put(...a);},done,who:'vendor@example.test',concurrency:4});
  const t=Date.now(), p=await run.start(items); fs.writeFileSync(stateFile,JSON.stringify(saved));
  if(p.failedCount)console.log(run.state.failed.slice(0,3).map(f=>f.item.path+': '+f.error));console.log(JSON.stringify({seen:s.seen,uploadable:s.items.length,skipped:s.skipped,unsupported:s.unsupported,errors:s.errors.length,picked:items.length,resumed:p.resumed,
    total:p.total,uploaded:p.uploaded,already:p.already,failed:p.failedCount,puts,batches:p.batches,closed:p.closed,secs:(Date.now()-t)/1000}));
})().catch(e=>{console.error(e);process.exit(1);});

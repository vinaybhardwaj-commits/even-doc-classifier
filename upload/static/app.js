const D=MRDDrive; let me=null, picked=null, run=null;
const esc=v=>String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=id=>document.getElementById(id);
const say=t=>$('msg').textContent=t||'';
async function api(path,opt={}){
  const r=await fetch(path,{...opt,headers:{'Content-Type':'application/json','X-Requested-With':'mrd',...(opt.headers||{})}});
  const j=await r.json().catch(()=>({}));
  if(!r.ok){ if(r.status===401){me=null;$('app').classList.add('hide');$('signin').classList.remove('hide');}
    const er=new Error(j.error||j.detail||'Something went wrong. Please try again.'); er.busy=!!j.busy; er.status=r.status; throw er; }
  return j;
}
async function gisSetup(){
  // Server gives the public client id + a one-time nonce (also set as a signed HttpOnly cookie); Google signs the nonce into the ID token.
  const cfg=await (await fetch('/auth/config')).json();
  if(!cfg.configured){$('sibtns').classList.add('hide');$('sioff').classList.remove('hide');return;}
  google.accounts.id.initialize({client_id:cfg.client_id,nonce:cfg.nonce,hd:'even.in',ux_mode:'popup',auto_select:false,callback:async resp=>{
    $('sierr').textContent='';
    try{
      const r=await fetch('/auth/google/idtoken',{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'mrd'},body:JSON.stringify({credential:resp.credential})});
      if(r.ok){location.reload();return;}
      const j=await r.json().catch(()=>({})); $('sierr').textContent=j.error||'Sign-in failed. Please try again.';
    }catch(_){ $('sierr').textContent='Sign-in failed. Please try again.'; }
    gisSetup();   // the nonce is single-use: fetch a fresh one for the next attempt
  }});
  $('sibtns').innerHTML=''; google.accounts.id.renderButton($('sibtns'),{theme:'filled_blue',size:'large',text:'signin_with'});
}
window.onload=async()=>{
  try{ me=await api('/api/me'); }catch(_){ try{ await gisSetup(); }catch(_){ $('sierr').textContent='Could not load Google sign-in. Please reload the page.'; } return; }

  $('signin').classList.add('hide');$('app').classList.remove('hide');$('who').innerHTML=esc(me.email)+' <a href="#" id="out" style="color:#fff">Sign out</a>';
  $('out').onclick=async ev=>{ev.preventDefault(); await fetch('/auth/logout',{method:'POST',headers:{'X-Requested-With':'mrd'}}); location.reload();};
  if(me.role!=='scanner'&&me.role!=='admin')$('drive').classList.add('hide');
  refresh(); setInterval(()=>{ if(me)refresh(); },15000); };
async function refresh(){
  const {batches}=await api('/api/batches?mine=1');
  $('mine').innerHTML=batches.map(b=>`<tr><td>${esc(b.opened_at.replace('T',' ').slice(0,16))}</td><td>${b.files_total}</td><td>${b.received}</td><td>${b.processed}</td><td>${b.needs_attention}</td><td>${b.duplicate}</td></tr>`).join('')||'<tr><td colspan=6>No batches yet.</td></tr>';
  if(me.role==='reviewer'||me.role==='admin'){ $('review').classList.remove('hide');
    const a=await api('/api/batches?mine=0');
    $('all').innerHTML=a.batches.map(b=>`<tr><td>${esc(b.batch_id)}</td><td>${esc(b.operator)}</td><td>${b.files_total}</td><td>${b.processed}</td><td>${b.needs_attention}</td><td><button class="sec" data-bid="${esc(b.batch_id)}">Results</button></td></tr>`).join(''); } }
$('all').addEventListener('click',ev=>{ const b=ev.target.closest('button[data-bid]'); if(b) docs(b.dataset.bid).catch(e=>say(e.message)); });
async function docs(id){ const r=await api('/api/review/batches/'+id+'/documents');
  $('docs').innerHTML='<h2>Batch '+esc(id)+'</h2><table><tr><th>Document</th><th>Pages</th><th>Type</th><th>Patient ID found</th><th>Admission</th><th>Flags</th></tr>'+
  r.documents.map(d=>`<tr><td>${esc(d.doc_id.slice(0,12))}…</td><td>${esc(d.pages.join('-'))}</td><td>${esc(d.lexicon_class)} / ${esc(d.form_code)}</td><td>${d.uhid_found?'yes':'no'}</td><td>${d.admission_matched?'matched':d.admission_found?'found':'no'}</td><td>${esc(d.flags.join(', '))}</td></tr>`).join('')+'</table>'; }

/* ---- drive upload ---- */
const done=D.idbDoneStore();
const pct=(a,b)=>b?Math.min(100,Math.round(100*a/b)):0;
function setBusy(on){ window.onbeforeunload=on?e=>{e.preventDefault();e.returnValue='';return '';}:null; }   // tab-close warning while uploading
function listHtml(o,fmt){ return Object.entries(o).sort((a,b)=>b[1]-a[1]).map(([k,v])=>`<li>${fmt(k)}: <b>${v}</b></li>`).join(''); }
async function showSummary(all,sysDirs){
  const s=D.summarise(all); if(sysDirs)s.skipped.system_folder=(s.skipped.system_folder||0)+sysDirs;
  picked=s; const have=await done.has(s.items.map(it=>D.doneKey(me.email,it)));
  const todo=s.items.length-have.size, skippedN=Object.values(s.skipped).reduce((a,b)=>a+b,0), unsN=Object.values(s.unsupported).reduce((a,b)=>a+b,0);
  const rows=[`<p><b>${s.items.length}</b> scan files found (${D.gb(s.bytes)} GB).${have.size?` <b>${have.size}</b> were already uploaded earlier and will be skipped, so <b>${todo}</b> remain.`:''}</p>`];
  if(skippedN)rows.push(`<p>Skipped (not scans): <b>${skippedN}</b></p><ul>${listHtml(s.skipped,k=>esc(D.REASONS[k]||k))}</ul>`);
  if(unsN)rows.push(`<p>Other file types, not uploaded: <b>${unsN}</b></p><ul>${listHtml(s.unsupported,k=>esc(k))}</ul>`);
  if(s.errors.length)rows.push(`<p class="bad">Cannot be uploaded (${s.errors.length}):</p><ul>${s.errors.slice(0,20).map(e=>`<li>${esc(e.path)}: ${esc(e.reason)}</li>`).join('')}</ul>`);
  if(!s.items.length)rows.push('<p>No PDF, JPEG, PNG or TIFF files were found in that folder.</p>');
  $('summary').innerHTML=rows.join(''); $('summarybox').classList.remove('hide'); $('runbox').classList.add('hide');
  $('go').disabled=todo===0; $('go').textContent=todo===0&&s.items.length?'Everything is already uploaded':'Upload all'; say('');
}
async function pickList(list){ say('Reading the folder…'); try{ await showSummary(D.fromFileList(list)); }catch(e){ say(e.message); } }
$('choose').onclick=()=>$('picker').click();
$('picker').onchange=e=>{ const l=e.target.files; if(l&&l.length)pickList(l); else say('That folder has no files.'); e.target.value=''; };
const dz=$('drop'); dz.ondragover=e=>{e.preventDefault();dz.classList.add('over');}; dz.ondragleave=()=>dz.classList.remove('over');
dz.ondrop=async e=>{ e.preventDefault(); dz.classList.remove('over'); const entries=D.entriesOf(e.dataTransfer);   // read the items before any await
  if(!entries.length){ say('Please drop a drive or folder (not loose files).'); return; }
  say('Reading the folder…'); try{ const files=await D.walkEntries(entries,n=>{ if(n%200===0)say(`Reading the folder… ${n} files`); }); await showSummary(files,files.sysDirs||0); }catch(err){ say(err.message); } };
$('conc').onchange=()=>{ const v=Math.max(1,Math.min(8,parseInt($('conc').value)||D.CONCURRENCY)); $('conc').value=v; };
let last=0;
function paint(p,force){ const n=Date.now(); if(!force&&n-last<200)return; last=n;
  $('bar').style.width=pct(p.bytesDone,p.bytesTotal)+'%';
  $('stats').textContent=`${p.doneCount} of ${p.total} files · ${D.gb(p.bytesDone)} of ${D.gb(p.bytesTotal)} GB · ${(p.rate/1048576).toFixed(1)} MB/s · ${p.running?'about '+D.hms(p.eta)+' left':'stopped'}`;
  $('sub').textContent=`Batches sent to processing: ${p.closed}${p.batches>p.closed?` (${p.batches-p.closed} still filling)`:''}`+(p.already?` · already on the server: ${p.already}`:'')+(p.resumed?` · skipped from an earlier run: ${p.resumed}`:''); }
function paintFailed(){ const f=run.state.failed;
  $('failed').innerHTML=f.length?`<p class="bad"><b>${f.length}</b> file(s) did not upload:</p><ul>${f.slice(0,200).map(x=>`<li>${esc(x.item.path)}: ${esc(x.error)}</li>`).join('')}</ul>`:'';
  $('retry').classList.toggle('hide',!(f.length||run.state.unclosed.length)); }
function finishMsg(p){ if(p.fatal==='signed_out'){ say('You were signed out. Please sign in again and pick the drive again: finished files will be skipped.'); return; }
  const f=run.state.failed.length; say(f?`Finished with ${f} file(s) not uploaded. Use "Retry failed".`:p.unclosed?'All files uploaded, but some batches could not be closed. Use "Retry failed".':'Thank you. Every file is uploaded and sent for processing. You can leave now.'); }
async function drive(fn){ setBusy(true); $('go').disabled=true; $('retry').disabled=true; $('runbox').classList.remove('hide'); say('');
  try{ const p=await fn(); paint(p,true); finishMsg(p); }catch(e){ say(e.message); } finally{ setBusy(false); $('retry').disabled=false; paintFailed(); refresh(); } }
$('go').onclick=()=>{ if(!picked||!picked.items.length||run&&run.state.running)return;
  run=D.makeRun({api,hash:D.sha256,put:D.put,done,who:me.email,concurrency:parseInt($('conc').value)||D.CONCURRENCY,onProgress:p=>paint(p)});
  drive(()=>run.start(picked.items)); };
$('retry').onclick=()=>{ if(run&&!run.state.running)drive(()=>run.retryFailed()); };

const CHUNK=8*1024*1024, MAX=1024**3, OK=/\.(pdf|jpe?g|png|tiff?)$/i;
const TYPES={pdf:'application/pdf',jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',tif:'image/tiff',tiff:'image/tiff'};
let me=null, batch=null;
const esc=v=>String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=id=>document.getElementById(id);
const say=t=>$('msg').textContent=t||'';
async function api(path,opt={}){
  const r=await fetch(path,{...opt,headers:{'Content-Type':'application/json','X-Requested-With':'mrd',...(opt.headers||{})}});
  const j=await r.json().catch(()=>({}));
  if(!r.ok){ if(r.status===401){me=null;$('app').classList.add('hide');$('signin').classList.remove('hide');}
    const er=new Error(j.error||j.detail||'Something went wrong. Please try again.'); er.busy=!!j.busy; throw er; }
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
  if(me.role!=='scanner'&&me.role!=='admin')$('nobatch').classList.add('hide');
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
$('start').onclick=async()=>{ try{ batch=await api('/api/batches',{method:'POST',body:'{}'}); batch.rows={};
  $('nobatch').classList.add('hide');$('batch').classList.remove('hide');$('files').innerHTML='';say(''); }catch(e){say(e.message);} };
$('add').onclick=()=>$('pick').click(); $('pick').onchange=e=>{addFiles(e.target.files);e.target.value='';};
const dz=$('drop'); dz.ondragover=e=>{e.preventDefault();dz.classList.add('over');}; dz.ondragleave=()=>dz.classList.remove('over');
dz.ondrop=e=>{e.preventDefault();dz.classList.remove('over');addFiles(e.dataTransfer.files);};
$('finish').onclick=async()=>{ if(Object.values(batch.rows).some(r=>r.busy)){say('Please wait for the uploads to finish.');return;}
  try{ await api('/api/batches/'+batch.batch_id+'/close',{method:'POST'}); batch=null;$('batch').classList.add('hide');$('nobatch').classList.remove('hide');
  say('Thank you. This batch is finished. You can leave now.'); refresh(); }catch(e){say(e.message);} };
async function sha256(file,onp){ // streaming SHA-256: Web Crypto has no incremental API, so use a small incremental implementation
  const h=new Sha256(); for(let o=0;o<file.size;o+=CHUNK){ h.update(new Uint8Array(await file.slice(o,o+CHUNK).arrayBuffer())); onp(o/file.size); await new Promise(r=>setTimeout(r)); } return h.hex(); }
function addFiles(list){ if(!batch)return; for(const f of list){ const row=mkrow(f); if(!OK.test(f.name)){row.set('Not allowed (PDF, JPEG, PNG, TIFF only)','err');continue;}
  if(f.size>MAX){row.set('Larger than 1 GB','err');continue;} if(f.size===0){row.set('Empty file','err');continue;} upload(f,row); } }
function mkrow(f){ const el=document.createElement('div');el.className='file';el.innerHTML=`<span></span><div class="bar"><i></i></div><span><span class="badge">Waiting</span> <a href="#" class="hide">Retry</a></span>`;
  el.firstChild.textContent=f.name; $('files').appendChild(el); const bar=el.querySelector('i'),bd=el.querySelector('.badge'),rt=el.querySelector('a');
  const row={busy:false,pct:p=>bar.style.width=Math.round(p*100)+'%',set:(t,c)=>{bd.textContent=t;bd.className='badge '+(c||'');},retry:f2=>{rt.classList.remove('hide');rt.onclick=e=>{e.preventDefault();rt.classList.add('hide');f2();};}};
  return row; }
async function finish(f,row,sha){ // /done only: the bytes are already in staging, so a busy file is never re-uploaded
  try{ const d=await api('/api/batches/'+batch.batch_id+'/files/'+sha+'/done',{method:'POST'}); row.pct(1);
    if(d.status==='duplicate')row.set('Already received','dup'); else row.set('Received','ok');
  }catch(e){ if(e.busy){ row.set('Busy: try again in 10 minutes','err'); row.retry(()=>{row.busy=true;finish(f,row,sha);}); }
    else{ row.set('Failed: '+e.message,'err'); row.retry(()=>upload(f,row)); } } row.busy=false; }
async function upload(f,row){ row.busy=true; const id=Math.random(); batch.rows[id]=row;
  try{ row.set('Checking');const sha=await sha256(f,p=>row.pct(p*0.1));
    const ext=f.name.split('.').pop().toLowerCase(); const ct=f.type||TYPES[ext];
    const reg=await api('/api/batches/'+batch.batch_id+'/files',{method:'POST',body:JSON.stringify({sha256:sha,name:f.name,bytes:f.size,content_type:ct})});
    if(reg.duplicate){row.pct(1);row.set('Already received','dup');row.busy=false;return;}
    row.set('Uploading'); await put(reg.session_uri,f,ct,p=>row.pct(0.1+p*0.9));
    await finish(f,row,sha); return;
  }catch(e){ row.set('Failed: '+e.message,'err'); row.retry(()=>upload(f,row)); } row.busy=false; }
async function put(uri,f,ct,onp){ const total=f.size; let off=0, fails=0;
  while(off<total){ const end=Math.min(off+CHUNK,total);
    try{ const r=await fetch(uri,{method:'PUT',headers:{'Content-Range':`bytes ${off}-${end-1}/${total}`},body:f.slice(off,end)});
      if(r.status===200||r.status===201){off=total;} else if(r.status===308){off=end;} else throw new Error('status '+r.status);
      fails=0; onp(off/total);
    }catch(_){ if(++fails>6) throw new Error('The connection kept dropping. Please retry.');
      await new Promise(r=>setTimeout(r,1000*2**fails));
      try{ const q=await fetch(uri,{method:'PUT',headers:{'Content-Range':`bytes */${total}`}}); // ask the server how much it has
        if(q.status===308){const rg=q.headers.get('Range'); off=rg?parseInt(rg.split('-')[1])+1:0;} else if(q.status===200||q.status===201){off=total;} }catch(__){} } } }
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

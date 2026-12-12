let me=null,off=0,cur=null,selPage=1;
const esc=v=>String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const $=id=>document.getElementById(id), say=t=>$('msg').textContent=t||'';
async function api(path,opt={}){const r=await fetch(path,{...opt,headers:{'Content-Type':'application/json','X-Requested-With':'mrd',...(opt.headers||{})}});
 const j=await r.json().catch(()=>({}));if(!r.ok){if(r.status===401){me=null;$('app').classList.add('hide');$('signin').classList.remove('hide');}
 throw new Error(j.error||j.detail||'Something went wrong. Please try again.');}return j;}
window.onload=async()=>{
 try{me=await api('/api/me');}catch(e){return;}
 if(me.role!=='reviewer'&&me.role!=='admin'){$('signin').innerHTML='<p>Your account can upload but not review.</p>';return;}
 $('signin').classList.add('hide');$('app').classList.remove('hide');$('who').textContent=me.email;await loadList(true);};
async function loadList(first){say('');const q=new URLSearchParams({hospital:$('fh').value||'EHRC',reason:$('fr').value,batch:$('fb').value,q:$('fq').value,done:$('fd').checked?1:0,offset:off});
 let j;try{j=await api('/api/review/queue?'+q);}catch(e){say(e.message);return;}
 if(first||!$('fh').options.length){$('fh').innerHTML=j.hospitals.map(h=>`<option>${esc(h)}</option>`).join('');$('fh').value=j.hospital;}
 const fr=$('fr').value,fb=$('fb').value;
 $('fr').innerHTML='<option value="">all</option>'+Object.entries(j.reason_counts).sort((a,b)=>b[1]-a[1]).map(([r,n])=>`<option value="${esc(r)}">${esc(r)} (${n})</option>`).join('');$('fr').value=fr;
 $('fb').innerHTML='<option value="">all</option>'+j.batches.map(b=>`<option>${esc(b)}</option>`).join('');$('fb').value=fb;
 $('count').textContent=`${j.total} shown, ${j.open} open`;
 $('rows').innerHTML=j.items.map(i=>`<tr class="row" data-k="${esc(i.key)}"><td><span class="chip ${i.settled?'done':'warn'}">${esc(i.settled||i.primary_reason)}</span>${i.reasons.filter(r=>r!==i.primary_reason).map(r=>`<span class="chip">${esc(r)}</span>`).join('')}</td>
 <td>${esc(i.file.split('/').pop())}</td><td>${esc(i.source_folder.split('/').slice(-2).join('/'))}</td><td>${esc(i.n_pages)}</td><td>${esc(i.top_uhid)} ${esc(i.top_score)}</td><td>${esc(i.batch_id)}</td></tr>`).join('');
 document.querySelectorAll('tr.row').forEach(r=>r.onclick=()=>openFile(r.dataset.k));
 $('prev').disabled=off<=0;$('next').disabled=off+50>=j.total;}
['fh','fr','fb','fd'].forEach(i=>$(i).onchange=()=>{off=0;loadList();});$('fq').onchange=()=>{off=0;loadList();};
$('prev').onclick=()=>{off=Math.max(0,off-50);loadList();};$('next').onclick=()=>{off+=50;loadList();};
$('back').onclick=()=>{$('filev').classList.add('hide');$('listv').classList.remove('hide');loadList();};
async function img(p){ // signed URL when there is one, else fetch through the service with the sign-in header
 if(p.url)return p.url;const r=await fetch(p.proxy,{headers:{'X-Requested-With':'mrd'}});if(!r.ok)return '';return URL.createObjectURL(await r.blob());}
async function openFile(key){say('');let j;try{j=await api(`/api/review/file?hospital=${encodeURIComponent($('fh').value)}&key=${encodeURIComponent(key)}`);}catch(e){say(e.message);return;}
 cur=j.record;cur.st=j.state;selPage=1;$('listv').classList.add('hide');$('filev').classList.remove('hide');render();
 for(const p of cur.pages){const el=$('img'+p.page);if(el)img(p).then(u=>{el.src=u;});}}
function render(){const r=cur,st=r.st;$('title').innerHTML=`<b>${esc(r.file.split('/').pop())}</b> ${esc(r.hospital)} batch ${esc(r.batch_id)} ${r.reasons.map(x=>`<span class="chip warn">${esc(x)}</span>`).join('')}`;
 $('state').innerHTML=st.settled?`<span class="chip done">settled: ${esc(st.settled)}${st.link?' → '+esc(st.link.uhid):''} by ${esc((st.link||{}).user||'')}</span>`:'';
 $('pages').innerHTML=r.pages.map(p=>`<div class="pg ${p.page===selPage?'sel':''}" id="pg${p.page}"><div class="cap">Page ${p.page} · ${esc(st.forms[p.page]||p.form_code||'UNSURE')}${p.blank?' · blank':''} ${esc(p.title)}</div><img id="img${p.page}" alt="page ${p.page}" loading="lazy"></div>`).join('');
 document.querySelectorAll('.pg').forEach(e=>e.onclick=()=>{selPage=+e.id.slice(2);document.querySelectorAll('.pg').forEach(x=>x.classList.toggle('sel',x===e));});
 $('reads').innerHTML='<h3>What was read on each page</h3><table><tr><th>Pg</th><th>UHID</th><th>Name</th><th>Age/sex</th><th>IP</th><th>Date</th><th>Hospital</th></tr>'+
  r.identity_reads.map(x=>`<tr><td>${esc(x.page)}</td><td>${esc(x.uhid)}</td><td>${esc(x.patient_name)}</td><td>${esc(x.age_sex)}</td><td>${esc(x.ip_number)}</td><td>${esc(x.document_date)}</td><td>${esc(x.hospital)}</td></tr>`).join('')+'</table>'+(r.identity_reads.length?'':'<p>Nothing was read from these pages.</p>');
 $('cands').innerHTML='<h3>Candidate patients</h3>'+(r.candidates.length?'':'<p>No candidates found.</p>')+r.candidates.map((c,i)=>{const rej=st.rejected.includes(c.individual_id),lnk=st.link&&st.link.individual_id===c.individual_id;
  return `<div class="card ${rej?'rej':''} ${lnk?'lnk':''}"><b>${esc(c.uhid)}</b> ${esc((c.names||[]).join(' / '))} · ${esc(c.gender)} ${esc(c.age)} · DOB ${esc(c.dob||'?')} · mobile ${esc(c.mobiles||'?')} · score ${esc(c.score)}
  <ul class="for">${c.for.map(x=>`<li>${esc(x)}</li>`).join('')}</ul><ul class="against">${c.against.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>
  Admission <select id="adm${i}"><option value="">(none / not sure)</option>${c.admissions.map(a=>`<option value="${esc(a.ip)}">${esc(a.ip)} ${esc(a.start)}–${esc(a.end)}</option>`).join('')}</select>
  <button data-a="link" data-i="${i}">Link to this patient</button> <button class="bad" data-a="not_patient" data-i="${i}">Not this patient</button></div>`;}).join('');
 $('acts').innerHTML=`<h3>Other actions</h3><p>Split before page <input id="sp" type="number" min="2" max="${r.n_pages}" class="nump" ${r.part?'disabled':''}> <button data-a="split">Split file here</button> (each part is linked again on its own)</p>
  <p>Page <select id="fp">${r.pages.map(p=>`<option>${p.page}</option>`).join('')}</select> is <input id="ff" list="forms" placeholder="FORM_CODE"><datalist id="forms">${[...new Set(r.pages.map(p=>p.form_code).filter(Boolean))].map(f=>`<option>${esc(f)}</option>`).join('')}</datalist> <button data-a="form">Set form type</button></p>
  <p><button class="bad" data-a="outside">Outside record / other hospital</button></p><p>Note <input id="nt" style="width:60%"> <button class="sec" data-a="note">Save note</button></p>
  ${st.notes.map(n=>`<p class="chip">${esc(n.user)}: ${esc(n.note)}</p>`).join('')}`;
 document.querySelectorAll('[data-a]').forEach(b=>b.onclick=()=>act(b));
 for(const p of r.pages){const el=$('img'+p.page);}}
async function act(b){const a=b.dataset.a,body={hospital:cur.hospital,key:cur.key,action:a,note:$('nt')?$('nt').value:''};
 if(a==='link'||a==='not_patient'){const c=cur.candidates[+b.dataset.i];body.individual_id=c.individual_id;if(a==='link')body.admission_ip=$('adm'+b.dataset.i).value;
  if(a==='link'&&!confirm('Link this file to '+c.uhid+'?'))return;}
 if(a==='split'){body.split_at=parseInt($('sp').value,10);if(!confirm('Split before page '+body.split_at+'?'))return;}
 if(a==='form'){body.page=parseInt($('fp').value,10);body.form_code=$('ff').value.trim().toUpperCase().replace(/ /g,'_');}
 if(a==='outside'&&!confirm('Mark as outside record?'))return;
 if(a==='note'&&!body.note){say('Write a note first.');return;}
 try{const j=await api('/api/review/decide',{method:'POST',body:JSON.stringify(body)});cur.st=j.state;say('');const keep=[...document.querySelectorAll('img')].map(i=>[i.id,i.src]);render();keep.forEach(([id,s])=>{const e=$(id);if(e)e.src=s;});}catch(e){say(e.message);}}

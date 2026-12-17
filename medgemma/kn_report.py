import json,glob,os,collections
R=os.path.expanduser('~/rcr')
pg=json.load(open(f'{R}/medgemma/r4/pages_index.json'))
form={}
for f in [f'{R}/final_labels.jsonl',f'{R}/ehbr/labels.jsonl']+glob.glob(f'{R}/gemini_titles*.jsonl'):
    for l in open(f):
        try:r=json.loads(l)
        except: continue
        i=r.get('id') or r.get('page_id'); c=r.get('form_code') or r.get('label') or r.get('form')
        if i and c: form[i]=c
sha=lambda i:i.rsplit('_',1)[0]
rows=[]
for i,p in pg.items():
    rows.append((i,p['img'] is not None,max(p['tx'].values()) if p['tx'] else None,p['kn_title'],form.get(i)))
by=collections.defaultdict(lambda:[0,0,0]) # transcribed, kn, untranscribed_with_img
for i,img,k,t,f in rows:
    f=f or '?'
    if k is not None:
        by[f][0]+=1; by[f][1]+= (k>=5)
    elif img: by[f][2]+=1
print('form: transcribed kn untranscribed_img rate')
hi=[]
for f,(n,k,u) in sorted(by.items(),key=lambda x:-x[1][1])[:25]:
    print(f,n,k,u,round(k/max(n,1),2))
HI={f for f,(n,k,u) in by.items() if n>=5 and k/n>=0.25}
print('HI forms',HI)
kn_t=[i for i,img,k,t,f in rows if k is not None and k>=5]
kn_img=[i for i in kn_t if pg[i]['img']]
q_title=[i for i,img,k,t,f in rows if img and k is None and t>0]
q_form=[i for i,img,k,t,f in rows if img and k is None and t==0 and f in HI]
print('kn transcribed',len(kn_t),'with image',len(kn_img),'files',len({sha(i) for i in kn_t}))
print('queue title-cue',len(q_title),'form-cue',len(q_form))
json.dump({'kn_transcribed':kn_t,'q_title':q_title,'q_form':q_form,'form':{i:form.get(i) for i in q_title+q_form}},open(f'{R}/medgemma/r4/kn_sets.json','w'))

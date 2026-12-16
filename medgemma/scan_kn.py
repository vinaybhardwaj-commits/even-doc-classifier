import json,glob,os,re,collections
R=os.path.expanduser('~/rcr')
KN=re.compile('[ಀ-೿]')
def kn(t): 
    n=len(KN.findall(t or '')); return n
pages={}  # id -> dict(img=?, src=set, kn=max chars, text_engine=)
def P(i): return pages.setdefault(i,{'img':None,'tx':{}, 'kn_title':0,'form':None})
def J(p):
    for l in open(p,errors='ignore'):
        l=l.strip()
        if l:
            try: yield json.loads(l)
            except: pass
# images
for pat in ['routed/pages/*','rx/pages/*','teach/img/*','ehbr/*/routed/pages/*','openvlm_train/pages/*','openvlm_train2/pages/*','openvlm_pages/*']:
    for f in glob.glob(f'{R}/{pat}'):
        i=os.path.splitext(os.path.basename(f))[0]; P(i)['img']=P(i)['img'] or f
# transcriptions
for r in J(f'{R}/rx/rx.jsonl'):
    if r.get('kind')=='read' and r.get('text'): P(r['id'])['tx'][r.get('engine','rx')]=kn(r['text'])
for f in glob.glob(f'{R}/teach/out_*.jsonl'):
    for r in J(f):
        P(r['page_id'])['tx'][r.get('engine','teach')]=kn(r.get('transcription',''))
for f in [f'{R}/openvlm_train/train.jsonl',f'{R}/openvlm_train2/round2.jsonl']:
    if os.path.exists(f):
        for r in J(f):
            if r.get('task')!='read': continue
            if not isinstance(r.get('target'),str): continue
            a=r.get('target') or ''
            if not a and 'messages' in r: a=r['messages'][-1].get('content','')
            P(r['id'])['tx'][r.get('engine','ovlm')]=kn(a if isinstance(a,str) else json.dumps(a,ensure_ascii=False))
for f in glob.glob(f'{R}/gemini_titles*.jsonl'):
    for r in J(f):
        P(r['id'])['kn_title']=max(P(r['id'])['kn_title'],kn(r.get('printed_title','')))
        P(r['id'])['form']=r.get('form_code')
for f in glob.glob(f'{R}/ehbr/*/titles.jsonl'):
    for r in J(f):
        P(r['id'])['kn_title']=max(P(r['id'])['kn_title'],kn(r.get('printed_title','')))
json.dump(pages,open(f'{R}/medgemma/r4/pages_index.json','w'))
tot=len(pages); img=sum(1 for p in pages.values() if p['img'])
has_tx=[i for i,p in pages.items() if p['tx']]
kn_tx=[i for i in has_tx if max(pages[i]['tx'].values())>=5]
kn_title=[i for i,p in pages.items() if p['kn_title']>0]
print('pages',tot,'with image',img,'with transcription',len(has_tx))
print('kannada by transcription (>=5 chars)',len(kn_tx),'(>=30 chars)',sum(1 for i in kn_tx if max(pages[i]['tx'].values())>=30))
print('kannada title cue',len(kn_title),'; of which no transcription',sum(1 for i in kn_title if not pages[i]['tx']))
eng=collections.Counter(e for i in kn_tx for e in pages[i]['tx'])
print('engines on kn pages',eng)

import bz2,re,json,collections
KN=re.compile('[ಀ-೿]')
AK=re.compile(r'[ಕ-ಹೞ](?:್[ಕ-ಹ])*[ಾ-ೌಂಃ]?')
out=open('wiki_lines.txt','w');ak=collections.Counter();chars=0;n=0
for l in bz2.open('knwiki.xml.bz2','rt',encoding='utf8'):
    if '<' in l[:2] or l.startswith(('{','|','!','[[ವರ್ಗ','[[Category','*','=','#',' ')): continue
    l=re.sub(r'<[^>]+>|\{\{[^}]*\}\}|\[\[(?:[^\]|]*\|)?([^\]]*)\]\]',r'\1',l)
    l=re.sub(r"'''?|&[a-z]+;|\[http\S* ?([^\]]*)\]",'',l).strip()
    k=len(KN.findall(l))
    if k<40 or k/len(l)<0.6: continue
    out.write(l+'\n'); n+=1; chars+=k
    for a in AK.findall(l): ak[a]+=1
    if chars>40_000_000: break
print('wiki lines',n,'kn chars',chars,'unique aksharas',len(ak))
json.dump(ak,open('wiki_ak.json','w'),ensure_ascii=False)
k=json.load(open('karya_ak.json'))
print('karya aksharas not in wiki',len([a for a in k if a not in ak]),'; wiki aksharas not in karya',len([a for a in ak if a not in k]))
cov=sum(c for a,c in k.items() if a in ak)/sum(k.values()); print('share of karya akshara tokens covered by wiki set',round(cov,4))
w=sum(ak.values()); print('share of wiki tokens covered by karya set',round(sum(c for a,c in ak.items() if a in k)/w,4))

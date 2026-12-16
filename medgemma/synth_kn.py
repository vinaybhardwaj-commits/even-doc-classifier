"""Synthetic printed-Kannada page generator. Text: kn Wikipedia (CC BY-SA 4.0), Karya spoken Kannada (Even-internal), template lines of our catalogued Kannada forms (lines seen in >=3 distinct files). No patient data.
usage: synth_kn.py OUTDIR START N SEED"""
import sys,os,json,random,re,glob
from PIL import Image,ImageDraw,ImageFont,ImageFilter,ImageChops
K=os.environ.get('SYN_K') or os.path.expanduser('~/rcr/kannada')
if os.path.exists(K+'/prompt.txt'): TRANSCRIBE_PROMPT=open(K+'/prompt.txt').read()
else:
    sys.path.insert(0,os.path.expanduser('~/wt/medgemma-mrd-build')); from classifier.ocr.engines import TRANSCRIBE_PROMPT
out,start,N,seed=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4])
rnd=random.Random(seed); os.makedirs(out+'/imgs',exist_ok=True)
KN=re.compile('[ಀ-೿]')
def rd(p): return [l.rstrip('\n') for l in open(p,encoding='utf8')]
BAD=re.compile(r'[|\[\]{}<>=]|thumb|px|http|ವರ್ಗ|ಚಿತ್ರ:|File:')
wiki=[l for l in rd(K+'/wiki_lines.txt') if not BAD.search(l)]; karya=rd(K+'/karya_lines.txt'); blogs=rd(K+'/blog_lines.txt') if os.path.exists(K+'/blog_lines.txt') else []; tmpl=rd(K+'/template_lines.txt') if os.path.exists(K+'/template_lines.txt') else []
EN=['Name','Date','Signature','Patient','Doctor','Ward','Consent','Diagnosis','Age/Sex','Hospital','Procedure','Remarks','Time','Witness','Relationship']
FONTS={'sans':K+'/fonts/NotoSansKannada.ttf','serif':K+'/fonts/NotoSerifKannada.ttf','baloo':K+'/fonts/BalooTamma2.ttf','anek':K+'/fonts/AnekKannada.ttf'}
LAT=[K+'/fonts/DejaVuSans.ttf' if os.path.exists(K+'/fonts/DejaVuSans.ttf') else '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']
def font(path,size,w=None):
    f=ImageFont.truetype(path,size,layout_engine=ImageFont.Layout.RAQM)
    try:
        if w: f.set_variation_by_axes([w,100] if ('Anek' in path or 'NotoSansKannada' in path) else [w])
    except Exception: pass
    return f
def snippet(pool,lo,hi):
    t=rnd.choice(pool)
    while len(t)<lo: t+=' '+rnd.choice(pool)
    if len(t)>hi:
        cut=t.rfind(' ',lo,hi); t=t[:cut if cut>0 else hi]
    return t.strip()
def wrap(t,f,maxw,d):
    lines=[];cur=''
    for w in t.split(' '):
        c=(cur+' '+w).strip()
        if d.textlength(c,font=f)<=maxw: cur=c
        else:
            if cur: lines.append(cur)
            cur=w
    if cur: lines.append(cur)
    return lines
def page():
    W=rnd.choice([1000,1100,1200]);H=int(W*rnd.choice([1.35,1.41,1.45]))
    bg=rnd.randint(228,255); img=Image.new('RGB',(W,H),(bg,bg,min(255,bg+rnd.randint(-6,2))))
    d=ImageDraw.Draw(img); fp=FONTS[rnd.choice(list(FONTS))]; sz=rnd.choice([22,24,26,28,30,32])
    f=font(fp,sz,rnd.choice([400,500,600])) ; fb=font(fp,int(sz*1.3),800 if 'Baloo' in fp else 700); lat=ImageFont.truetype(LAT[0],sz)
    m=rnd.randint(50,90); y=rnd.randint(40,90); ink=rnd.randint(0,60); col=(ink,ink,ink+rnd.randint(0,40))
    lab=[]; layout=rnd.choice(['para','para','form','table','mixed'])
    pool=rnd.choices([wiki,blogs or wiki,karya or wiki,tmpl or wiki],weights=[28,32,25,15])[0]
    def put(t,ft=f,x=m,fill=col):
        nonlocal y
        d.text((x,y),t,font=ft,fill=fill); y+=int(ft.size*1.55)
    if layout in('form','mixed','table'):
        t=snippet(tmpl or wiki,8,60); d.text((W//2-d.textlength(t,font=fb)/2,y),t,font=fb,fill=col); lab.append(t); y+=int(fb.size*1.9)
    if layout=='table':
        cols=rnd.choice([2,3]); cw=(W-2*m)//cols
        while y<H-120:
            cells=[snippet(pool,6,40) if rnd.random()<.75 else rnd.choice(EN) for _ in range(cols)]
            rowh=int(sz*1.9)
            for c,cell in enumerate(cells):
                x=m+c*cw; d.rectangle([x,y-4,x+cw,y+rowh-4],outline=col,width=1)
                tt=wrap(cell,f,cw-12,d)[0]; ft=lat if not KN.search(tt) else f; d.text((x+6,y+2),tt,font=ft,fill=col); cells[c]=tt
            lab.append(' | '.join(cells)); y+=rowh
            if sum(len(l) for l in lab)>rnd.randint(300,900): break
    else:
        tot=0;lim=rnd.randint(350,1100)
        while y<H-100 and tot<lim:
            if layout in('form','mixed') and rnd.random()<.35:
                e=rnd.choice(EN); t=e+': '+snippet(pool,6,30); put(t,f)
                lab.append(t); tot+=len(t); continue
            t=snippet(pool,40,rnd.choice([120,200,320]))
            for ln in wrap(t,f,W-2*m,d):
                if y>H-100: break
                put(ln); lab.append(ln); tot+=len(ln)
            y+=rnd.randint(0,sz)
    # stamp
    if rnd.random()<.3:
        sx,sy=rnd.randint(W//2,W-260),rnd.randint(H//2,H-220); c=(rnd.randint(20,90),rnd.randint(20,90),rnd.randint(120,200))
        st=Image.new('RGBA',(240,160),(0,0,0,0)); sd=ImageDraw.Draw(st); sd.ellipse([4,4,236,156],outline=c+(150,),width=4); sd.text((50,60),'EVEN HOSPITALS',font=lat,fill=c+(150,))
        st=st.rotate(rnd.randint(-25,25),expand=1); img.paste(st,(sx,sy),st)
    # scanner effects
    if rnd.random()<.8: img=img.rotate(rnd.uniform(-2.2,2.2),expand=0,fillcolor=(bg,bg,bg),resample=Image.BICUBIC)
    if rnd.random()<.5: img=img.filter(ImageFilter.GaussianBlur(rnd.uniform(.4,1.3)))
    if rnd.random()<.7:
        n=Image.effect_noise(img.size,rnd.randint(8,30)).convert('RGB'); img=ImageChops.add(img,n,scale=3.0,offset=-30) if False else Image.blend(img,ImageChops.multiply(img,n.point(lambda v:200+v//5)),0.6)
    if rnd.random()<.4:
        g=Image.linear_gradient('L').resize(img.size).rotate(rnd.choice([0,90,180,270])); img=Image.composite(img,Image.new('RGB',img.size,(150,150,150)),g.point(lambda v:200+v//5 if v else 255)) if False else ImageChops.multiply(img,Image.merge('RGB',[g.point(lambda v:230+v//10)]*3))
    return img,'\n'.join(lab)
with open(f'{out}/synth_{start}.jsonl','w') as fo:
    for k in range(start,start+N):
        img,lab=page(); n=f'syn{k:06d}'; img.save(f'{out}/imgs/{n}.jpg',quality=rnd.randint(55,85))
        fo.write(json.dumps(dict(id=n,task='read',image=n+'.jpg',system=TRANSCRIBE_PROMPT,user='Process this page.',target=lab,stratum='kannada_synth',cls='OTHER',file='synth'),ensure_ascii=False)+'\n')
print('done',N)

import json, csv, re, os, collections
from openpyxl import Workbook
from openpyxl.styles import Font
H=os.path.expanduser("~/rcr"); X=f"{H}/xl"
cat={r["form_code"]:r for r in csv.DictReader(open(f"{X}/form_catalogue.csv"))}
ID=json.load(open(f"{H}/id_all.json"))
for f in ("id_out_0.jsonl","id_out_1.jsonl"):
    for l in open(f"{H}/{f}"):
        r=json.loads(l)
        if "error" not in r: ID[r["sha256"]]=r
ID1=dict(ID)
for f in ("id2_out_0.jsonl","id2_out_1.jsonl"):
    if os.path.exists(f"{H}/{f}"):
        for l in open(f"{H}/{f}"):
            r=json.loads(l)
            if "error" not in r: ID.setdefault("__p2__",{})[r["sha256"]]=r
P2=ID.pop("__p2__",{})
P3={}
for f in ("id3_out_0.jsonl","id3_out_1.jsonl"):
    if os.path.exists(f"{H}/{f}"):
        for l in open(f"{H}/{f}"):
            r=json.loads(l)
            if "error" not in r: P3[r["sha256"]]=r
reg={}
for r in csv.DictReader(open(f"{X}/mrd_kx_registry_1211.csv")): reg[r["uhid"].upper()]=r
multi={r["kx_uhid"].upper() for r in csv.DictReader(open(f"{X}/mrd_uhid_multi_ind_1211.csv"))}
def nu(u):
    u=(u or "").upper().replace(" ","")
    if not u: return ""
    m=re.search(r"AH\d+/\d+",u)
    if m: return m.group(0)
    m=re.search(r"(\d{3,})",u); return "UHID-"+m.group(1) if m else ""
HON=re.compile(r"^(MR|MRS|MS|MISS|MASTER|DR|SMT|SHRI|KUM)\.?\s+")
REL=re.compile(r"\b(B\s*/\s*O|W\s*/\s*O|S\s*/\s*O|D\s*/\s*O|C\s*/\s*O|BABY\s+OF|BABY|SON\s+OF|DAUGHTER\s+OF|WIFE\s+OF|MOTHER\s+OF|FATHER\s+OF|GUARDIAN)\b",re.I)
def toks(n):
    n=HON.sub("",(n or "").upper()); return {t for t in re.findall(r"[A-Z]{2,}",n)}
OTHER_EVEN=("indiranagar","hsr","whitefield","ehin","ehbr","brookefield")
def hosp(h,uhid):
    s=(h or "").lower()
    if "even" in s or "ಈವನ್" in (h or ""):
        return h.strip() if any(k in s for k in OTHER_EVEN) else "Even Hospital, Race Course Road"
    if not s.strip(): return "Even Hospital, Race Course Road (inferred from UHID)" if uhid else "Unknown"
    return h.strip()
def link(idr):
    u=nu(idr.get("uhid"))
    if not u: return u,"unlinked","no_uhid",None
    if u in multi: return u,"unlinked","uhid_ambiguous",None
    r=reg.get(u)
    if not r: return u,"unlinked","uhid_not_found",None
    if REL.search(idr.get("patient_name") or "") or REL.search(r["patient_name"] or ""): return u,"unlinked","relationship_name",r
    a,b=toks(idr.get("patient_name")),toks(r["patient_name"])
    if not a: return u,"unlinked","no_name_on_page",r
    def close(x,y):
        if x==y: return True
        if len(x)>=4 and len(y)>=4 and abs(len(x)-len(y))<=1:
            d=[list(range(len(y)+1))]+[[i+1]+[0]*len(y) for i in range(len(x))]
            for i in range(len(x)):
                for j in range(len(y)): d[i+1][j+1]=min(d[i][j+1]+1,d[i+1][j]+1,d[i][j]+(x[i]!=y[j]))
            return d[-1][-1]<=1
        return False
    hits=sum(1 for x in a if any(close(x,y) for y in b))
    need=1 if min(len(a),len(b))==1 else 2
    if hits<need: return u,"unlinked","name_mismatch",r
    return u,"linked","",r
import datetime as _dt
ADM=collections.defaultdict(list)
for r in csv.DictReader(open(f"{X}/mrd_admissions_1211.csv")):
    def d(x):
        try: return _dt.date.fromisoformat((x or "")[:10])
        except Exception: return None
    ADM[r["uhid"].upper()].append((re.sub(r"[^A-Z0-9/]","",(r["ip"] or "").upper()), d(r["adm"]), d(r["dis"]) or d(r["adm"]), r["ip"]))
def adm_match(u, ipn, docdate):
    L=ADM.get(u,[])
    seen={}
    for ip,a,b,raw in L: seen.setdefault(ip,(ip,a,b,raw))
    L=list(seen.values())
    if not L: return "","","","no_admissions_on_record"
    ipn=re.sub(r"[^A-Z0-9/]","",(ipn or "").upper())
    if ipn:
        m=[x for x in L if x[0]==ipn]
        if len(m)==1: return m[0][3],str(m[0][1] or ""),str(m[0][2] or ""),"ip_number"
    try: dd=_dt.date.fromisoformat((docdate or "")[:10])
    except Exception: dd=None
    if dd:
        m=[x for x in L if x[1] and x[2] and x[1]-_dt.timedelta(days=1)<=dd<=x[2]+_dt.timedelta(days=1)]
        if len(m)==1: return m[0][3],str(m[0][1] or ""),str(m[0][2] or ""),"date_window"
        if len(m)>1: return "","","","ambiguous"
    if len(L)==1 and not dd: return L[0][3],str(L[0][1] or ""),str(L[0][2] or ""),"only_admission_no_date"
    return "","","","not_matched"
src={}; rel={}
for s,fn in (("Shwetha folder","manifest_shwetha.jsonl"),("Kotresh folder (Race Course Road)","manifest_rcr.jsonl")):
    for l in open(f"{X}/{fn}"):
        r=json.loads(l)
        if r.get("sha256"):
            src.setdefault(r["sha256"],[]).append(s); rel.setdefault(r["sha256"],r.get("rel",""))
short={k[:16]:k for k in ID} | {k[:16]:k for k in src}
pages=[]
for l in open(f"{X}/final_labels_v5.jsonl"):
    r=json.loads(l); sha=r.get("sha256") or short.get(r["id"].split("_p")[0]); pages.append((sha,int(r["page"]),r["form_code"],r.get("source") or r.get("decided_by",""),r.get("blank")))
for l in open(f"{H}/final_labels.jsonl"):
    r=json.loads(l); sha,p=r["id"].rsplit("_",1); pages.append((sha,int(p)+1,r["form_code"],r.get("decided_by",""),None))
def lev(a,b):
    if abs(len(a)-len(b))>2: return 9
    d=list(range(len(b)+1))
    for i,ca in enumerate(a,1):
        pr,d[0]=d[0],i
        for j,cb in enumerate(b,1):
            pr,d[j]=d[j],min(d[j]+1,d[j-1]+1,pr+(ca!=cb))
    return d[-1]
def primary(sha):
    idr=ID.get(sha,{}); u,st,why,reg_r=link(idr)
    if st=="unlinked" and sha in P2:
        r2=P2[sha]; u2,st2,why2,reg2=link(r2)
        if st2=="linked" or (not u and u2): idr={**idr,**{k:v for k,v in r2.items() if v}}; u,st,why,reg_r=u2,st2,why2,reg2
    if st=="unlinked" and sha in P3:
        r3=P3[sha]; u3,st3,why3,reg3=link(r3)
        if st3=="linked" or (not u and u3): idr={**idr,**{k:v for k,v in r3.items() if v}}; u,st,why,reg_r=u3,st3,why3,reg3
    return idr,u,st,why,reg_r
FS={}
for sha in {x[0] for x in pages if x[0]}: FS[sha]=list(primary(sha))+["page"]
def folder(sha): return os.path.dirname(rel.get(sha,"") or "")
FOLD=collections.defaultdict(set); FDATES=collections.defaultdict(list)
for sha,v in FS.items():
    if v[2]=="linked" and folder(sha):
        FOLD[folder(sha)].add(v[1])
        for r in (ID.get(sha,{}),P2.get(sha,{})):
            try: FDATES[folder(sha)].append(_dt.date.fromisoformat((r.get("document_date") or "")[:10]))
            except Exception: pass
def name_ok(n,regname):
    a=toks(n); b=toks(regname)
    return any(lev(x,y)<=1 for x in a for y in b if len(x)>=3 and len(y)>=3)
fam=collections.Counter()
for sha,v in FS.items():
    idr,u,st,why,reg_r,basis=v
    if st=="linked": continue
    D=folder(sha); Us=FOLD.get(D,set())
    if len(Us)!=1: fam["no_single_patient_folder"]+=1; continue
    U=next(iter(Us)); R=reg.get(U)
    reads=[ID.get(sha,{}),P2.get(sha,{}),P3.get(sha,{})]
    bad=None
    for r in reads:
        ru=nu(r.get("uhid"))
        if ru and ru!=U:
            n0=r.get("patient_name") or ""
            other_person = ru in reg and name_ok(n0, reg[ru]["patient_name"])
            misread = lev(ru,U)<=2 and not other_person and (not n0 or REL.search(n0) or not toks(n0) or (R and name_ok(n0,R["patient_name"])))
            if not misread: bad="different_uhid_on_page"
        n=r.get("patient_name") or ""
        if n and not REL.search(n) and toks(n) and R and not name_ok(n,R["patient_name"]): bad=bad or "different_name_on_page"
    dd=None
    for r in reads:
        try: dd=dd or _dt.date.fromisoformat((r.get("document_date") or "")[:10])
        except Exception: pass
    L=ADM.get(U,[])
    FD=FDATES.get(D,[]); W=_dt.timedelta(days=7)
    in_adm=any(a and b and a-W<=dd<=b+W for _,a,b,_r in L) if dd else True
    in_fold=bool(FD) and dd is not None and min(FD)-W<=dd<=max(FD)+W
    if dd and not in_adm and not in_fold: bad=bad or "date_outside_admissions"
    if bad: fam[bad]+=1; FS[sha][3]=bad if why=="no_uhid" else why+"; "+bad; continue
    FS[sha]=[idr,U,"linked","",R,"folder family"]; fam["linked_by_folder"]+=1
print("family", dict(fam))
ISS={}
for l in open(f"{H}/adj/issuer.jsonl"):
    r=json.loads(l); ISS[r["sha256"]]=r
adjc=collections.Counter()
for l in open(f"{H}/adj/decisions.jsonl"):
    d=json.loads(l); sha=d["sha256"]
    if sha not in FS: continue
    cur=FS[sha]
    if d["decision"]=="linked" and d.get("uhid") and d["uhid"].upper() in reg:
        U=d["uhid"].upper(); FS[sha]=[cur[0],U,"linked","",reg[U],"adjudicated (Opus + Gemini)"]; adjc[d["group"]+"_linked"]+=1
    elif d["group"]=="B" and cur[2]=="linked":
        even_nums={nu(n.get("number")) for pg in ISS.get(sha,{}).get("pages",[]) for n in (pg.get("numbers") or []) if n.get("issuer")=="even"}
        if cur[1] in even_nums: adjc["B_kept_even_uhid"]+=1
        else: FS[sha]=[cur[0],cur[1],"unlinked","outside_document_not_confirmed",cur[4],""]; adjc["B_downgraded"]+=1
    elif d["decision"]!="linked" and cur[2]=="unlinked":
        FS[sha][3]=(cur[3]+"; " if cur[3] else "")+"adjudication: "+(d.get("reason") or "unresolved"); adjc["A_unresolved"]+=1
for l in open(f"{H}/adj2/decisions_final.jsonl"):
    d=json.loads(l); sha=d["sha256"]
    if sha not in FS: continue
    cur=FS[sha]
    if cur[2]=="unlinked" and d["decision"]=="linked" and d.get("uhid") and d["uhid"].upper() in reg:
        U=d["uhid"].upper(); FS[sha]=[cur[0],U,"linked","",reg[U],"adjudicated r2 (3 unanimous re-judges)"]; adjc["r2_linked"]+=1
    elif cur[2]=="unlinked" and d["decision"]!="linked":
        FS[sha][3]=(cur[3].split("; adjudication:")[0]+"; " if cur[3] else "")+"adjudication r2: "+(d.get("reason") or "unresolved")
print("adj", dict(adjc))
seen=set(); rows=[]; stat=collections.Counter(); pat=collections.defaultdict(lambda:{"files":set(),"pages":0,"forms":collections.Counter(),"dates":set(),"name":"","hosp":""})
for sha,pg,form,how,blank in pages:
    if (sha,pg) in seen: continue
    seen.add((sha,pg)); idr,u,st,why,reg_r,basis=FS.get(sha,[{},"","unlinked","no_file_id",None,""])
    ip_raw,adm_d,dis_d,adm_how=adm_match(u,idr.get("ip_number"),idr.get("document_date")) if st=="linked" else ("","","","")
    c=cat.get(form,{}); h=hosp(idr.get("hospital"),u)
    name=(reg_r or {}).get("patient_name") if st=="linked" else idr.get("patient_name","")
    rows.append([h,u or "", st, basis if st=="linked" else "", why, name or "", idr.get("patient_name",""), idr.get("age_sex",""), idr.get("ip_number",""), idr.get("document_date",""),
                 " + ".join(sorted(set(src.get(sha,[])))), rel.get(sha,""), sha[:16] if sha else "", pg, form, c.get("form_name",""), c.get("family",""), c.get("pulse_class",""), how, "" if blank is None else ("blank" if blank else ""), ip_raw, adm_d, dis_d, adm_how])
    stat[st]+=1
    if u: 
        P=pat[u]; P["hosp"]=P["hosp"] or h; P["files"].add(sha); P["pages"]+=1; P["forms"][c.get("form_name",form)]+=1
        if idr.get("document_date"): P["dates"].add(idr["document_date"])
        P["name"]=P["name"] or name or ""; P["status"]=st; P["why"]=why
rows.sort(key=lambda r:(r[0], r[1] or "~", r[5] or "~", r[21] or "~", r[9] or "", r[12], r[13]))
wb=Workbook(write_only=True); B=Font(bold=True)
def sheet(title,hdr,data):
    ws=wb.create_sheet(title); ws.append(hdr); [ws.append(x) for x in data]
sheet("Pages",["Hospital","UHID","Link status","Linked by","Why unlinked","Patient name (registry if linked)","Name as read on page 1","Age/sex","IP number","Document date","Source folder","Drive path","File id","Page","Form code","Form name","Family","Pulse class","Decided by","Blank","Admission (IP no.)","Admitted","Discharged","Admission matched by"],rows)
P=[[v["hosp"],u,v["status"],v["why"],v["name"],len(v["files"]),v["pages"],min(v["dates"]) if v["dates"] else "",max(v["dates"]) if v["dates"] else "","; ".join(f"{k} ({n})" for k,n in v["forms"].most_common())] for u,v in sorted(pat.items())]
sheet("Patients",["Hospital","UHID","Link status","Why unlinked","Patient name","Files","Pages","First date","Last date","Forms present (pages)"],P)
U=[r for r in rows if not r[1]]
sheet("No UHID read",["Hospital","UHID","Link status","Linked by","Why unlinked","Patient name (registry if linked)","Name as read on page 1","Age/sex","IP number","Document date","Source folder","Drive path","File id","Page","Form code","Form name","Family","Pulse class","Decided by","Blank","Admission (IP no.)","Admitted","Discharged","Admission matched by"],U)
notes=[["MRD scanned records by patient, built 11 Dec 2026"],["Rows: one per page, "+str(len(rows))+" pages from "+str(len({r[12] for r in rows}))+" files (Shwetha folder + Kotresh/Race Course Road folder, deduplicated by content)."],
 ["Identity: Gemini 3.5 Flash read page 1 of each file (UHID, IP number, name, age/sex, hospital, date). Applied to all pages of that file."],
 ["Link rule (Dr Bhardwaj, 11 Dec): linked only if the UHID exists in the KX registry, maps to one person, and a name token agrees; otherwise unlinked with a reason. "],
 ["Form labels: catalogue v1.3.1 title rule, 7-model panel, Sonnet/Opus escalation. Blind check ~97% overall."],
 ["Link status counts (pages): "+", ".join(f"{k} {v}" for k,v in stat.items())],
 ["Name mismatch usually means page 1 names someone else (attender or relative on a consent, referring doctor) or a different spelling; these stay unlinked by rule and need a second look before filing."],["Second pass: files unlinked from page 1 were re-read from pages 1-3 asking for the patient (not relative/attender/doctor); used only if it links or adds a UHID."],["Admission: matched within the linked patient's KX admissions (discharge summaries, discharged patients, current admissions): by IP number, else by document date within admission-1 day to discharge+1 day; ambiguous or not matched left blank."],["Folder family (Linked by = folder family): a file with no usable UHID of its own is linked to the single patient whose other files in the same vendor case folder are linked from their own pages, only if nothing in the file contradicts it: no different UHID, no different patient name (relative/attender names ignored), and any document date within 7 days of one of that patient's admissions. A UHID on the page that differs from the folder patient by one or two characters is treated as a misread only when the page name does not belong to that other UHID's person and does not contradict the folder patient. Folders holding files of more than one patient never link this way."],["Third pass: files still unlinked were re-read from all pages (up to 15) and the same rule applied."],["Adjudication (11 Dec): every file still unlinked, and every linked outside-hospital document, was re-read by Sonnet (who issued each patient number), judged by Opus against candidate patients' KX records, and independently confirmed by Gemini. Linked only when both named the same patient AND an anchor existed (an Even-issued UHID, or name plus a date inside the visit window); folder membership alone never linked. Outside documents whose number was not Even-issued and which were not confirmed were downgraded to unlinked. A blind Opus re-judge of 60 new links agreed 60/60."],["Second pass (11 Dec): remaining unlinked files searched across all Even patients (name, age, sex, visit within -60/+30 days) and re-adjudicated with all pages plus sibling-file identity; a link was kept only if Opus twice and Gemini once, blind, all named the same patient and an anchor existed."],["Read-only: nothing was written to Pulse or even-prod."]]
sheet("Method",["Notes"],notes)
out=f"{H}/MRD-scanned-records-by-patient-v5-2026-12-11.xlsx"; wb.save(out); print(out, len(rows), dict(stat), "patients", len(pat))

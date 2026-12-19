import json, sys, zipfile, subprocess, os, shutil
B='/Applications/BambuStudio.app/Contents/MacOS/BambuStudio'
src=sys.argv[1]; outroot=sys.argv[2]
variants=json.load(open(sys.argv[3]))
rows=[]
for name, over in variants.items():
    d=os.path.join(outroot,name); shutil.rmtree(d,ignore_errors=True); os.makedirs(d)
    tmf=os.path.join(d,'in.3mf')
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(tmf,'w',zipfile.ZIP_DEFLATED) as zo:
        extra=over.pop('__files',{}) if isinstance(over,dict) else {}
        for fn,txt in extra.items(): zo.writestr(fn,txt)
        for it in zi.infolist():
            if it.filename in extra: continue
            data=zi.read(it.filename)
            if it.filename=='Metadata/project_settings.config':
                cfg=json.loads(data)
                for k,v in over.items():
                    if isinstance(cfg.get(k),list) and not isinstance(v,list): v=[v]*len(cfg[k])
                    cfg[k]=v
                data=json.dumps(cfg,indent=1).encode()
            zo.writestr(it,data)
    subprocess.run([B,'--slice','0','--outputdir',d,tmf],stdout=open(d+'/log.txt','w'),stderr=subprocess.STDOUT)
    r=json.load(open(d+'/result.json'))
    if r.get('return_code')!=0: rows.append((name,None,r.get('error_string'))); continue
    p=r['sliced_plates'][0]; g=sum(f['total_used_g'] for f in p['filaments'])
    rows.append((name,p['total_predication'],round(g,1)))
    json.dump(p['feature_type_times'],open(d+'/features.json','w'),indent=1)
base=rows[0][1]
for n,t,g in rows:
    if t is None: print(f"{n:28s} FAILED {g}"); continue
    print(f"{n:28s} {int(t//3600)}h{int(t%3600//60):02d}m  {100*(t-base)/base:+6.1f}%  {g} g")

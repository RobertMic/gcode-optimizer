import sys,re
G=sys.argv[1]; layer=0; tool=None; feat=None; rows={}; E=0
for line in open(G):
    s=line.split(';')[0].strip()
    if line.startswith('; CHANGE_LAYER'): layer+=1; rows[layer]={'seq':[], 'ext':{}, 'tower_mm':0.0}
    elif line.startswith('; FEATURE:'): feat=line.split(':',1)[1].strip()
    m=re.match(r'^T(\d+)\b',s)
    if m and int(m.group(1))<200:
        tool=int(m.group(1))
        if layer: rows[layer]['seq'].append(tool)
    if layer and s.startswith(('G1','G2','G3')):
        m=re.search(r'E([-\d.]+)',s)
        if m and float(m.group(1))>0:
            e=float(m.group(1))
            if feat=='Prime tower': rows[layer]['tower_mm']+=e
            else: rows[layer]['ext'][tool]=rows[layer]['ext'].get(tool,0)+e
for l,r in rows.items():
    print(l,'tool seq',r['seq'],'| model extrusion by tool',{k:round(v) for k,v in r['ext'].items()},'| tower E',round(r['tower_mm']))

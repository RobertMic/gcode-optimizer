import re, sys, collections
def profile(p):
    tool=None; z=0; d=collections.Counter(); blocks=0
    for l in open(p):
        s=l.split(';')[0].strip()
        m=re.match(r'^T(\d+)$',s)
        if m and int(m.group(1))<200: tool=int(m.group(1))
        if re.match(r'^M620 S\dA',s): blocks+=1
        if re.match(r'^G[0-3] ',s):
            mz=re.search(r'Z([-\d.]+)',s)
            if mz: z=float(mz.group(1))
            me=re.search(r'E([-\d.]+)',s)
            if me and float(me.group(1))>0 and re.search(r'[XY]',s): d[(tool,round(z,2))]+=float(me.group(1))
    return d,blocks
a,ba=profile(sys.argv[1]); b,bb=profile(sys.argv[2])
bad=[(k,round(a[k],3),round(b[k],3)) for k in set(a)|set(b) if abs(a[k]-b[k])>0.01]
print('change blocks',ba,'->',bb,'| (tool,z) extrusion mismatches:',len(bad)); [print(' ',x) for x in sorted(bad,key=str)[:15]]

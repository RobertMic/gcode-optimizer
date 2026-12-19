"""Rough time estimate for Bambu G-code: trapezoid per move (stop at every corner, so it
over-estimates motion), plus dwell, heating and AMS swap allowances. Use for comparing, not absolutes."""
import re, sys, math
AMS = 57.0          # machine_load + unload time from the profile
HEAT_PER_DEG = 1.0  # rough s per degree for M109 changes
def est(path):
    x=y=z=0.0; F=1000.0; acc=10000.0; temp=220; t=0.0; nchg=0; zt=0.0
    for line in open(path):
        s=line.split(';')[0].strip()
        if not s: continue
        w=s.split(); c=w[0]
        if c=='M204':
            m=re.search(r'S([\d.]+)',s); acc=float(m.group(1)) if m else acc
        elif c=='M109':
            m=re.search(r'S(\d+)',s)
            if m: nt=int(m.group(1)); t+=abs(nt-temp)*HEAT_PER_DEG; temp=nt
        elif c=='M620' and re.match(r'M620 S\d+A',s): t+=AMS; nchg+=1
        elif c=='M400':
            m=re.search(r'S([\d.]+)',s); t+=float(m.group(1)) if m else 0
        elif c=='G4':
            m=re.search(r'([PS])([\d.]+)',s)
            if m: t+=float(m.group(2))/(1000 if m.group(1)=='P' else 1)
        elif c in('G0','G1','G2','G3'):
            v={k:float(val) for k,val in re.findall(r'([XYZEFIJ])([-\d.]+)',s)}
            if 'F' in v: F=v['F']
            nx,ny,nz=v.get('X',x),v.get('Y',y),v.get('Z',z)
            d=math.dist((x,y),(nx,ny))
            if c in('G2','G3') and ('I' in v or 'J' in v):
                r=math.hypot(v.get('I',0),v.get('J',0)); d=max(d, r*math.pi/2)  # crude
            dz=abs(nz-z); e=abs(v.get('E',0))
            L=max(math.hypot(d,dz), e if d==0 and dz==0 else 0)
            if L>0:
                vmax=F/60.0
                if dz>0 and d==0: vmax=min(vmax,20); a=500
                elif d==0: a=5000
                else: a=acc
                ta=vmax/a; da=vmax*ta
                mt= 2*math.sqrt(L/a) if L<da else (L-da)/vmax+2*ta
                t+=mt
                if dz>0: zt+=mt
            x,y,z=nx,ny,nz
    return t,nchg,zt
for p in sys.argv[1:]:
    t,n,zt=est(p); print(f'{p}: {t/60:7.1f} min  changes={n}  z-move time={zt/60:.1f} min')

"""Object manifest and conservative ENU obstacle envelope for the alpine demonstration."""
import numpy as np
import math,random,json
from pathlib import Path

def generate():
    rng=random.Random(8086)
    houses=[[-19,-37,13,9,.13,6.5],[10,-19,11,8,-.18,5.7],[-28,-7,14,9,.08,6.8],[17,6,10,7,-.22,5.4],
        [-29,17,9,7,.25,5.3],[26,-51,14,9,-.12,6.5],[38,15,12,8,-.23,6.1],[-53,-29,9,6,.25,4.3],
        [52,-6,9,7,-.3,5.1],[35,77,14,10,.4,6.7],[-33,98,11,7,.2,5.6]]
    industrial=[[-14,61,32,18,0,11],[-38,58,11,14,0,15],[-31,76,9,9,0,23],[-5,79,19,10,0,10],[8,58,9,28,0,6]]
    trees=[]
    for k in range(4000):
        x,y=rng.uniform(-123,123),rng.uniform(-123,123)
        if -52<x<20 and 38<y<90:continue
        if abs(x-(-6+6*math.sin(y*.036)))<6 or abs(y+63-7*math.cos(.04*x))<4:continue
        if any(abs(x-h)<w*.6+4 and abs(y-v)<d*.6+4 for h,v,w,d,*_ in houses):continue
        if any(math.hypot(x-h,y-b)<14 for h,b in [(-103,-115),(103,18),(-103,-103)]):continue
        if any((x-a)**2+(y-b)**2<18 for a,b,*_ in trees):continue
        dense=math.sin(x*.082+math.sin(y*.04))+math.cos(y*.094)+math.cos(x*.064+y*.07)
        if abs(x)<52 and -84<y<36:
            if abs(x)<13 or (-33<x<25 and y<-26) or rng.random()<.84:continue
        elif dense<-.8 and rng.random()<.75:continue
        h=rng.uniform(5,16.7)
        broad=rng.random()<(0.65 if abs(x)<42 else .22)
        if broad:h*=.73
        trees.append([round(x,2),round(y,2),round(h,2),int(broad)])
    return dict(houses=houses,works=industrial,trees=trees)

def envelope(v):
    from scipy.interpolate import RegularGridInterpolator
    data=json.loads((Path(__file__).parent/'dist/valley.json').read_bytes())
    x,y=np.array(v['x']),np.array(v['y'])
    e,n=np.meshgrid(x,y)
    z=np.asarray(v['z'])
    height=RegularGridInterpolator((y,x),z)
    roof=z.copy()
    pad=math.hypot(x[1]-x[0],y[1]-y[0])
    for a,b,w,d,r,h in data['houses']+data['works']:
        u=(e-a)*math.cos(r)+(n-b)*math.sin(r)
        t=(n-b)*math.cos(r)-(e-a)*math.sin(r)
        mask=(abs(u)<w/2+pad+1)&(abs(t)<d/2+pad+1)
        roof[mask]=np.maximum(roof[mask],float(height([[b,a]])[0])+h+3.8)
    for a,b,h,k in data['trees']:
        radius=h*(.34 if k else .23)+pad
        mask=((e-a)**2+(n-b)**2)<=radius*radius
        roof[mask]=np.maximum(roof[mask],float(height([[b,a]])[0])+h+.7)
    return dict(v,surface=roof.tolist())

if __name__=='__main__':
    data=generate()
    print(len(data['trees']))
    (Path(__file__).parent/'dist/valley.json').write_text(json.dumps(data))

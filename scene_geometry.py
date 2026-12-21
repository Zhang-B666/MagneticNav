"""Metric terrain and feature geometry. Only evidence-backed surfaces are sampled.

Rows increase northwards. Heights are in the same local coordinate frame as
the input asset. Never treat a safety envelope as an observed surface.
"""
from collections import Counter
import math
import re

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import (
    binary_closing, binary_erosion, gaussian_filter, map_coordinates, maximum_filter,
    uniform_filter, distance_transform_edt,
)
from rasterio.features import shapes
from cloud_scene import store_block
from resource_ready import proxy_reason

MAX_TREES=16000
MAX_BUILDINGS=6000
MAX_ROAD_NODES=160000

def _sample(z,shape):
    if z.shape==shape:return z
    axes=[np.linspace(0,n-1,m) for n,m in zip(z.shape,shape)]
    return map_coordinates(z,np.meshgrid(*axes,indexing='ij'),order=1)

def _error(source,work):
    if source.shape==work.shape:
        return float(np.max(np.abs(source-work)))
    rows,cols=source.shape
    x=np.linspace(0,work.shape[1]-1,cols)
    y=np.linspace(0,work.shape[0]-1,rows)
    err=0.
    stride=min(64,max(1,262144//cols))
    for i in range(0,rows,stride):
        window=np.meshgrid(y[i:i+stride],x,indexing='ij')
        err=max(err,float(np.abs(source[i:i+stride]-map_coordinates(work,window,order=1)).max()))
    return err

def _block(s,key,shape):
    if not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('源数据标识有误')
    return np.memmap(s.DATA/'relief'/(key+'.bin'),mode='r',dtype='<f4',shape=tuple(shape))

def _fit_ground(points,working,box,count):
    """Locally interpolate classified ground between the fixed geology nodes.

    Fit differences from the registered ground rather than absolute elevations.
    Reject isolated spikes, taper into gaps, and keep every original node exact.
    """
    west,south,east,north=box
    ny,nx=working.shape[0]-1,working.shape[1]-1
    scale=min(1024//max(nx,ny),int(math.sqrt(.5*count/working.size)))
    if scale<2:return working,{}
    shape=(scale*ny+1,scale*nx+1)
    sums=np.zeros(shape,dtype='f4')
    weights=np.zeros_like(sums)
    radius=max(1.,2*max((east-west)/nx,(north-south)/ny))
    accepted=0
    for start in range(0,len(points),400000):
        chunk=points[start:start+400000]
        q=chunk[chunk['cls']==2]
        if not len(q):continue
        x=((q['x']-west)*(nx/(east-west))).clip(0,nx)
        y=((q['y']-south)*(ny/(north-south))).clip(0,ny)
        dz=q['z']-map_coordinates(working,(y,x),order=1,mode='nearest')
        use=np.abs(dz)<=radius
        accepted+=int(use.sum())
        i=np.rint(x[use]*scale).astype(int)
        j=np.rint(y[use]*scale).astype(int)
        np.add.at(sums,(j,i),dz[use])
        np.add.at(weights,(j,i),1.)
    if not accepted:return working,{}
    strength=gaussian_filter(weights,.8)
    delta=gaussian_filter(sums,.8)/np.maximum(strength,.4)
    delta-=_sample(delta[::scale,::scale],shape)
    result=_sample(working,shape)+delta
    result[::scale,::scale]=working
    return result,dict(factor=scale,accepted=accepted,total=count,
                       unsupportedNodes=int((strength<.01).sum()),nodes=int(result.size))

def _ring(ring,box):
    # Quantization can put a clipped point just outside an odd-sized selection.
    out=[]
    for x,y in ring:
        p=[max(box[0],min(box[2],round(x,3))),max(box[1],min(box[3],round(y,3)))]
        if not out or p!=out[-1]:out.append(p)
    if len(out)>1 and out[0]==out[-1]:out.pop()
    return out

def _paths(points,box):
    """Liang–Barsky segment clipping; never join across an excursion outside."""
    path=[]
    for (x,y),(u,v) in zip(points,points[1:]):
        a,b=0.,1.
        dx,dy=u-x,v-y
        for p,q in ((-dx,x-box[0]),(dx,box[2]-x),(-dy,y-box[1]),(dy,box[3]-y)):
            if p<0:a=max(a,q/p)
            elif p>0:b=min(b,q/p)
            elif q<0:b=-1.
        if b-a<=1e-8 or math.hypot(dx,dy)*(b-a)<.01:continue
        start,end=(x+dx*a,y+dy*a),(x+dx*b,y+dy*b)
        if path and math.dist(path[-1],start)>.002:
            yield path
            path=[]
        if not path:path.append(start)
        path.append(end)
    if path:yield path

class Surface:
    """Identical ENU footprint for every layer, independent sample counts."""
    def __init__(self,s,asset,box):
        self.box=box
        self.west,self.south,e,n=box
        self.dx,self.dy=e-self.west,n-self.south
        p=asset['preview']
        self.meta=m=asset.get('manifest',{})
        working=np.asarray(p['z'],dtype='<f4')
        ground=working
        top=None
        self.fit={}
        if m.get('local_cloud'):
            key=m['local_cloud']
            if not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('点云标识有误')
            points=np.load(s.DATA/'cloud_sources'/(key+'.npy'),mmap_mode='r')
            count=int(m.get('class_counts',{}).get('2',0))
            ground,self.fit=_fit_ground(points,working,box,count)
        elif m.get('relief'):
            ground,top=_block(s,m['relief'],[2,*m['render_shape']])
        elif m.get('bed_key'):
            ground=_block(s,m['bed_key'],m['source_shape'])
            if m.get('top_key'):top=_block(s,m['top_key'],ground.shape)
        elif m.get('surface_stored') and not m.get('local_cloud') and not m.get('surface_method'):
            top=np.asarray(p.get('_native_surface',p['surface']),dtype='f4')
        self.step=max(self.dx/(ground.shape[1]-1),self.dy/(ground.shape[0]-1))
        self.sim_step=max(self.dx/(working.shape[1]-1),self.dy/(working.shape[0]-1))
        self.error=m.get('bed_error_m')
        self.guard_key=None
        self.guard_shape=None
        if working.shape!=ground.shape:
            # Re-evaluate historical assets from their fine surface. The
            # solver consumes this contact guard independently of geological Z.
            from survey import _residual_guard
            x=np.linspace(self.west,e,ground.shape[1])
            y=np.linspace(self.south,n,ground.shape[0])
            guard,self.error=_residual_guard(x,y,ground,top,np.asarray(p['x']),np.asarray(p['y']),working)
            self.guard_key=store_block(s,(working+guard).astype('<f4').tobytes())
            self.guard_shape=list(working.shape)
        if self.error is None:self.error=_error(ground,working)
        self.vis=_sample(ground,tuple(min(n,1025) for n in ground.shape))
        self.visual_error=_error(ground,self.vis) if ground is not self.vis else 0.
        # Floor the resolution in metres, not samples, to avoid losing small
        # local sites to world-scale morphology filters.
        self.pitch=max(.20,min(.60,self.step),self.dx/1024,self.dy/1024)
        if m.get('local_cloud') and count>0:
            # Do not rasterize sparse one-metre returns on a 20 cm support:
            # that would split walls and zero out the canopy between samples.
            self.pitch=max(self.pitch,min(1.20,math.sqrt(self.dx*self.dy/count)))
        self.h=max(2,round(self.dy/self.pitch)+1)
        self.w=max(2,round(self.dx/self.pitch)+1)
        self.sy,self.sx=(self.h-1)/self.dy,(self.w-1)/self.dx
        self.ground=_sample(self.vis,(self.h,self.w))
        self.top=_sample(top,(self.h,self.w)) if top is not None else None
        self.canopy=self.roofs=self.bridge=None
        if m.get('local_cloud'):self._classified(points)
        self.bed_key=store_block(s,self.vis.astype('<f4',copy=False).tobytes())

    def _classified(self,points):
        self.canopy=np.zeros_like(self.ground)
        self.roofs=np.zeros_like(self.ground)
        self.bridge=np.zeros_like(self.ground)
        for i in range(0,len(points),400000):
            chunk=points[i:i+400000]
            kind=chunk['cls']
            for out,keep in ((self.canopy,(kind>=3)&(kind<=5)),(self.roofs,kind==6),(self.bridge,kind==17)):
                if not keep.any():continue
                q=chunk[keep]
                x=np.rint((q['x']-self.west)*self.sx).astype(int).clip(0,self.w-1)
                y=np.rint((q['y']-self.south)*self.sy).astype(int).clip(0,self.h-1)
                np.maximum.at(out,(y,x),q['z']-self.ground[y,x])

    def pixel(self,poly):
        return [((x-self.west)*self.sx,(y-self.south)*self.sy) for x,y in poly]

    def xyz(self,x,y,z_offset=0):
        # PlaneGeometry uses the SW--NE diagonal, unlike a bilinear sampler.
        h,w=self.vis.shape
        u=min(w-1,max(0,(x-self.west)*(w-1)/self.dx))
        v=min(h-1,max(0,(y-self.south)*(h-1)/self.dy))
        i,j=min(int(u),w-2),min(int(v),h-2)
        u,v=u-i,v-j
        a=self.vis
        z=(1-max(u,v))*float(a[j,i])+min(u,v)*float(a[j+1,i+1])
        z+=max(u-v,0)*float(a[j,i+1])+max(v-u,0)*float(a[j+1,i])
        return [round(x,3),round(y,3),round(z+z_offset,3)]

    def pixels(self,poly,holes=()):
        xy=self.pixel(poly)
        xs,ys=zip(*xy)
        i,j=max(0,int(min(xs))),max(0,int(min(ys)))
        patch=Image.new('1',(min(self.w-1,int(max(xs)))-i+1,min(self.h-1,int(max(ys)))-j+1))
        draw=ImageDraw.Draw(patch)
        draw.polygon([(x-i,y-j) for x,y in xy],1)
        for hole in holes:
            if len(hole)>=3:draw.polygon([(x-i,y-j) for x,y in self.pixel(hole)],0)
        rows,cols=np.nonzero(np.asarray(patch))
        return rows+j,cols+i

def _area(poly):
    return abs(sum(x*v-y*u for (x,y),(u,v) in zip(poly,poly[1:]+poly[:1])))*.5

def _volume(grid,poly,kind,tag_height=0,source=None):
    if len(poly)<3 or _area(poly)<(.15 if kind=='bridge' else 5):return
    feet=[grid.xyz(x,y)[2] for x,y in poly]
    pix=grid.pixels(poly)
    ground=grid.ground[pix]
    if not ground.size:return
    base=min(min(feet),float(ground.min()))-.35
    datum=float(np.median(ground))
    # Absolute roof elevations avoid adding a hill slope twice.
    observed=None
    support=grid.bridge if kind=='bridge' else grid.roofs
    if support is not None:
        hit=support[pix]>.4
        if hit.sum()>=3:
            observed=float(np.percentile((ground+support[pix])[hit],75))
            source='cloud'
    elif grid.top is not None:
        top=grid.top[pix]
        if np.median(top-ground)>(.5 if kind=='bridge' else 2):
            observed=float(np.percentile(top,75))
            source='surface'
    if kind=='bridge':
        # Deck height without a scan is an estimate between its approaches.
        top=observed if observed is not None else max(feet)+.2
        return [poly,round(top-.55,3),round(top,3),'bridge']
    if observed is None:
        if tag_height:source=source or 'tag'
        else:source='estimate'
        height=tag_height or min(16,max(4.5,math.sqrt(_area(poly))*.52))
        observed=datum+height
    return [poly,round(base,3),round(max(max(feet)+.25,observed),3),source]

def _roads(grid,poly,width,bridge,remaining):
    for path in _paths(poly,grid.box):
        if bridge:
            for (x,y),(u,v) in zip(path,path[1:]):
                f=.5*width/math.hypot(u-x,v-y)
                a,b=(v-y)*f,(x-u)*f
                ring=_ring([(x+a,y+b),(u+a,v+b),(u-a,v-b),(x-a,y-b)],grid.box)
                slab=_volume(grid,ring,'bridge')
                if slab:yield slab
        else:
            route=[grid.xyz(*path[0],.10)]
            for (x,y),(u,v) in zip(path,path[1:]):
                n=max(1,math.ceil(math.hypot(u-x,v-y)/2.5))
                if n+len(route)>remaining:break
                for i in range(1,n+1):
                    route.append(grid.xyz(x+(u-x)*i/n,y+(v-y)*i/n,.10))
            if len(route)>1:
                remaining-=len(route)
                yield [route,width]

def _water(grid,ring,holes,river=False):
    # Only model connected, nearly horizontal surfaces. Do not extrude
    # mountain riverbanks or a coarse shore outlier into a tilted water slab.
    if len(ring)<3 or _area(ring)<8:return
    pix=grid.pixels(ring,holes)
    z=grid.ground[pix]
    if len(z)<10:return
    lo,level,hi=np.percentile(z,[10,50,90])
    if hi-lo>1.5 or float(z.min())<level-1:return
    if river:
        # Elevated cross sections are often bridge or embankment artefacts.
        # Approximate open water by a low level, with higher terrain occluding
        # the polygon rather than raising a sheet above low-lying approaches.
        level=min(level,lo+.12)
    def flat(vertices):return [[x,y,round(float(level)+.08,3)] for x,y in vertices]
    return [flat(ring),[flat(hole) for hole in holes if len(hole)>=3]]

def _inferred_polygons(grid,kind,known):
    """Polygonize connected classified roofs, decks or a distinct flat elevated patch."""
    raster=grid.roofs if kind=='building' else grid.bridge
    if raster is None:
        if grid.top is None or grid.step>2 or kind=='bridge':return
        cover=grid.top-grid.ground
        candidate=(cover>2.8)&(cover<300)
    else:
        candidate=raster>(1.5 if kind=='building' else .4)
    if not candidate.any():return
    closed=binary_closing(candidate,iterations=max(1,round(.75/grid.pitch)))
    if raster is None:
        # Ignore the bilinear transition at a sharp roof edge when checking
        # for a flat supporting surface.
        interior=binary_erosion(candidate,iterations=max(1,math.ceil(grid.step/grid.pitch)))
    count=0
    for item,value in shapes(closed.astype('u1'),mask=closed):
        if count>=3000:return
        raw=item['coordinates'][0]
        if len(raw)>2500:continue
        ring=_ring([(grid.west+(x-.5)/grid.sx,grid.south+(y-.5)/grid.sy) for x,y in raw[:-1]],grid.box)
        if len(ring)<3 or _area(ring)<(10 if kind=='building' else 2):continue
        pix=grid.pixels(ring)
        occupied=known[pix]
        if not occupied.size or occupied.mean()>.18:continue
        if raster is None:
            # Unclassified elevated surfaces need strong independent evidence:
            # compact rectangular plan and a low-variance roof, not tree peaks.
            x,y=zip(*ring)
            area=_area(ring)
            if area<18 or area<.70*(max(x)-min(x))*(max(y)-min(y)):continue
            obs=grid.top[pix][interior[pix]]
            if len(obs)<max(12,.25*len(occupied)) or np.std(obs)>1.1:continue
        count+=1
        yield ring

def _forest(grid,layer,singles):
    """Local-maxima canopy estimates. Never infer tree presence from rocky relief alone."""
    trees=[]
    sources=Counter()
    used=np.zeros(layer.shape,dtype=bool)
    # Keep stems off built surfaces and bound inferred crowns against roads.
    blocked=layer>=3
    clearance=distance_transform_edt(~blocked,sampling=(1/grid.sy,1/grid.sx)) if blocked.any() else None
    def plant(j,i,h,r,source,point=None):
        if used[j,i] or blocked[j,i] or not 1.5<h<75 or len(trees)>=MAX_TREES:return
        if clearance is not None:
            if clearance[j,i]<.65:return
            if source=='landcover':r=min(r,clearance[j,i])
        xyz=grid.xyz(*(point or (grid.west+i/grid.sx,grid.south+j/grid.sy)))
        trees.append([*xyz,round(float(h),2),round(float(r),2)])
        sources[source]+=1
        n=max(1,int(r*1.23/grid.pitch))
        used[max(j-n,0):j+n+1,max(i-n,0):i+n+1]=1

    # Height of mapped single trees can be measured, tagged or inferred.
    cover=grid.canopy
    if cover is None and grid.top is not None:
        cover=np.maximum(0,grid.top-grid.ground)
    rng=np.random.default_rng(27)
    for point,tag in singles[:10000]:
        x,y=point
        j,i=round((y-grid.south)*grid.sy),round((x-grid.west)*grid.sx)
        if cover is not None:
            h=float(np.max(cover[max(j-1,0):j+2,max(i-1,0):i+2]))
            if h<2.5:continue
            source='cloud' if grid.canopy is not None else 'surface'
        else:
            h=tag or float(rng.uniform(7,15))
            source='osm'
        plant(j,i,h,min(6.,.23*h),source,point)

    if cover is not None:
        sigma=max(.7,.77/grid.pitch)
        smooth=gaussian_filter(cover,sigma)
        window=max(3,2*round(1.9/grid.pitch)+1)
        peak=(smooth==maximum_filter(smooth,size=window))&(smooth>2.8)&~blocked
        if grid.canopy is None:
            rough=np.sqrt(np.maximum(0,uniform_filter(cover**2,window)-uniform_filter(cover,window)**2))
            peak&=(rough>1.3)&(smooth<38)&((layer==1)|(layer==2))
        ys,xs=np.where(peak)
        for k in np.argsort(-smooth[ys,xs],kind='stable')[:50000]:
            j,i=ys[k],xs[k]
            if used[j,i]:continue
            ht=float(np.max(cover[max(j-1,0):j+2,max(i-1,0):i+2]))
            # Estimate crown radius from connected support at 50% of peak height.
            n=max(1,round(min(5.5,max(2,ht*.24))/grid.pitch))
            crown=smooth[max(j-n,0):j+n+1,max(i-n,0):i+n+1]
            radius=math.sqrt(np.count_nonzero(crown>ht*.5)/math.pi)*grid.pitch
            rad=min(5.5,max(.9,min(ht*.205,radius)))
            plant(j,i,ht,rad,'cloud' if grid.canopy is not None else 'surface')
            if len(trees)>=MAX_TREES:break
    elif (layer==2).any():
        # Spatially shuffled candidate cells prevent truncation from removing
        # the northern half of a large forest when the instance budget is full.
        rng=np.random.default_rng(21)
        stride=max(1,round(6/grid.pitch))
        cells=np.mgrid[:grid.h:stride,:grid.w:stride].reshape(2,-1).T
        candidates=cells+rng.integers(0,stride,cells.shape)
        valid=candidates[(candidates[:,0]<grid.h)&(candidates[:,1]<grid.w)]
        valid=valid[layer[valid[:,0],valid[:,1]]==2]
        for j,i in rng.permutation(valid):
            ht=float(rng.uniform(8,19))
            plant(j,i,ht,ht*.22,'landcover')
            if len(trees)>=MAX_TREES:break
    return trees,dict(sources)

def compose(s,a,box,features,cover_map=None):
    g=Surface(s,a,box)
    m=g.meta
    mask=Image.new('L',(g.w,g.h))
    draw=ImageDraw.Draw(mask)
    priority=['grass','forest','water','road','building','bridge','tree']
    buildings,bridges,waters,roads,singles=[],[],[],[],[]
    road_budget=MAX_ROAD_NODES
    warnings=[]
    river_count=river_surfaces=0
    known_decks=Image.new('1',mask.size)
    deck_draw=ImageDraw.Draw(known_decks)
    for feature in sorted(features,key=lambda v:priority.index(v[0])):
        typ,poly,level,holes=feature[:4]
        if typ=='tree':
            singles.append((poly[0],level))
            continue
        if typ in ('road','bridge'):
            if typ=='bridge':
                for slab in _roads(g,poly,level,True,0):
                    if len(bridges)>=3000:break
                    bridges.append(slab)
                    deck_draw.polygon(g.pixel(slab[0]),1)
            else:
                for road in _roads(g,poly,level,False,road_budget):
                    roads.append(road)
                    road_budget-=len(road[0])
                    draw.line(g.pixel([p[:2] for p in road[0]]),4,width=max(1,round(level/g.pitch)))
            continue
        ring=_ring(poly,box)
        if len(ring)<3:continue
        draw.polygon(g.pixel(ring),{'grass':1,'forest':2,'water':3,'building':5}[typ])
        for hole in holes:
            if len(hole)>2:draw.polygon(g.pixel(hole),0)
        if typ=='building' and len(buildings)<MAX_BUILDINGS:
            volume=_volume(g,ring,typ,level,feature[4] if len(feature)>4 else None)
            if volume:buildings.append(volume)
        if typ=='water':
            river=len(feature)>4 and feature[4]=='river'
            water=_water(g,ring,holes,river)
            if river:
                river_count+=1
                if water:river_surfaces+=1
            if water:waters.append(water)
    layer=np.array(mask)
    if cover_map is not None:
        regional=np.array(Image.fromarray(cover_map).resize((g.w,g.h),Image.Resampling.NEAREST))
        layer[(layer<=1)&(regional==2)]=2
        layer[(layer==0)&(regional==3)]=3
    # Recover explicit roofs/decks from unreferenced local LAS and dual-surface data.
    for kind,collection,known in [('building',buildings,layer>=3),('bridge',bridges,np.asarray(known_decks))]:
        for ring in _inferred_polygons(g,kind,known):
            if len(collection)>=(MAX_BUILDINGS if kind=='building' else 3000):break
            volume=_volume(g,ring,kind)
            if volume and (kind=='bridge' or volume[3] in ('surface','cloud')):
                collection.append(volume)
                layer[g.pixels(ring)]=5 if kind=='building' else 4
    layer[np.asarray(known_decks)]=4
    trees,tree_sources=_forest(g,layer,singles)
    sources=dict(Counter(o[3] for o in buildings))
    proxy=proxy_reason(m)
    ground_type=('surface_proxy' if proxy else 'mesh' if m.get('data_kind')=='mesh' else
                 'survey' if m.get('geometry') in ('lidar','classified') or m.get('doi') else 'local')
    mode=('classified' if g.canopy is not None else 'paired' if g.top is not None else
          'mesh' if m.get('data_kind')=='mesh' else 'landcover' if features or cover_map is not None else 'terrain')
    if proxy:warnings.append(proxy)
    if sources.get('estimate') or tree_sources.get('landcover') or tree_sources.get('osm'):
        warnings.append('部分地物位置或高度由分类和轮廓推演')
    if len(trees)>=MAX_TREES or len(buildings)>=MAX_BUILDINGS or len(bridges)>=3000:
        warnings.append('地物数量已达场景上限，请缩小测区核对细节')
    if g.visual_error>.1:warnings.append('显示网格已简化，保留原始测绘数据')
    if bridges:warnings.append('桥厚与缺测桥高使用近似值')
    if river_surfaces:warnings.append('河道范围来自地图，水位按低位地面估计')
    if river_count>river_surfaces:warnings.append(f'有 {river_count-river_surfaces} 片河段因高程或范围不足未建水面')
    quality=dict(ground=ground_type,geometry=mode,groundStepM=round(g.step,4),
                 simulationStepM=round(g.sim_step,4),maxBedErrorM=round(float(g.error),4),
                 maxDisplayErrorM=round(g.visual_error,4),heightSources=sources,
                 treeSources=tree_sources,groundFit=g.fit,warnings=warnings)
    source='地表代替裸地' if proxy else '地面高程'
    guard=dict(terrainGuardKey=g.guard_key,terrainGuardShape=g.guard_shape) if g.guard_key else {}
    return dict(**guard,terrain=g.bed_key,shape=list(g.vis.shape),mask=store_block(s,layer.tobytes()),
                maskShape=[g.h,g.w],worldcover=cover_map is not None,
                source=source,spacing=round(g.step,3),trees=trees,buildings=buildings,
                canopy='分类回波' if g.canopy is not None else '地表起伏推断' if g.top is not None else '林地范围推演',
                roadPaths=roads,bridgeDecks=bridges,waterPolygons=waters,quality=quality,
                water=bool((layer==3).any()),roads=bool((layer==4).any()),error=float(g.error))

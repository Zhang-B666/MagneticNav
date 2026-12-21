"""One immutable local ENU scene for planning, motion checks and Webots contacts.

The planning surface bounds obstacles from above. Independent obstacle solids are
also checked along each flown segment, before acquiring magnetic samples.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import uuid

import numpy as np

SCHEMA=1
MESH_MARGIN_M=.02
# collision_webots.attach writes GUIDE_COLLISION_DEM at +5 cm. Both it
# and the world writer round elevations, origin and spacing to 6 decimals.
NATIVE_OFFSET_M=.05
ROUNDING_M=.5e-6


def _shape(s,asset,world):
    p=asset['preview']
    x,y,bed=(np.asarray(p[k],float) for k in ('x','y','z'))
    top=np.asarray(p.get('surface',bed),float)
    if top.shape!=bed.shape:
        from scipy.ndimage import map_coordinates
        top=map_coordinates(top,np.meshgrid(*[np.linspace(0,t-1,k) for t,k in zip(top.shape,bed.shape)],indexing='ij'),order=1)
    if world.get('terrainGuardKey'):
        import re
        key=world['terrainGuardKey']
        if not re.fullmatch('[a-f0-9]{64}',key) or tuple(world['terrainGuardShape'])!=bed.shape:
            raise ValueError('高精度地形包络与工作网格不一致')
        guard=np.fromfile(s.DATA/'relief'/(key+'.bin'),dtype='<f4').reshape(bed.shape)
        top=np.maximum(top,guard)
    if bed.shape!=(len(y),len(x)) or min(bed.shape)<2 or not all(np.isfinite(a).all() for a in (x,y,bed,top)):
        raise ValueError('碰撞地形含缺测或行列不一致')
    # Margin for mesh-to-grid quantisation. The scientific bare terrain is untouched.
    source=asset.get('manifest',{})
    if source.get('visual_key') or (source.get('resolution_m') and 'surface' in p):
        top=np.maximum(top,bed)+MESH_MARGIN_M
    geometry={k:world.get(k,[]) for k in ('trees','buildings','bridgeDecks')}
    encoded=json.dumps(geometry,allow_nan=False,separators=(',',':')).encode()
    revision=world.get('revision') or hashlib.sha256(encoded).hexdigest()
    h=hashlib.sha256((str(SCHEMA)+'|'+str(revision)).encode())
    for a in (x,y,bed,top):h.update(a.astype('<f8',copy=False).tobytes())
    h.update(encoded)
    return x,y,np.maximum(bed,top),geometry,revision,h.hexdigest()


def _cells(x,y,contact,objects):
    """Cover every intercepted cell's four corners, including thin features."""
    nx,ny=len(x),len(y)
    sx,sy=(nx-1)/(x[-1]-x[0]),(ny-1)/(y[-1]-y[0])
    grid=contact.copy()
    def paint(row,left,right,top):
        lo=max(0,math.floor(left))
        hi=min(nx,math.floor(right)+2)
        if hi>lo:
            v=grid[row:row+2,lo:hi]
            np.maximum(v,top,out=v)
    for a,b,z,h,r in objects['trees']:
        u,v=(a-x[0])*sx,(b-y[0])*sy
        radius=tree_radius(r)
        ry=radius*sy
        for row in range(max(0,math.floor(v-ry)),min(ny-1,math.floor(v+ry)+1)):
            dy=max(0,row-v,v-row-1)/sy
            half=sx*math.sqrt(max(0.,radius**2-dy**2))
            paint(row,u-half,u+half,z+h)
    for ring,base,top,_ in objects['buildings']+objects['bridgeDecks']:
        if len(ring)<3 or top<=base:raise ValueError('地物轮廓或高度无效')
        xy=[((a-x[0])*sx,(b-y[0])*sy) for a,b in ring]
        for row in range(max(0,math.floor(min(q[1] for q in xy))),min(ny-1,math.floor(max(q[1] for q in xy))+1)):
            # Conservative horizontal extent of this strip. Concave outlines
            # are tested against the actual polygon during flight.
            crossings=[]
            a,b=xy[-1]
            for c,d in xy:
                if row<=d<=row+1:crossings.append(c)
                if b!=d:
                    for pos in (row,row+1):
                        if min(b,d)<=pos<=max(b,d):crossings.append(a+(c-a)*(pos-b)/(d-b))
                a,b=c,d
            if crossings:paint(row,min(crossings),max(crossings),top)
    return grid


def tree_radius(r):
    # World vegetation instances vary slightly in width and branch extension.
    return r*1.3


def _files(s,asset,world):
    x,y,contact,objects,revision,key=_shape(s,asset,world)
    counts=dict(trees=len(objects['trees']),buildings=len(objects['buildings']),bridges=len(objects['bridgeDecks']))
    cache=s.DATA/'terrain_cache'
    cache.mkdir(exist_ok=True)
    path=cache/('collision_'+key+'.npz')
    if not path.is_file():
        tmp=cache/(uuid.uuid4().hex+'.npz')
        grid=_cells(x,y,contact,objects)
        np.savez_compressed(tmp,x_m=x,y_m=y,elevation_m=grid,contact=contact,
            solids=json.dumps(objects,allow_nan=False,separators=(',',':')),source_name='Flight envelope '+key[:12])
        try:os.replace(tmp,path)
        except PermissionError:
            if not path.exists():raise
            tmp.unlink(missing_ok=True)
    return dict(revision=revision,counts=counts,key=key,path=str(path),schema=SCHEMA)


def preview(s,asset,world):
    meta=_files(s,asset,world)
    with np.load(meta['path'],allow_pickle=False) as grid:
        return dict(surface=grid['elevation_m'].tolist(),revision=meta['revision'],counts=meta['counts'])


def prepare(s,asset,cfg):
    import world_builder
    world,path=world_builder.build(s,asset,False,with_path=True)
    meta=_files(s,asset,world)
    meta['scene_path']=str(path)
    cfg['_collision']=meta
    if asset.get('provider')=='npz':cfg['_ground_path']=asset['path']
    else:
        p=asset['preview']
        path=Path(meta['path']).with_name('ground_'+meta['key']+'.npz')
        if not path.exists():
            tmp=path.with_name(uuid.uuid4().hex+'.npz')
            np.savez_compressed(tmp,x_m=p['x'],y_m=p['y'],elevation_m=p['z'],source_name='Survey bed')
            os.replace(tmp,path)
        cfg['_ground_path']=str(path)
    cfg['_web_surface']='world_3d_guard'
    cfg['terrain'].update(path=meta['path'],provider='npz',fallback_provider=None,
                          max_points_per_axis=max(len(asset['preview'][k]) for k in ('x','y')),
                          collision_points_per_axis=max(len(asset['preview'][k]) for k in ('x','y')))


def freeze(cfg,folder):
    """Worker never accesses live world or network. Keep its inputs with the run."""
    meta=cfg['_collision']
    if 'scene_path' in meta:
        scene=Path(meta.pop('scene_path'))
        try:os.link(scene,folder/'scene.json')
        except OSError:shutil.copyfile(scene,folder/'scene.json')
    src=Path(meta['path'])
    dest=Path(folder)/'collision.npz'
    tmp=Path(folder)/('world-'+uuid.uuid4().hex+'.npz')
    try:os.link(src,tmp)
    except OSError:shutil.copyfile(src,tmp)
    os.replace(tmp,dest)
    tmp.unlink(missing_ok=True)
    meta['path']=cfg['terrain']['path']=str(dest)


def archived(folder):
    model=json.loads((folder/'scene.json').read_bytes())
    meta=json.loads((folder/'terrain_manifest.json').read_bytes())
    if meta.get('world_revision')!=model['revision']:raise ValueError('实验快照与碰撞场景版本不一致')
    with np.load(folder/'collision.npz',allow_pickle=False) as grid:
        counts=dict(trees=len(model['trees']),buildings=len(model['buildings']),bridges=len(model.get('bridgeDecks',[])))
        model['guard']=dict(surface=grid['elevation_m'].tolist(),revision=model['revision'],counts=counts)
    return model

def body_radius(cfg):
    """Rotation-invariant hull including rotor and rigid probe reach."""
    info=cfg.get('_web_airframe',{}).get('info',{})
    quad=cfg.get('_quad',{})
    span=info.get('rotor_span_m',.6)
    diameter=quad.get('diameter_m',info.get('resolved',{}).get('diameter_m',info.get('assembly',{}).get('size',.24)))
    dims=info.get('dimensions_m',[.36,.3,.12])
    radius=max(math.hypot(*dims)/2,(span+diameter)/2)
    if quad:radius=max(radius,math.hypot(*quad['options']['payload_center_m'])+.03)
    for mag in cfg.get('magnetometers',[]):
        radius=max(radius,math.hypot(*mag.get('lever_arm_body_m',[0,0,0]))+.045)
    return float(radius)


def check_start(cfg):
    meta=cfg['_collision']
    radius=meta['body_radius_m']=body_radius(cfg)
    x,y,z=cfg['drone']['initial_position_enu_m']
    with np.load(meta['path'],allow_pickle=False) as data:
        surface=Terrain(data['x_m'],data['y_m'],data['elevation_m'])
        if cfg.get('_fleet_count',1)>1:
            # Partition starts are generated by SurveyEngine from the fitted
            # bounds, independently of the single-aircraft draft coordinates.
            span_x,span_y=np.ptp(surface.x),np.ptp(surface.y)
            def margin(span):return min(max(.025*span,1.),.2*span)
            if radius>min(margin(span_x),margin(span_y)):
                raise ValueError('分区起点离边界过近，无法容纳机体与探杆，请扩大测区')
            spacing=(span_y-2*margin(span_y))/(cfg['_web_survey_lines']-1)
            if spacing<=2*radius:
                raise ValueError(f'多机测线间距需大于两机包围半径之和 {2*radius:.2f} 米，请减少测线')
            if cfg['drone']['terrain_tracking_clearance_m']<=radius:
                raise ValueError('多机测线净空无法容纳机体与探杆，请提高目标净空')
            return
        box=(x-radius,x+radius,y-radius,y+radius)
        highest=surface.max_box(*box)
        if highest is not None:
            contact=Terrain(surface.x,surface.y,data['contact'])
            highest=max(highest,contact.contact_max_box(*box))
    if highest is None:raise ValueError('机体或探杆超出测区，请将起点移离边界')
    if z<=highest+radius:
        raise ValueError(f'起点附近机体或探杆净空不足，起点高程需大于 {highest+radius:.2f} 米，请移至开阔区域或抬高起点')


class Terrain:
    """Separate the planner's bilinear raster from the triangulated collider."""
    def __init__(self,x,y,h):
        self.x,self.y,self.h=x,y,h
        self.sx=(len(x)-1)/float(x[-1]-x[0])
        self.sy=(len(y)-1)/float(y[-1]-y[0])

    def max_box(self,x0,x1,y0,y1):
        if x0<self.x[0] or x1>self.x[-1] or y0<self.y[0] or y1>self.y[-1]:return None
        def knots(a,b,n):
            return [(min(n-2,int(k)),k-min(n-2,int(k))) for k in (a,*range(math.floor(a)+1,math.ceil(b)),b)]
        xx=knots((x0-self.x[0])*self.sx,(x1-self.x[0])*self.sx,len(self.x))
        yy=knots((y0-self.y[0])*self.sy,(y1-self.y[0])*self.sy,len(self.y))
        z=self.h
        return float(max((1-v)*((1-u)*z[j,i]+u*z[j,i+1])+v*((1-u)*z[j+1,i]+u*z[j+1,i+1]) for j,v in yy for i,u in xx))

    def contact_max_box(self,x0,x1,y0,y1):
        """Upper envelope of both possible triangulations of each visited cell.

        Inside a clipped rectangle, a triangle's highest point is a corner or
        an endpoint of the clipped diagonal. The higher of the two diagonals
        also bounds the bilinear surface. Expand the horizontal footprint by
        at most half a unit of writer precision per grid interval plus origin.
        """
        def intervals(a,b,axis,scale):
            pad=len(axis)*ROUNDING_M
            lo=max(0.,(a-pad-axis[0])*scale)
            hi=min(len(axis)-1.,(b+pad-axis[0])*scale)
            return [(i,max(0.,lo-i),min(1.,hi-i))
                    for i in range(min(int(lo),len(axis)-2),min(int(hi)+1,len(axis)-1))]
        xx=intervals(x0,x1,self.x,self.sx)
        yy=intervals(y0,y1,self.y,self.sy)
        z=self.h
        high=-math.inf
        for j,v0,v1 in yy:
            for i,u0,u1 in xx:
                a,b,c,d=z[j,i],z[j,i+1],z[j+1,i],z[j+1,i+1]
                # Reflect a cell whose higher diagonal joins (1,0) to (0,1).
                # Both cases then use the diagonal u=v and the same two planes.
                if b+c>a+d:
                    a,b,c,d=b,a,d,c
                    u0,u1=1-u1,1-u0
                cross=a+d-b-c
                for v in (v0,v1):
                    for u in (u0,u1):
                        high=max(high,a+(b-a)*u+(c-a)*v+cross*min(u,v))
                lo,hi=max(u0,v0),min(u1,v1)
                if lo<=hi:
                    high=max(high,a+(d-a)*(hi if d>=a else lo))
        return float(high+NATIVE_OFFSET_M+ROUNDING_M)


def _distance2(a,b,p):
    vx,vy=b[0]-a[0],b[1]-a[1]
    dx,dy=p[0]-a[0],p[1]-a[1]
    t=min(1,max(0,(dx*vx+dy*vy)/max(1.e-20,vx*vx+vy*vy)))
    return (dx-vx*t)**2+(dy-vy*t)**2


def _inside(a,ring):
    x,y=a[:2]
    found=False
    i,j=ring[-1]
    for k,l in ring:
        if (j>y)!=(l>y) and x<i+(k-i)*(y-j)/(l-j):found=not found
        i,j=k,l
    return found


def _side(a,b,p):
    return (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0])


def _polygon_intersects(a,b,ring,r):
    if _inside(a,ring) or _inside(b,ring):return True
    p=ring[-1]
    for q in ring:
        if _side(a,b,p)*_side(a,b,q)<0 and _side(p,q,a)*_side(p,q,b)<0:return True
        if min(_distance2(p,q,a),_distance2(p,q,b),_distance2(a,b,p))<=r*r:return True
        p=q
    return False


def _clip_height(a,b,lo,hi):
    if min(a[2],b[2])>hi or max(a[2],b[2])<lo:return None
    if abs(b[2]-a[2])<1.e-12:return a,b
    low,high=sorted(((lo-a[2])/(b[2]-a[2]),(hi-a[2])/(b[2]-a[2])))
    return tuple(tuple(x+t*(y-x) for x,y in zip(a,b)) for t in (max(low,0),min(high,1)))


class Guard:
    def __init__(self,cfg):
        meta=cfg['_collision']
        self.radius=meta.get('body_radius_m',body_radius(cfg))
        self.report=dict(revision=meta['revision'],counts=meta['counts'],body_radius_m=self.radius,
                         minimum_clearance_m=None,segments=0,event=None)
        self.buckets={}
        with np.load(meta['path'],allow_pickle=False) as data:
            self.terrain=Terrain(data['x_m'],data['y_m'],data['contact'])
            self.ceiling=Terrain(data['x_m'],data['y_m'],data['elevation_m'])
            self.objects=json.loads(data['solids'].item())
        for key in ('buildings','bridgeDecks','trees'):
            for idx,feature in enumerate(self.objects[key]):
                if key=='trees':
                    x,y,z,h,r=feature
                    R=tree_radius(r)
                    box=(x-R,x+R,y-R,y+R)
                else:
                    x,y=zip(*feature[0])
                    box=(min(x),max(x),min(y),max(y))
                for cell in self.cells(*box):self.buckets.setdefault(cell,[]).append((key,idx))
        self.last=None

    @staticmethod
    def cells(x0,x1,y0,y1):
        for y in range(math.floor(y0/16),math.floor(y1/16)+1):
            for x in range(math.floor(x0/16),math.floor(x1/16)+1):yield x,y

    def segment(self,a,b):
        r=self.radius
        box=(min(a[0],b[0])-r,max(a[0],b[0])+r,min(a[1],b[1])-r,max(a[1],b[1])+r)
        height=self.ceiling.max_box(*box)
        if height is None:return 'boundary',None,'机体或探杆越出测区'
        terrain=self.terrain.contact_max_box(*box)
        gap=min(a[2],b[2])-r-max(height,terrain)
        m=self.report['minimum_clearance_m']
        self.report['minimum_clearance_m']=min(gap,m) if m is not None else gap
        if gap>0:return None
        seen=set()
        for cell in self.cells(*box):
            for key,idx in self.buckets.get(cell,()):
                if (key,idx) in seen:continue
                seen.add((key,idx))
                feature=self.objects[key][idx]
                if key=='trees':
                    x,y,z,h,rad=feature
                    for kind,lo,hi,R in [('树冠',z+h*.14,z+h,tree_radius(rad)),('树干',z,z+h,max(.08,.05*rad))]:
                        line=_clip_height(a,b,lo-r,hi+r)
                        if line and _distance2(*line,(x,y))<=(R+r)**2:return 'tree',idx+1,'机体或探杆进入'+kind+'安全包络'
                else:
                    poly,lo,hi,_=feature
                    line=_clip_height(a,b,lo-r,hi+r)
                    if line and _polygon_intersects(*line,poly,r):
                        if key=='bridgeDecks':return 'bridge',idx+1,'机体或探杆进入桥面安全包络'
                        return 'building',idx+1,'机体或探杆进入建筑安全包络'
        if min(a[2],b[2])-r<=terrain:return 'terrain',None,'机体或探杆进入地形或实测障碍面的安全包络'
        return None

    def test(self,state,drone):
        self.report['segments']+=int(self.last is not None)
        p=state.position_world_m.tolist()
        if not all(math.isfinite(v) for v in p):return 'invalid',None,'飞行状态出现非有限位置'
        event=self.segment(self.last or p,p)
        self.last=p
        if event:return event
        if hasattr(drone,'self_node') and drone.self_node.getContactPoints(True):
            return 'contact',None,'Webots 检测到真实刚体接触'
        return None


def install(engine):
    """Observe the state before the engine commits each magnetic observation."""
    if not engine.config.get('_collision'):return
    guard=Guard(engine.config)
    sample=engine._sample_if_due
    engine.collision=guard.report
    def guarded():
        state=engine.drone_state
        event=guard.test(state,engine.drone)
        if not event:return sample()
        kind,index,reason=event
        msg=reason+(' #'+str(index) if index else '')+f'，仿真 {state.timestamp_s:.3f} 秒，已终止'
        guard.report['event']=dict(kind=kind,object_id=index,time_s=float(state.timestamp_s),message=msg,
                                   position=guard.last)
        engine.drone.flight_failed=True
        engine.drone.failure_reason=msg
        if engine.step_count==0:raise ValueError('起飞位置无效，'+msg)
        return ()
    engine._sample_if_due=guarded


def check_initial_fleet(planes):
    """Validate actual post-planner starts before the first synchronized tick."""
    if not planes or not hasattr(planes[0],'collision'):return
    for i,plane in enumerate(planes):
        for j,other in enumerate(planes[:i]):
            distance=math.dist(plane.drone_state.position_world_m,other.drone_state.position_world_m)
            reach=plane.collision['body_radius_m']+other.collision['body_radius_m']
            if distance<=reach:
                raise ValueError(f'无人机 {j+1} 与 {i+1} 分区起点重叠，中心距需大于 {reach:.2f} 米')


def check_fleet(planes,previous):
    """Closest approach of two synchronously swept airframe spheres."""
    if not planes or not hasattr(planes[0],'collision'):return
    now=max(e.simulation_time_s for e in planes)
    step=getattr(planes[0].drone,'control_timestep_s',0.)
    for i,first in enumerate(planes):
        for j in range(i):
            second=planes[j]
            delta=previous[i][0]-previous[j][0]
            velocity=first.drone_state.position_world_m-second.drone_state.position_world_m-delta
            t=min(1,max(0,-float(delta@velocity)/max(float(velocity@velocity),1e-20)))
            closest=delta+t*velocity
            reach=first.collision['body_radius_m']+second.collision['body_radius_m']
            distance=math.sqrt(float(closest@closest))
            gap=distance-reach
            for e,other in ((first,j),(second,i)):
                last=e.collision.get('nearest_aircraft')
                if not last or gap<last['clearance_m']:
                    e.collision['nearest_aircraft']=dict(id=other+1,time_s=max(0.,now-(1-t)*step),
                        center_distance_m=distance,clearance_m=gap)
            if gap>0:continue
            for k,other in ((i,j),(j,i)):
                e=planes[k]
                msg=f'与无人机 {other+1} 的机体包围体相交，已停止编队'
                if not e.collision['event']:
                    e.collision['event']=dict(kind='aircraft',object_id=other+1,message=msg,
                        position=e.drone_state.position_world_m.tolist(),time_s=e.simulation_time_s)
                    e.drone.failure_reason=msg
                e.state='FAILED'
                del e.samples[previous[k][1]:]
            return

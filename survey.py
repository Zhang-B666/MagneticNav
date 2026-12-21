"""Local survey assets, terrain sampling and reproducible team experiments."""
import base64, hashlib, io, json, math, re, subprocess, sys, uuid
from pathlib import Path
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from PIL import Image

def digest(b):
    return hashlib.sha256(b).hexdigest()

def encode_pic(im):
    im.thumbnail((3072,3072))
    buf=io.BytesIO()
    im.save(buf,format="JPEG",quality=94)
    return "data:image/jpeg;base64,"+base64.b64encode(buf.getvalue()).decode()

def _residual_guard(x,y,z,surface,xx,yy,ground):
    """Bound source *samples* for both terrain triangulation diagonals.

    A bilinear estimate can sit above either triangle. Assign each positive
    residual against the lower of the two to all four surrounding corners.
    A node already represented on the coarse grid needs no added ground lift.
    """
    guard=np.zeros_like(ground)
    err=0.
    def cells(axis,source):
        i=np.clip(np.searchsorted(axis,source,side='right')-1,0,len(axis)-2)
        return i,(source-axis[i])/(axis[i+1]-axis[i])
    col,u=cells(xx,x)
    lines=max(1,min(64,262144//len(x)))
    for j in range(0,len(y),lines):
        block=z[j:j+lines]
        row,v=cells(yy,y[j:j+lines,None])
        sw,se=ground[row,col],ground[row,col+1]
        nw,ne=ground[row+1,col],ground[row+1,col+1]
        # Both triangular surfaces differ from bilinear only by their xy term.
        plane=sw+(se-sw)*u+(nw-sw)*v
        twist=ne-nw-se+sw
        err=max(err,float(np.max(np.abs(plane+twist*(u*v)-block))))
        low=plane+np.minimum(twist*np.minimum(u,v),twist*np.maximum(u+v-1,0))
        high=block if surface is None else np.maximum(block,surface[j:j+lines])
        residual=np.maximum(high-low,0)
        for a,b in ((0,0),(1,0),(0,1),(1,1)):
            np.maximum.at(guard,(row+a,col+b),residual)
    return guard,err

def compatible_asset(asset):
    """Adapt legacy rectangular surface previews without altering files.

    Older exports stored z on the engine's expanded square grid and surface
    on its original rectangular nodes. Preserve original observations for
    object extraction. Only the planning surface gets the residual bound.
    """
    if asset.get('kind')!='terrain':return asset
    preview=asset.get('preview',{})
    raw=preview.get('surface')
    if raw is None:return asset
    x,y=preview['x'],preview['y']
    if len(raw)==len(y) and len(raw[0])==len(x):return asset
    values=np.asarray(raw,float)
    if values.ndim!=2 or min(values.shape)<2 or not np.isfinite(values).all():
        raise ValueError('历史测区表面数据不完整，请重新导入')
    sx,sy=np.linspace(x[0],x[-1],values.shape[1]),np.linspace(y[0],y[-1],values.shape[0])
    grid=np.stack(np.meshgrid(y,x,indexing='ij'),axis=-1)
    top=RegularGridInterpolator((sy,sx),values)(grid)
    guard,_=_residual_guard(sx,sy,values,None,np.asarray(x),np.asarray(y),top)
    fixed=dict(preview,surface=np.maximum(preview['z'],top+guard).tolist())
    meta=asset.get('manifest',{})
    if meta.get('surface_stored') and not any(meta.get(k) for k in ('surface_method','local_cloud','relief','top_key')):
        fixed['_native_surface']=raw
    return dict(asset,preview=fixed)

def ingest(s,body,provenance=None):
    """Use projected pixel centres as the local frame. Never silently fill missing terrain."""
    sources={}
    def read(key):
        item=body[key]
        b=base64.b64decode(item["data"],validate=True)
        sources[key]=dict(name=Path(item["name"]).name,sha256=digest(b))
        return b
    raw=read("ground")
    ext=Path(sources["ground"]["name"]).suffix.lower()
    crop=[s.finite(v,'裁剪比例',0,100)/100 for v in body.get('crop',[0,0,100,100])]
    left,top,right,bottom=crop
    if right-left<.02 or bottom-top<.02:raise ValueError('范围过小或边界反向')
    frame=dict(crs="LOCAL_ENU",origin=[0,0,0],units="m",crop=crop)
    surface=texture=None
    if ext in ('.tif','.tiff'):
        import rasterio as rio
        from rasterio.windows import Window
        with rio.MemoryFile(raw) as mem, mem.open() as d:
            if not d.crs or not d.crs.is_projected or d.crs.linear_units!='metre':raise ValueError("需要米制投影坐标的 GeoTIFF")
            tr=d.transform
            if d.scales[0]!=1 or d.offsets[0]!=0:raise ValueError("请先将栅格缩放系数和偏移量换算为米制高程")
            if tr.a<=0 or tr.e>=0 or tr.b or tr.d or d.count!=1:raise ValueError("请提供北向上的单波段地面高程")
            start,end=int(left*d.width),int(right*d.width)
            north,south=int(top*d.height),int(bottom*d.height)
            w,h=end-start,south-north
            if min(w,h)<3 or w*h>12_000_000:raise ValueError("请将选区控制在 3 × 3 至 1200 万像元以内")
            win=Window(start,north,w,h)
            z=d.read(1,window=win,masked=True).astype(float).filled(np.nan)[::-1]
            x=(np.arange(w)-(w-1)/2)*tr.a
            y=(np.arange(h)-(h-1)/2)*(-tr.e)
            frame.update(crs=d.crs.to_string(),origin=[*(tr*((start+end)/2,(north+south)/2)),float(np.median(z))])
            for key in ('surface','ortho'):
                if not body.get(key):continue
                with rio.MemoryFile(read(key)) as f, f.open() as a:
                    if a.crs!=d.crs or a.transform.b or a.transform.d or a.transform.a<=0 or a.transform.e>=0:
                        raise ValueError("附加图层的坐标系与方向须与地面一致")
                    if key=='surface':
                        if a.scales[0]!=1 or a.offsets[0]!=0:raise ValueError("表面高程需要米制实值")
                        if (a.width,a.height)!=(d.width,d.height) or not a.transform.almost_equals(tr) or a.count!=1:
                            raise ValueError("表面与地面栅格的像元必须逐一配准")
                        surface=a.read(1,window=win,masked=True).astype(float).filled(np.nan)[::-1]
                    else:
                        if a.count<3 or a.dtypes[0]!='uint8':raise ValueError("影像需为 8 位 RGB GeoTIFF")
                        bounds=rio.windows.bounds(Window(start+.5,north+.5,w-1,h-1),tr)
                        q=a.window(*bounds)
                        if q.col_off<0 or q.row_off<0 or q.col_off+q.width>a.width+.001 or q.row_off+q.height>a.height+.001:
                            raise ValueError("影像没有完整覆盖测区")
                        rgb=a.read([1,2,3],window=q,out_shape=(3,min(3072,max(2,round(q.height))),min(3072,max(2,round(q.width)))))
                        texture=encode_pic(Image.fromarray(rgb.transpose(1,2,0)))
            z-=frame["origin"][2]
            if surface is not None:surface-=frame["origin"][2]
    elif ext in ('.las','.laz'):
        sys.path.insert(0,str(s.ROOT/'geo_vendor'))
        import laspy
        with laspy.open(io.BytesIO(raw)) as src:
            if src.header.point_count>4_000_000:raise ValueError("点云超过 400 万点，请裁剪")
            cloud=src.read()
        crs=cloud.header.parse_crs()
        if crs and (not crs.is_projected or crs.axis_info[0].unit_conversion_factor!=1):raise ValueError("点云须使用米制投影")
        X,Y,Z=map(np.asarray,(cloud.x,cloud.y,cloud.z))
        accepted=(np.asarray(cloud.withheld)==0)&~np.isin(np.asarray(cloud.classification),[7,18])
        ground=(np.asarray(cloud.classification)==2)&accepted
        if ground.sum()<20:raise ValueError("需要已分类的 LAS 地面点（类别 2）")
        from scipy.spatial import cKDTree
        ox,oy,oz=(float(np.median(t)) for t in (X[accepted],Y[accepted],Z[ground]))
        X,Y,Z=X-ox,Y-oy,Z-oz
        frame.update(origin=[ox,oy,oz],crs=crs.to_string() if crs else "LOCAL_ENU")
        # Crop by physical size. A percentile crop moves with return density.
        def bounds(axis,lo,hi):
            lo0,hi0=np.min(axis[accepted]),np.max(axis[accepted])
            return np.linspace(lo0+lo*(hi0-lo0),lo0+hi*(hi0-lo0),257)
        x=bounds(X,left,right)
        y=bounds(Y,1-bottom,1-top)
        if min(np.ptp(x),np.ptp(y))<1 or max(np.ptp(x),np.ptp(y))>5000:
            raise ValueError('导入边长需在 1 米至 5 千米之间，请调整裁剪范围')
        xy=np.stack(np.meshgrid(x,y),axis=-1)
        dist,ix=cKDTree(np.c_[X[ground],Y[ground]]).query(xy)
        if dist.max()>max(np.ptp(x),np.ptp(y))*.035:raise ValueError("地面点覆盖不足，请裁剪至连续覆盖区")
        z=Z[ground][ix]
        import cloud_scene
        surface=cloud_scene.local(s,cloud,X,Y,Z,z,x,y,frame)
        frame.update(max_ground_distance_m=float(dist.max()),ground_method='nearest',surface_method='four corner conservative envelope',
                     accepted_ground_points=int(ground.sum()),crop_method='projected extent')
    elif ext=='.npz':
        import zipfile
        with zipfile.ZipFile(io.BytesIO(raw)) as arc:
            if sum(i.file_size for i in arc.infolist())>160_000_000:raise ValueError("解压后地形过大")
        with np.load(io.BytesIO(raw),allow_pickle=False) as data:
            x,y,z=[np.asarray(data[k],float) for k in ('x_m','y_m','elevation_m')]
            if z.shape!=(len(y),len(x)):raise ValueError("高程行列与坐标不匹配")
            if 'surface_m' in data:surface=np.asarray(data['surface_m'],float)
            if 'texture_rgb' in data:
                if crop!=[0,0,1,1]:raise ValueError("内嵌影像的 NPZ 需使用完整范围")
                texture=encode_pic(Image.fromarray(data['texture_rgb'].astype('uint8')))
            sl=slice(int((1-bottom)*len(y)),int((1-top)*len(y)))
            sx=slice(int(left*len(x)),int(right*len(x)))
            z,x,y=z[sl,sx],x[sx],y[sl]
            if surface is not None:surface=surface[sl,sx]
    else:raise ValueError("支持 NPZ、GeoTIFF 或分类点云")
    if ext not in ('.tif','.tiff') and (body.get('surface') or body.get('ortho')):raise ValueError("附加栅格仅用于 GeoTIFF 地形")
    if any(a.ndim!=1 or len(a)<3 or np.diff(a).min()<=0 or not np.allclose(np.diff(a),np.diff(a)[0],rtol=1e-5) for a in (x,y)):
        raise ValueError("需要递增等距的米制轴")
    if not all(np.isfinite(a).all() for a in (x,y,z)):raise ValueError("测区有空洞，请缩小选区")
    if surface is not None and (surface.shape!=z.shape or not np.isfinite(surface).all() or (z-surface).max()>.5):
        raise ValueError("表面高程缺失或低于裸地，请检查垂直基准")
    frame.update(vertical=str(body.get("vertical","本地相对高程"))[:64],source_shape=list(z.shape),sources=sources)
    if provenance:frame.update(provenance)
    if min(np.ptp(x),np.ptp(y))<1 or max(np.ptp(x),np.ptp(y))>5000:
        raise ValueError("导入边长需在 1 米至 5 千米之间，请调整裁剪范围")
    n=min(max(z.shape),257)
    # The engine expands the shorter axis to n samples. Use that shape up
    # front so preview.z, surface_m, the solver and the guard never disagree.
    # The physical x/y extents are unchanged, and the source shape is retained.
    xx,yy=[np.linspace(a[0],a[-1],n) for a in (x,y)]
    grid=np.stack(np.meshgrid(yy,xx,indexing="ij"),axis=-1)
    ground=RegularGridInterpolator((y,x),z)(grid)
    # Apply the same decimation contract to remote and local terrain.
    if z.shape!=ground.shape:
        guard,err=_residual_guard(x,y,z,surface,xx,yy,ground)
        frame['bed_error_m']=err
        if np.max(guard)>1e-6:
            frame['flight_guard_m']=float(guard.max())
            frame['surface_method']='four corner bound on source residuals'
        offset=guard
    elif surface is not None:
        offset=np.maximum(0,surface-ground)
    if not provenance:
        from cloud_scene import store_block
        frame['original_key']=store_block(s,raw)
        if z.shape!=ground.shape:
            frame['bed_key']=store_block(s,np.asarray(z,dtype='<f4').tobytes())
            if surface is not None:
                frame['top_key']=store_block(s,np.asarray(surface,dtype='<f4').tobytes())
        for name in ('surface','ortho'):
            if name in sources:
                frame[name+'_original_key']=store_block(s,read(name))
    if surface is None and frame.get('flight_guard_m'):surface=z
    frame.update(grid=n,surface_sha256=digest(offset.tobytes()) if surface is not None else None)
    if surface is not None:frame['surface_stored']=True
    for prev in (s.DATA/'assets').glob("asset_*.json"):
        existing=json.loads(prev.read_bytes())
        prior=existing.get('manifest',{})
        if {key:value for key,value in prior.items() if key!='sha256'}==frame and Path(existing['path']).is_file():
            if digest(Path(existing['path']).read_bytes())==existing.get('sha256'):return compatible_asset(existing)
    token=uuid.uuid4().hex[:12]
    directory=s.DATA/'assets'
    path=directory/(token+'.npz')
    name=sources["ground"]["name"]
    arrays=dict(x_m=xx,y_m=yy,elevation_m=ground,source_name="Survey "+token)
    if surface is not None:
        arrays['surface_m']=ground+offset
    if texture:arrays['texture_jpg']=np.frombuffer(base64.b64decode(texture.split(',')[1]),dtype=np.uint8)
    np.savez_compressed(path,**arrays)
    cfg={'terrain':dict(provider='npz',path=str(path),max_points_per_axis=n,collision_points_per_axis=n)}
    v=s.terrain_view(s.load_terrain(cfg),n)
    if surface is not None:v['surface']=(ground+offset).tolist()
    if texture:v['ortho']=texture
    frame.update(sha256=digest(path.read_bytes()))
    item=dict(id="asset_"+token,name=name,kind="terrain",provider="npz",grid_limit=n,path=str(path),
              url='/uploads/'+path.name,bytes=path.stat().st_size,preview=v,manifest=frame,sha256=frame['sha256'])
    s.write_json(directory/(item['id']+'.json'),item)
    return item

def scene(s,draft):
    ident=draft.get("terrain_asset")
    meta=s.asset(ident) if ident else {}
    if meta and meta.get('kind')!='terrain':raise ValueError("请选择地形")
    if meta:
        meta=compatible_asset(meta)
    return meta.get('preview') or s.terrain_view(s.load_terrain(s.BASE)),meta

def routes(s,request):
    v,meta=scene(s,request['draft'])
    x,y=np.array(v['x']),np.array(v['y'])
    xx,yy=np.ptp(x),np.ptp(y)
    if min(xx,yy)<16 or max(xx,yy)>5000:raise ValueError("航测选区边长需在 16 至 5000 米之间")
    a=request["options"]
    if a.get('valley'):
        if request['draft'].get('terrain_asset'):raise ValueError('山谷物体仅适配内置 Wasatch 坐标')
        import valley
        v=valley.envelope(v)
    count=int(s.finite(a["count"],"机数",1,2))
    n=int(s.finite(a["lines"],"航线数",2,12))
    speed=s.finite(a["speed"],"速度",.5,8)
    agl=s.finite(a["height"],"离地高度",3,80)
    z=np.asarray(v['z'])
    top=np.asarray(v.get('surface',v['z']))
    offset=v['collision_offset']
    # Bound the terrain on each cell by the highest of the four corners.
    from scipy.ndimage import maximum_filter,maximum_filter1d
    roof=maximum_filter(top,size=3)+offset
    def height(a):return RegularGridInterpolator((y,x),a,bounds_error=True)
    floor,obstacles,guard=map(height,[z,top,roof])
    paths=[]
    for who in range(count):
        u=np.linspace(.09,.91,n)
        if count==2:u=.47*u+.53*who
        ends=[]
        for i,f in enumerate(u):
            pair=[.09,.91] if (i+who)%2==0 else [.91,.09]
            ends.extend([[x[0]+xx*b,y[0]+yy*f] for b in pair])
        pts=np.vstack([np.linspace(p,q,max(2,math.ceil(math.dist(p,q)/min(2,xx/100,yy/100))),endpoint=False) for p,q in zip(ends,ends[1:])]+[[ends[-1]]])
        g=floor(pts[:,::-1]);obj=obstacles(pts[:,::-1]);safe=guard(pts[:,::-1])
        d=np.r_[0,np.linalg.norm(np.diff(pts,axis=0),axis=1).cumsum()]
        target=g+agl if a.get('policy')=='bare' else maximum_filter1d(safe,5)+agl
        if a.get('policy')!='bare':
            for seq in (range(1,len(d)),range(len(d)-2,-1,-1)):
                for i in seq:
                    j=i-seq.step
                    target[i]=max(target[i],target[j]-.32*abs(d[j]-d[i]))
        p=np.c_[pts,target,g,obj+offset,d]
        d=np.r_[0,np.linalg.norm(np.diff(p[:,:3],axis=0),axis=1).cumsum()]
        p[:,5]=d
        paths.append(p)
    return paths,v,meta

def preview(s,b):
    paths,v,meta=routes(s,b)
    return dict(paths=[p.round(5).tolist() for p in paths],
        min_clearance=min(float((p[:,2]-p[:,4]).min()) for p in paths))

def flight(s,folder,req):
    import yaml
    from guide_map.magnetics import build_field_volume
    paths,v,meta=routes(s,req)
    a=req["options"]
    cfg,geo,t=s.validate(req["draft"])
    xx,yy=t.x_m,t.y_m
    if max(np.ptp(xx),np.ptp(yy))>650:raise ValueError("请裁剪为边长不超过 650 米的磁测区域")
    speed=s.finite(a['speed'],'速度',.5,8)
    seed=int(s.finite(a['seed'],'种子',1,2147483646))
    latency=s.finite(a['delay'],'延迟',0,10000)/1000
    loss=s.finite(a['loss'],'丢包率',0,100)/100
    bandwidth=s.finite(a.get('bandwidth',64),'带宽',1,10000)
    mode=a["radio"]
    if mode not in ('ideal','limited','ns3','off'):raise ValueError("不支持的链路")
    if min((p[:,2]-p[:,4]).min() for p in paths)<2:raise ValueError("航线净空不足 2 米，请启用避障或提高高度")
    def update(label):
        s.write_json(folder/'status.json',dict(state='running',label=label))
    source=folder/'geology.yaml'
    source.write_text(yaml.safe_dump(geo,allow_unicode=True),encoding="utf-8")
    cfg['geology']['source']=str(source)
    cfg['drone'].update(tracking_speed_mps=speed,initial_position_enu_m=paths[0][0,:3].tolist(),
        initial_altitude_mode='absolute',terrain_tracking_clearance_m=a['height'])
    cfg['planner'].update(provider='partition_survey',speed_mps=speed)
    cfg['mapping']['provider']='station_idw'
    cfg['scenario']['id']=folder.name
    cfg["drone"]["backend"]=a["backend"]
    for k in ('_web_sampling','_web_flight_profile','magnetometer','magnetometers'):
        cfg.pop(k,None)
    from scipy.spatial.transform import Rotation
    array=bool(a.get('array',False))
    levers=np.array([q['lever_arm_body_m'] for q in s.BASE['magnetometers']] if array else [[0.,0.,0.]])
    payload=320 if array else 192
    cfg["survey_observation"]=dict(sensor="array" if array else "center",lever_arms_m=levers.tolist(),
        attitude_source='webots_xyzw' if a['backend']=='webots' else 'track_yaw',noise_std_nt=.1,nominal_period_s=.5,
        seed_by_aircraft=[seed+i+1 for i in range(len(paths))],payload_bytes=payload)
    cfg["survey_geometry"]=dict(ground=meta.get('manifest'),obstacle='surface' in v,
        collision_offset_m=v['collision_offset'],height_sampling='bilinear')
    cfg["survey_geometry"]["ground_hash"]=digest(np.asarray(v["z"],dtype='<f8').tobytes())
    cfg["survey_code"]={name:digest((s.ROOT/name).read_bytes()) for name in
        ('survey.py','server.py','team_world.py','radio.cc','dist/atlas.js','valley.py','dist/valley.json')}
    cfg['survey']=a
    cfg.pop('_web_external_planner',None)
    low=float(t.elevation_m.min())
    high=max(float(p[:,2].max()) for p in paths)
    for k,lo,hi in [('x',xx[0],xx[-1]),('y',yy[0],yy[-1]),('z',low-2,high+15)]:
        cfg['field_volume'][k+'_range_m']=[float(lo),float(hi),max(2.,float(hi-lo)/26)]
    (folder/'scenario.yaml').write_text(yaml.safe_dump(cfg,allow_unicode=True),encoding="utf-8")
    duration=math.ceil(max(p[-1,5] for p in paths)/speed)
    if duration>1600:raise ValueError("时长超过 1600 秒，请缩小测区或减少测线")
    if a["backend"]=="webots":
        update("Webots · 同场飞行")
        from team_world import execute
        tracks=execute(s,folder,paths,v,speed,duration)
    elif a["backend"]=="kinematic":
        times=np.arange(duration*2+1)/2
        tracks=[np.c_[times,*[np.interp(times*speed,p[:,5],p[:,j]) for j in range(3)]] for p in paths]
    else:raise ValueError("请选择飞行后端")
    update("SimPEG · 计算磁异常")
    field=build_field_volume(cfg,t,backend_override="simpeg",force_rebuild=True)
    surface=np.array(v.get('surface',v['z']))+v['collision_offset']
    roof=RegularGridInterpolator((yy,xx),surface,bounds_error=True)
    station=np.array([np.mean(xx),np.mean(yy),surface.max()+4])
    radio_rng=np.random.default_rng(seed)
    attitudes=[]
    for i,q in enumerate(tracks):
        if q.shape[1]==8:
            attitudes.append(q[:,4:].copy())
            tracks[i]=q[:,:4]
        else:
            yaw=np.arctan2(np.gradient(q[:,2]),np.gradient(q[:,1]))
            attitudes.append(Rotation.from_euler("z",yaw[:,None]).as_quat())
    packets=[]; lines=[f"{seed} {payload}"]
    clearance=[]; sep=[]
    for who,track in enumerate(tracks):
        rng=np.random.default_rng(seed+who+1)
        clearance.extend(track[:,3]-roof(track[:,[2,1]]))
        prev=0
        rotations=Rotation.from_quat(attitudes[who]).as_matrix()
        for seq,(now,e,n,h) in enumerate(track):
            pos=np.array([e,n,h])
            ray=np.linspace(pos,station,50)
            blocked=bool(np.any(ray[:,2]<roof(ray[:,[1,0]])))
            if not np.isfinite(pos).all():raise ValueError('飞行记录中存在无效位置')
            observed=[]
            for sensor,q in enumerate(pos+levers@rotations[seq].T):
                sample=field.sample_world(q)
                if not sample.valid:raise ValueError("探头超出正演体积，请扩大测区")
                observed.append(dict(sensor=sensor,pos=q.tolist(),nt=float(sample.tmi_anomaly_nt+rng.normal(0,.1))))
            value=observed[0]['nt']
            packet=dict(id=len(packets),uav=who,seq=seq,t=float(now),pos=pos.tolist(),nt=value,blocked=blocked,arrival=None)
            if array:packet.update(probes=observed,quat=attitudes[who][seq].tolist())
            if mode=='ideal':packet['arrival']=float(now)
            if mode=='limited':
                start=max(float(now),prev)
                if a.get("retry") and a.get("outage") and (10<=now<25 or 10<=start<25):
                    start=max(25.,start)
                    packet["buffered"]=True
                prev=start+payload*8/(bandwidth*1000)
                if not (blocked or radio_rng.random()<loss or (a.get("outage") and 10<=start<25)):
                    packet['arrival']=prev+latency
                packet['send']=start
            if mode=='ns3' and not blocked:
                lines.append((now,' '.join(str(c) for c in [now,who,2,packet['id'],*pos,*station])))
            packets.append(packet)
    if mode=='ns3' and len(lines)>1:
        update("ns-3 · Wi-Fi 轨迹重放")
        inp=lines[0]+'\n'+'\n'.join(row[1] for row in sorted(lines[1:]))+'\n'
        (folder/'wifi.txt').write_text(inp)
        result=subprocess.run(['wsl.exe','-d','Ubuntu','--exec','bash','-c','exec ~/aeromag-ns3/radio'],input=inp.encode(),capture_output=True,timeout=150)
        if result.returncode:raise ValueError("ns-3 执行失败，请在 Ubuntu 编译 radio.cc")
        for row in result.stdout.decode().splitlines():
            k,us=map(int,row.split())
            packets[k]['arrival']=max(packets[k]['t'],us/1e6)
    for p in packets:
        p.setdefault("send",p["t"])
        if p["arrival"] is not None:
            p["used"]=math.ceil(p["arrival"]*2-1e-7)/2
    if len(tracks)>1:
        sep=np.linalg.norm(tracks[0][:,1:]-tracks[1][:,1:],axis=1)
    received=sorted((p for p in packets if p.get('used') is not None),key=lambda p:p['used'])
    with (folder/'events.jsonl').open('w',encoding='utf-8') as out:
        for p in sorted(packets,key=lambda p:p['t']):out.write(json.dumps(p)+'\n')
    complete=a["backend"]=="kinematic" or all((folder/f'arrived{i}').exists() for i in range(len(paths)))
    profile=dict(cfg["survey_observation"],code=cfg["survey_code"],geometry=cfg["survey_geometry"],
        radio=mode,backend=a['backend'],station_clock_s=.5)
    result=dict(audit=profile,completed_route=complete,id=folder.name,options=a,paths=[p.round(5).tolist() for p in paths],station=station.tolist(),packets=packets,
        duration=max(max(tr[-1,0] for tr in tracks),received[-1]['used'] if received else 0),
        min_clearance=float(min(clearance)),min_separation=float(min(sep)) if len(sep) else None,
        received=len(received),tracks=[tr.tolist() for tr in tracks],terrain=req["draft"].get("terrain_asset"),
        sha256=digest((folder/'events.jsonl').read_bytes()))
    if array:
        # Keep the causal radio event as the atomic delivery of all four readings.
        result.update(observations=len(packets)*len(levers),received_observations=len(received)*len(levers))
    s.write_json(folder/'result.json',result)
    s.write_json(folder/'status.json',dict(state="complete",label="已完成" if complete else "达到时间上限",received=len(received)))

def run(s,folder,body,release):
    try:flight(s,folder,body)
    except Exception as e:
        import traceback
        (folder/'error.log').write_text(traceback.format_exc(),encoding='utf-8')
        s.write_json(folder/'status.json',dict(state='failed',label=str(e)[:240] if isinstance(e,ValueError) else '计算中断，请检查任务日志'))
    finally:
        release()

def endpoint(s,path,body):
    root=s.DATA/'surveys'
    root.mkdir(exist_ok=True)
    if path=='import':return ingest(s,body)
    if path=='plan':return preview(s,body)
    if path=='execute':
        import threading
        release=s.SLOTS.acquire('webots')
        try:
            folder=root/('exp_'+uuid.uuid4().hex[:12]);folder.mkdir()
            s.write_json(folder/'request.json',body)
            s.write_json(folder/'status.json',dict(state='running',label='准备测区'))
            threading.Thread(target=run,args=(s,folder,body,release),daemon=True).start()
        except Exception:
            release()
            raise
        return dict(id=folder.name)
    if path=='list':
        return [dict(id=p.parent.name,**s.read_status(p.parent)) for p in sorted(root.glob('exp_*/status.json'),key=lambda p:-p.stat().st_mtime)]
    if path=='result' and re.fullmatch('exp_[a-f0-9]{12}',body['id']):
        folder=root/body['id']
        status=s.read_status(folder)
        if status['state']=='complete':
            status.update(result=json.loads((folder/'result.json').read_bytes()),request=json.loads((folder/'request.json').read_bytes()))
        return status
    raise ValueError('无效的测区操作')

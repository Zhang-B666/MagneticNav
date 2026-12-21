export const fleetColors=['#69e6cf','#fdc06e','#7fc9ff','#ff93ae','#acb0ff','#b5e97b','#ff9966','#cd8bff']
export const choices=[['ore','地形磁体导入'],['fleet','无人机导入'],['tune','巡航算法导入']]
export const builtins=[
 ['sgp_aipp','SGP-AIPP','在线规划与建图'],
 ['fc_ipp_concurrent','FC-IPP','并行规划 · Webots'],
 ['fixed_lawnmower','固定割草航线','预设测线基线']
].map(([id,name,detail])=>({id,name,detail,kind:'planner',builtin:true}))
export const piz='asset_fa7000000008',key='aeromag.bench.v10'
export function readBench(){
 try{return JSON.parse(localStorage.getItem(key)||'null')}catch{return null}
}
export const saveBench=b=>localStorage.setItem(key,JSON.stringify(b))
export const countOptions=count=>Array.from({length:8},(_,i)=>'<option value="'+(i+1)+'" '+(count===i+1?'selected':'')+'>'+(i===0?'单机':'多机 · '+(i+1)+' 架')+'</option>').join('')
export const fleetPlanner=a=>a?.id==='fixed_lawnmower'||(a?.protocol==='PythonPlanner/v2'&&!a.grid_adapter&&!Object.hasOwn(a.options||{},'goal_m')&&
 !Object.values(a.arguments||{}).some(field=>['goal_m','goal_x','goal_y'].includes(field)))
export function setCount(b,count,stay=false,assets=[]){
 b.aircraft_count=count
 if(count>1){
  if(!fleetPlanner(resource(assets,b.planner)))b.planner='fixed_lawnmower'
  b.backend='kinematic'
  b.survey_lines=Math.max(b.survey_lines||7,count)
 }
 saveBench(b)
 location.assign(stay?'/?bench=1&panel=task':'/?bench=1')
}
export function newExperiment(dialog,boot,b,quick,leavingRun=null){
 const copyReady=b&&[b.terrain_asset,b.vehicle_asset,b.planner].every(id=>boot.assets.some(a=>a.id===id&&!a.deleted_at))
 const get=id=>document.getElementById(id)
 dialog('新建实验',`<div class="kitFields">
 <label>实验名称<input id="newName" maxlength="70" placeholder="自定义航磁实验"></label>
 <label>无人机数量<select id="newCount">${countOptions(b?.aircraft_count||1)}</select></label>
 <p id="countHint"></p>
 <label>起始配置<select id="newSource">${copyReady?'<option value="copy">沿用当前地形、机型与算法</option>':''}<option value="default">默认测区与机型</option></select></label>
 <p>创建后，点「飞行监测」顶部的机型可更换无人机，在「实验资源」中更换地形和算法。新实验会替换原草稿，已有实验记录保留。</p></div>
 <div class="actions">${quick?'<button id="presetNew">固定测线预设</button>':''}<button id="newBench" class="primary">创建实验</button></div>`)
 const hint=()=>get('countHint').textContent=+get('newCount').value>1?'运动学支持分区 Python 算法，单机专用算法会换成固定测线。两架同型动力机可用固定测线切换到 Webots。':'可自由选用机型和规划器。可在任务设置中切换 Webots 物理飞行。'
 get('newCount').onchange=hint;hint()
 if(quick)get('presetNew').onclick=()=>{get('dialog').close();quick()}
 get('newBench').onclick=()=>{
  const next=get('newSource').value==='copy'?structuredClone(b):fresh(boot)
  delete next.migration
  next.control_version='velocity_v2'
  next.experiment_name=get('newName').value.trim()||'自定义航磁实验'
  if(leavingRun&&localStorage.getItem('aeromag.single.run')===leavingRun)localStorage.removeItem('aeromag.single.run')
  setCount(next,+get('newCount').value,false,boot.assets)
 }
}
export const resource=(a,id)=>a.find(v=>v.id===id)
export async function request(path,body,signal){
 const r=await fetch('/api/'+path,body===undefined?{signal}:{signal,method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
 const data=await r.json()
 if(!r.ok)throw Object.assign(Error((data.error||'连接失败')+(r.status>=500&&data.trace_id?' · 追踪号 '+data.trace_id:'')),{status:r.status})
 return data
}
export async function resources(){
 const boot=await request('bench')
 boot.assets.push(...builtins)
 return boot
}
export function readyLabel(a){
 if(!a)return ''
 const m=a.manifest||{},r=a.ready
 if(a.kind==='terrain'){
  if(m.geometry==='classified')return '分类点云'
  if(m.geometry==='lidar')return '双层高程'
  if(m.doi)return '实景三角网'
  if(m.geometry==='survey_ground')return '实测裸地'
  if(r?.ground==='surface_proxy')return '粗地表'
  return '三维地形'
 }
 if(a.kind==='vehicle'){
  if(a.info?.dynamics)return '独立刚体'
  if(a.info?.assembly)return a.info.assembly.instrument_name||'拼装机型'
  return a.builtin?'内置基准机':'个人配置'
 }
 return a.detail||''
}
export function resourceTitle(a){
 if(!a)return ''
 const m=a.manifest
 if(a.kind==='terrain'&&m?.center&&/^(GLO-\d+|分类点云|三维实景) · /.test(a.name)){
  const [x,y]=m.center
  return readyLabel(a)+' · '+Math.abs(y).toFixed(4)+(y<0?'°S':'°N')+' '+Math.abs(x).toFixed(4)+(x<0?'°W':'°E')
 }
 if(a.kind==='terrain'&&a.builtin&&m?.geometry==='survey_ground')return a.name.split(' ')[0]+' · 山麓住宅区'
 return a.name
}
export function fresh(boot){
 const d=boot.config.drone
 const b={workbench:10,control_version:'velocity_v2',experiment_name:'自定义航磁实验',terrain_asset:piz,vehicle_asset:'asset_000000000002',planner:'fixed_lawnmower',backend:'kinematic',
  drone:{tracking_speed_mps:d.tracking_speed_mps,terrain_tracking_clearance_m:d.terrain_tracking_clearance_m,initial_position_enu_m:[...d.initial_position_enu_m]},
  ore_bodies:structuredClone(boot.config.ore_bodies),earth_field:boot.config.earth_field,geology:boot.geology.layers}
 for(const [key,kind] of [['terrain_asset','terrain'],['vehicle_asset','vehicle']]){
  if(resource(boot.assets,b[key])?.deleted_at){
   const replacement=boot.assets.find(a=>a.kind===kind&&!a.deleted_at)
   if(replacement)applyAsset(b,replacement)
  }
 }
 return b
}
// One prepared scene is shared by the viewer, alignment checks and the flight draft.
export async function prepareScene(site,draft,{archived=false}={}){
 if(!site||site.kind!=='terrain')throw Error('测区资源缺失，请重新载入')
 if(!site.scene){
  const online=!archived&&!!site.manifest?.center&&(site.manifest.data_kind==='DSM'||(site.builtin&&site.manifest.use_landcover===true))
  site.pendingScene??=request('terrain/world',{id:site.id,online,run_id:archived||undefined,include_preview:!site.preview?.z})
  try{
   const model=await site.pendingScene
   if(model.preview){site.preview=model.preview;delete model.preview}
   if(model.ready)site.ready=model.ready
   if(!model.guard?.revision||model.revision&&model.guard.revision!==model.revision)throw Error('显示与碰撞版本不一致')
   if(archived&&draft.world_revision&&draft.world_revision!==model.guard.revision){
    model.mismatch=true
    model.warning='当前地形已更新 · 历史场景缺少快照，当前画面仅供参考'
   }
   site.scene=model
  }finally{delete site.pendingScene}
 }
 if(!archived&&draft.terrain_asset===site.id)draft.world_revision=site.scene.guard.revision
 return site.scene
}
export function sameSurvey(a,b){
 const m=a?.manifest,n=b?.manifest
 if(!m?.crs||m.crs!==n?.crs||m.center?.length!==2||n.center?.length!==2)return false
 return m.center.every((v,i)=>Math.abs(v-n.center[i])<1e-6)&&
  ['x','y'].every(k=>[0,-1].every(i=>Math.abs(a.preview[k].at(i)-b.preview[k].at(i))<.05))
}
export function matchingCloud(site,assets){
 if(site?.manifest?.geometry==='classified')return
 return assets.find(r=>r.kind==='terrain'&&!r.deleted_at&&r.manifest?.geometry==='classified'&&sameSurvey(site,r))
}
export async function loadPreview(a){
 if(!a.preview.z)a.preview=await request('preview/'+a.id)
 return a.preview
}
// Translate relative burial and launch altitude only between matched survey extents.
export function matchHeight(b,previous,next){
 const from=grid(previous),to=grid(next)
 for(const p of [...b.ore_bodies.map(o=>o.center_enu_m),b.drone.initial_position_enu_m]){
  const delta=to.bed(...p)-from.bed(...p)
  if(Number.isFinite(delta))p[2]+=delta
 }
 delete b.ore_asset
}
export function grid(a){
 const {x,y,z}=a.preview
 const surface=a.scene?.guard.surface||a.preview.surface
 const heights=surface?z.map((r,i)=>r.map((v,j)=>Math.max(v,surface[i][j]))):z
 const min=Math.min(...heights.map(r=>Math.min(...r))),max=Math.max(...heights.map(r=>Math.max(...r)))
 const dx=x.at(-1)-x[0],dy=y.at(-1)-y[0]
 const mid=[x[0]+dx/2,y[0]+dy/2,(max+min)/2]
 function sample(e,n,values){
  if(!Number.isFinite(e)||!Number.isFinite(n))return NaN
  const u=(e-x[0])/dx*(x.length-1),v=(n-y[0])/dy*(y.length-1)
  if(u<0||v<0||u>x.length-1||v>y.length-1)return NaN
  const i=Math.min(Math.floor(u),x.length-2),j=Math.min(Math.floor(v),y.length-2)
  const at=r=>values[r][i]*(1-u+i)+values[r][i+1]*(u-i)
  return at(j)*(1-v+j)+at(j+1)*(v-j)
 }
 return {site:a,x,y,z:heights,min,max,dx,dy,mid,ground:(east,north)=>sample(east,north,heights),bed:(east,north)=>sample(east,north,z),span:Math.max(dx,dy,max-min)}
}
export function applyAsset(b,a){
 if(a.kind==='terrain'){b.terrain_asset=a.id;delete b.world_revision}
 if(a.kind==='ores'){b.ore_asset=a.id;b.ore_bodies=structuredClone(a.ore_bodies)}
 if(a.kind==='vehicle'){b.vehicle_asset=a.id;if(b.aircraft_count>1&&!a.info?.dynamics)b.backend='kinematic';if(a.info?.dynamics&&!(b.aircraft_count>1))b.backend='webots'}
 if(a.kind==='planner'){
  b.planner=a.id
  if(b.aircraft_count>1&&a.protocol==='PythonPlanner/v2')b.backend='kinematic'
  if(a.id==='fc_ipp_concurrent')b.backend='webots'
 }
}
// Match the centre-based underground test in server.py. Only explicit
// realignment may change a centre. Movement itself never constrains it.
export function bodyPositionIssue(g,[e,n,h]){
 if(![e,n,h].every(Number.isFinite))return '请填完整磁体坐标'
 const outside=[]
 if(e<g.x[0]||e>g.x.at(-1))outside.push(e<g.x[0]?'西':'东')
 if(n<g.y[0]||n>g.y.at(-1))outside.push(n<g.y[0]?'南':'北')
 if(outside.length)return '中心超出测区'+outside.join('、')+'侧边界'
 const ground=g.bed(e,n)
 if(!Number.isFinite(ground))return '中心所在位置没有有效地面高程'
 if(h>ground)return '中心高出地面 '+(h-ground).toFixed(2)+' 米，需埋入地下至少 0.5 米'
 return ground-h<.5?'中心埋深不足 0.5 米':''
}
export function alignment(b,g,adjust=false){
 const errors=[]
 const [x,y,z]=launchPoint(b,g)
 let h=g.ground(x,y)
 if(!Number.isFinite(h)||z<h+2){
  errors.push('起点越界或净空不足')
  if(adjust){
   const xy=Number.isFinite(h)?[x,y]:[g.x[0]+.14*g.dx,g.y[0]+.14*g.dy]
   b.drone.initial_position_enu_m=[...xy,g.ground(...xy)+b.drone.terrain_tracking_clearance_m]
  }
 }
 b.ore_bodies.forEach((o,i)=>{
  const reason=bodyPositionIssue(g,o.center_enu_m)
  if(reason){
   errors.push('磁体 '+(i+1)+' '+reason)
   if(adjust){
    const [e,n]=o.center_enu_m
    const xy=[e,n].every(Number.isFinite)&&Number.isFinite(g.bed(e,n))?[e,n]:[g.mid[0]+g.dx*.6*((i+1)/(b.ore_bodies.length+1)-.5),g.mid[1]]
    o.center_enu_m=[...xy,g.bed(...xy)-Math.max(25,o.dimensions_m[2]/2+2)]
    delete b.ore_asset
   }
  }
 })
 return errors
}
export function enu(points,frame,g,clearance){
 return points.map(row=>{
  let [e,n,z]=row
  if(frame==='NED'){[e,n]=[n,e];if(z!=null)z=-z}
  const ground=g.ground(e,n)
  return [e,n,z==null?ground+clearance:frame==='AGL'?ground+z:z]
 })
}

// Mirror the single-engine launch rules without overwriting the requested altitude.
export function launchPoint(b,g){
 const [x,y,z]=b.drone.initial_position_enu_m
 if(b.aircraft_count>1)return [x,y,Math.max(z,g.max+b.drone.terrain_tracking_clearance_m)]
 if(b.backend==='webots'||b.planner==='sgp_aipp'){
  const floor=g.ground(x,y)
  if(Number.isFinite(floor))return [x,y,floor+b.drone.terrain_tracking_clearance_m]
 }else if(b.planner==='fixed_lawnmower')return [x,y,Math.max(z,g.max+b.drone.terrain_tracking_clearance_m)]
 return [x,y,z]
}

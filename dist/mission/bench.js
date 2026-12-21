import {clearanceProfile,bindProfile} from './clearanceProfile.js'
import {scopeNotice,attitudeText} from './flightScope.js'
import {shapes} from './oreShape.js'
import {fieldResolution,forwardJob,plotField} from './forward.js'
import {mapPanel} from './observationView.js'
import {paintGrid} from './fieldPaint.js'
import {finished as done,watchRun} from './telemetry.js'
import {modePath,switchMode,loadProblem,experimentMenu} from './modeSwitch.js'
import {fleetSettings,fleetCondition,fleetMonitor,measuredSource,bandStarts} from './fleetLink.js'
import {newExperiment,countOptions,setCount,fleetColors} from './resources.js'
import {api,records,esc} from './archive.js'
import {library} from './library.js'
import {bindLayers} from './hud.js'
import {icon} from './deskIcons.js'
import {mountDesk,runClock} from './desk.js'
import {loadPreview,matchHeight,resourceTitle,matchingCloud,prepareScene,resource,resources,readBench,saveBench,fresh,request,grid,enu,alignment,launchPoint} from './resources.js'
import {inspect3d} from './inspect3d.js'
const $=id=>document.getElementById(id)
const fmt=x=>Number.isFinite(x)?Number(x.toFixed(2)):'—'
const pair=(name,v)=>`<div class="data"><span>${name}</span><b>${esc(v)}</b></div>`
const param=(id,label,val)=>`<label>${label}<input type="number" step="any" id="${id}" value="${esc(val)}"></label>`
const names={QUEUED:'等待计算',BUILDING_WORLD:'创建环境',PREPARING:'初始化飞行中',RUNNING:'飞行中',PAUSED:'已暂停 · 已让出名额',STOPPING:'归档中',TIME_LIMIT:'已达步数上限',STOPPED:'已停止',FAILED:'执行失败',COMPLETED:'已完成',INTERRUPTED:'服务中断'}
export async function bench(dialog,toast){
 const boot=await resources()
 const catalog=await fetch('mission/parts.json').then(r=>r.json()).catch(()=>null)
 const watchId=new URLSearchParams(location.search).get('watch')
 let run=/^run_[a-f0-9]{12}$/.test(watchId)?watchId:localStorage.getItem('aeromag.single.run'),b=readBench()||fresh(boot)
 if(run){
  try{
   const details=await request('details/'+encodeURIComponent(run))
   if(details.draft?.workbench===10)b=details.draft
   else run=null
  }catch(e){
   if(e.status!==404){loadProblem('暂时无法读取当前实验 · '+e.message);return false}
   if(localStorage.getItem('aeromag.single.run')===run)localStorage.removeItem('aeromag.single.run')
   run=null
  }
 }
 const assets=boot.assets,craft=resource(assets,b.vehicle_asset),alg=resource(assets,b.planner)
 // Legacy drafts without explicit layers use the same defaults as server.validate.
 if(!b.geology)b.geology=structuredClone(boot.geology.layers)
 let site=resource(assets,b.terrain_asset),original=null
 const upgradeKey='aeromag.draft.pre20'
 // An archived run keeps its exact resource. A draft that references a removed
 // survey may pick its in-library, same-footprint successor with reversible undo.
 if(!run&&site?.deleted_at&&!b.keepOriginal){
  const successor=matchingCloud(site,assets)
  if(successor){
   original=structuredClone(b);localStorage.setItem(upgradeKey,JSON.stringify(original))
   site=successor;b.terrain_asset=site.id;delete b.world_revision
  }
 }
 if(!run)b.control_version??='velocity_v2'
 if(!site||!craft||!alg){
  const missing=[!site&&'测区',!craft&&'机型',!alg&&'算法'].filter(Boolean).join('、')
  const actions=loadProblem((run?'实验记录':'当前草稿')+'引用的'+missing+'未找到，请确认所用工作区。')
  const restore=document.createElement('button')
  restore.textContent=run?'退出监测并返回草稿':'备份草稿并恢复默认配置'
  restore.onclick=()=>{
   if(run){
    if(localStorage.getItem('aeromag.single.run')===run)localStorage.removeItem('aeromag.single.run')
   }else{
    const key='aeromag.draft.missing.'+Date.now()
    localStorage.setItem(key,JSON.stringify(b))
    saveBench(fresh(boot))
   }
   location.replace('/?bench=1')
  }
  const exportDraft=document.createElement('a')
  exportDraft.download='未载入的实验配置.json'
  exportDraft.href=URL.createObjectURL(new Blob([JSON.stringify(b,null,2)],{type:'application/json'}))
  exportDraft.textContent='导出原配置'
  actions.append(exportDraft,restore)
  return false
 }
 const returnToTask=!run&&new URLSearchParams(location.search).get('panel')==='task'
 const surveyID=new URLSearchParams(location.search).get('exp')
 modePath(watchId&&run?'/?bench=1&watch='+encodeURIComponent(run):'/?bench=1')
 $('status').textContent='正在准备三维测区与碰撞模型…'
 try{
  await prepareScene(site,b,{archived:run})
  if(original){
   const previous=resource(assets,original.terrain_asset)
   await loadPreview(previous)
   matchHeight(b,previous,site)
   alignment(b,grid(site),true)
   b.migration=site.id
  }
 }catch(e){
  loadProblem('场景准备失败 · '+e.message)
  return false
 }
 const g=grid(site),drone=b.drone
 const previewPosition=()=>launchPoint(b,g)
 let tracked=0,transport=''
 let active=!!run,pending=false,result=null,points=[],routes=[],mode='top'
 const count=b.aircraft_count||1,team=count>1
 const scripted=team&&alg.protocol==='PythonPlanner/v2'
 const pairAllowed=count===2&&!!craft.info?.dynamics&&alg.id==='fixed_lawnmower'
 const label=team?count+' 机分区':'单机实验'
 const sgp=alg.id==='fc_ipp_concurrent'?{clearance_min_m:2,clearance_max_m:76}:boot.config.sgp
 const clearanceError=()=>['sgp_aipp','fc_ipp_concurrent'].includes(alg.id)&&(drone.terrain_tracking_clearance_m<sgp.clearance_min_m||drone.terrain_tracking_clearance_m>sgp.clearance_max_m)
 const job=forwardJob(()=>{fieldStatus();render()})
 const needsResource=()=>!active&&!result&&(site.deleted_at||craft.deleted_at)
 let deferred=false
 window.addEventListener('pagehide',e=>{if(!e.persisted){$('dialog').disposePreview?.();job.stop(true)}})
 function prepare(force=false){
  job.update(b,needsResource()?'请先恢复或更换已删除的资源':alignment(b,g).join(' · '),force)
 }
 const persist=()=>{if(!active&&!result){saveBench(b);prepare()}}
 mountDesk({b,label,site,team,count})
 document.querySelector('[data-eye="surface"]').disabled=true
 const view=inspect3d($('benchCanvas'))
 const show=text=>{$('benchMessage').textContent=text;$('benchMessage').title=text}
 const showArea=()=>show((b.backend==='webots'?'Webots':'运动学')+'　·　测区 '+fmt(g.dx)+' × '+fmt(g.dy)+' m')
 const edit=()=>!active&&!pending&&!result
 function eye(which){
  if(which==='surface'&&!job.data)return
  mode=which;view.mode(mode,false,job.data)
  if($('showSlice'))$('showSlice').textContent=mode==='slice'?'返回磁体透视':'三维磁场切片'
  for(const el of document.querySelectorAll('[data-eye]')){
   el.classList.toggle('on',el.dataset.eye===mode)
   el.setAttribute('aria-pressed',String(el.dataset.eye===mode))
  }
  $('note').textContent=mode==='surface'?'正演参考场 · 非飞行观测':mode==='layers'?'岩层剖面 · 水平基底':mode==='ore'?'透视显示 · 模拟磁体':mode==='follow'?(team?(tracked+1)+' 号机 · 原始比例跟飞':'机体模型原始比例'):mode==='top'?'航测 · 机体放大显示':'概览中机体放大显示'
 }
 if(team)$('trackPlane').onchange=e=>{
  tracked=Number(e.target.value)
  view.trackPlane(tracked)
  if(mode==='follow')$('note').textContent=(tracked+1)+' 号机 · 原始比例跟飞'
  telemetry()
 }
 for(const el of document.querySelectorAll('[data-eye]'))el.onclick=()=>eye(el.dataset.eye)
 $('plus').onclick=()=>view.magnify(1.25);$('minus').onclick=()=>view.magnify(.8)
 $('reset').onclick=()=>eye('top')
 bindLayers(({plan,paths,contour})=>{
  view.paths({plan,track:paths})
  view.contour(contour)
 })
 $('paths').addEventListener('click',()=>{
  if($('paths').getAttribute('aria-pressed')==='true'&&!result?.trajectory?.length&&!result?.aircraft?.some(a=>a.trajectory?.length))toast('飞行轨迹已开启，起飞后显示')
 })
 const expand=on=>{document.body.classList.toggle('clean',on);$('exit').hidden=!on}
 $('clean').onclick=()=>expand(true);$('exit').onclick=()=>expand(false)
 window.addEventListener('keydown',e=>{
  if(e.key==='Escape'){
   if($('dialog').open&&!pending)$('dialog').close()
   else if(!$('dialog').open)expand(false)
  }
 })
 const syncPanel=()=>{
  const open=document.body.classList.contains('showPanel')
  $('toggleSide').innerHTML=icon(open?'close':'panel')+(open?'收起':'面板')
  $('toggleSide').setAttribute('aria-expanded',String(open))
  $('toggleSide').setAttribute('aria-controls','drawer')
 }
 const displayPanel=open=>{document.body.classList.toggle('showPanel',open);syncPanel()}
 $('toggleSide').onclick=()=>displayPanel(!document.body.classList.contains('showPanel'))
 syncPanel()
 $('close').onclick=()=>$('dialog').close()
 $('dialog').onclose=()=>{
  $('dialog').disposePreview?.();delete $('dialog').disposePreview;$('content').replaceChildren()
  if(deferred){deferred=false;prepare()}
 }
 $('dialog').onclick=e=>{if(e.target===$('dialog')&&!pending)$('dialog').close()}
 function open(i,suggested){
  if(pending)return
  if(edit()&&!job.data&&!job.error)deferred=true
  library(dialog,i,{draft:b,locked:active,suggested,onSiteChange:()=>{if(edit()&&!job.data){job.stop();deferred=true}}})
 }
 $('siteName').onclick=()=>open(0);$('more').onclick=()=>open()
 $('logs').onclick=()=>records(dialog,log=>switchMode('quick',log),toast,{kind:active?'live':'draft'})
 $('quickMode').onclick=()=>{if(!pending){persist();switchMode('quick')}}
 $('singleMode').onclick=()=>{page('task');displayPanel(true)}
 $('experiments').onclick=()=>experimentMenu(dialog,'bench',()=>$('singleMode').click(),()=>$('quickMode').click())
 $('fresh').onclick=()=>newExperiment(dialog,boot,b,null,run)
 $('configOut').onclick=()=>{
  const a=document.createElement('a');a.download='实验配置.json'
  a.href=URL.createObjectURL(new Blob([JSON.stringify({...b,schema:'aeromag.experiment/1',vehicle:craft.info?{...craft.info,drone}:null},null,2)],{type:'application/json'}));a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
 }
 function monitor(){
  $('benchPanel').innerHTML=`<div id="fleetRead"></div>
  <section class="readGroup flightDetails">
   <button data-pick="1" class="aircraftRow" title="查看或更换机型 · ${esc(resourceTitle(craft))}">
    <span id="portrait" aria-hidden="true">${icon('fleet')}</span>
    <span class="aircraftTitle"><span><span id="monitored">01 号机</span><span id="statusTag"></span></span><strong>${esc(resourceTitle(craft))}</strong></span>
    ${icon('next')}
   </button>
   <div id="sectionRead"><div class="statsRead"></div><div class="profileRead"></div></div><div id="contactAlert" role="alert" hidden></div>
   <details class="extraFlight"><summary>飞行参数<span id="positionHint"></span>${icon('caret')}</summary><div id="flightRead"></div></details>
  </section>
  <section class="readGroup">
   <div class="secHead"><h3>${team?'全机本地磁测汇总':'磁测数据'}</h3><div id="fieldStatus"></div></div>
   <div id="mapRead"></div>
  </section>
  <div id="fleetLink"></div>
  <section class="readGroup"><div class="secHead"><h3>实验资源</h3><small>${b.ore_bodies.length} 个磁体</small></div>
  ${edit()&&b.migration===site.id&&localStorage.getItem(upgradeKey)?'<div id="restoredSurvey">原测区已删除，已换用同范围分类点云，起点与埋深请复核。<button id="undoUpgrade">撤回替换</button><button id="keepUpgrade">保留新版</button></div>':''}
  <div class="assetStack">${[site,alg].map((a,i)=>`<button data-pick="${[0,2][i]}" title="${esc(resourceTitle(a))}">${icon(['mountain','tune'][i])}<small>${['地形','算法'][i]}</small><em>${esc(resourceTitle(a))}</em>${icon('next')}</button>`).join('')}</div>
  ${site.scene.mismatch?'<p class="assetWarning">历史场景版本已变，请以归档记录为准。</p>':''}
  ${site.deleted_at||craft.deleted_at?'<p class="assetWarning">当前引用了已删除的'+(site.deleted_at?'地形':'机型')+'，请点击上方资源替换或恢复。</p>':''}
  ${site.scene.quality?.ground==='surface_proxy'?'<p class="assetWarning">缺少裸地实测，正演以地表近似，低空飞行建议优先使用分类点云。</p>':''}
  ${scopeNotice(b.backend,craft.info,catalog,'monitor')}
  </section>`
  if(view.portrait)$('portrait').replaceChildren(view.portrait)
  bindProfile($('sectionRead').querySelector('.profileRead'),g)
  for(const btn of $('benchPanel').querySelectorAll('[data-pick]'))btn.onclick=()=>open(+btn.dataset.pick)
  if($('undoUpgrade'))$('undoUpgrade').onclick=()=>{
   const prior=JSON.parse(localStorage.getItem(upgradeKey))
   if(prior){prior.keepOriginal=true;saveBench(prior);location.assign('/?bench=1')}
  }
  if($('keepUpgrade'))$('keepUpgrade').onclick=()=>{delete b.migration;persist();monitor()}

  fieldStatus();telemetry()
 }
 let updateMap
 function measured(){
  const root=$('benchPanel')
  const repaint=mapPanel(root,view)
  const select=leader=>{
   updateMap=()=>{
    const grid=leader?result?.leader_observation_map:result?.observation_map
    const label=root.querySelector('[data-accepted]')
    if(label)label.textContent=grid?'已入图 '+grid.accepted+' 条。':''
    repaint(grid,run&&leader?run+'-uav01':run,result?.state==='INTERRUPTED'?'STOPPED':result?.state)
   }
   updateMap()
  }
  if(team)measuredSource(root,b,select)
  else select(false)
 }
 function telemetry(){
  updateMap?.()
  if(!$('flightRead'))return
  $('statusTag').textContent=active?transport:result?'实验记录':'起飞前预览'
  const plane=team?result?.aircraft?.[tracked]:null
  const flight=plane||(tracked===0?result?.flight:null)
  if(team){
   fleetMonitor($('fleetLink'),b,result,tracked,done(result?.state)?run:null)
   $('monitored').textContent=String(tracked+1).padStart(2,'0')+' 号机'
   const list=result?.aircraft||routes.map((r,i)=>({id:i+1,lines:r.length/2,samples:0}))
   const fleet=$('fleetRead')
   if(fleet.querySelectorAll('[data-track]').length!==list.length){
    fleet.innerHTML='<h3>'+label+' · 选择监测对象</h3>'+list.map((a,i)=>'<button class="flySelect" data-track="'+i+'" style="--craft:'+fleetColors[i]+'"><span>'+(i+1)+' 号机'+(scripted?' · 在线规划':' · '+a.lines+' 条线')+'</span><span></span></button>').join('')
   }
   fleet.querySelectorAll('[data-track]').forEach((button,i)=>{
    button.setAttribute('aria-pressed',String(i===tracked))
    button.lastChild.textContent=list[i].samples+' 条读数'
   })
   $('fleetRead').onclick=e=>{
    const target=e.target.closest('[data-track]')
    if(!target)return
    $('trackPlane').value=target.dataset.track
    $('trackPlane').dispatchEvent(new Event('change'))
   }
  }
  const p=plane?.position||(!tracked&&result?.position)||(!tracked&&result?.trajectory?.at(-1))||routes[tracked]?.[0]||previewPosition()
  const kit=craft.info?.assembly
  const guard=flight?.collision
  const profile=$('sectionRead')
  const positionKey=[...p,!!result,drone.tracking_speed_mps].join(',')
  $('contactAlert').hidden=!guard?.event
  $('contactAlert').textContent=guard?.event?'接触记录 · '+(guard.event.message||guard.event.kind):''
  $('positionHint').textContent='机心局部高程 '+fmt(p[2])+' m'
  if(profile.dataset.position!==positionKey){
   profile.dataset.position=positionKey
   const {values,plot}=clearanceProfile(g,p,!result,drone.tracking_speed_mps)
   const read=profile.querySelector('.profileRead')
   profile.querySelector('.statsRead').innerHTML=values
   read.innerHTML=plot
   read.refreshCursor()
  }
  $('flightRead').innerHTML=pair('东 / 北 / 高程',p.map(fmt).join(' / ')+' 米')+
    (guard?pair('碰撞场景',guard.revision.slice(0,10))+pair('机体包围半径',fmt(guard.body_radius_m)+' 米')+
     (Number.isFinite(guard.minimum_clearance_m)?pair('全程最小保守净距',fmt(guard.minimum_clearance_m)+' 米'):'')+
     (guard.event?pair('接触记录',guard.event.message||guard.event.kind):''):'')+
    pair('横滚 / 俯仰 / 偏航',attitudeText(plane?.orientation_xyzw||(tracked===0?result?.orientation_xyzw:null)))+
    (flight?.motor_rad_s?pair('电机转速（转/分）',flight.motor_rad_s.map(value=>Math.round(Math.abs(value)*30/Math.PI)).join(' / '))+pair('推力饱和步数',flight.saturation_steps):'')+
    (Number.isFinite(flight?.error_m)?pair('距当前航点',fmt(flight.error_m)+' 米'):'')+
    (Number.isFinite(flight?.horizontal_speed_mps)?pair('实际水平 / 垂向速度',fmt(flight.horizontal_speed_mps)+' / '+fmt(flight.vertical_speed_mps)+' 米/秒'):'')+
    pair('目标净空',drone.terrain_tracking_clearance_m+' 米')+pair('飞行后端',b.backend==='webots'?'Webots':'运动学')+
    (b.backend==='kinematic'&&alg.id==='fixed_lawnmower'?'<p class="benchGuide">全区定高，按最高障碍留出净空。低处离地更高。</p>':'')
  $('mapRead').innerHTML=(kit?pair('磁力计',kit.instrument_name)+pair(team?'每机探头':'模拟探头',(kit.instrument==='array'?4:1)+' × '+kit.hz+' Hz'):'')+pair('探头读数',result?.samples||0)+pair('仿真步数',result?.step||0)
  const values=result?.map?.values
  const samples=result?.observation_map
  if(samples?.latest){
   $('mapRead').insertAdjacentHTML('beforeend',pair('最近总场异常',fmt(samples.latest.anomaly)+' 纳特斯拉')+
     pair('已采样格数',samples.cells.length+' / '+samples.nx*samples.ny)+'<button class="fieldState" data-grid-map>查看磁测成图　›</button>')
   $('mapRead').querySelector('[data-grid-map]').onclick=()=>page('measured')
  }
  if(samples)$('mapRead').insertAdjacentHTML('beforeend',pair('入图读数 / 全部记录',samples.accepted+' / '+samples.seen))
  else if(Number.isFinite(result?.flight?.valid_samples))$('mapRead').insertAdjacentHTML('beforeend',pair('有效磁测 / 全部记录',result.flight.valid_samples+' / '+result.samples))
  if(!values)return
  const flat=values.flat().filter(Number.isFinite)
  if(!flat.length)return
  const low=flat.reduce((a,b)=>Math.min(a,b)),high=flat.reduce((a,b)=>Math.max(a,b))
  const map=document.createElement('canvas');map.width=values[0].length;map.height=values.length
  paintGrid(map,map.width,map.height,values.flat(),low,high)
  const title={online_gp:'规划器在线预测',observed_samples:'测点插值估计'}[result.map.source]||'算法估计图'
  $('mapRead').insertAdjacentHTML('beforeend','<h3>'+title+'</h3>'+(result.map.sample_count?pair('此帧累计采集',result.map.sample_count+' 条'):'') )
  $('mapRead').append(map)
  $('mapRead').insertAdjacentHTML('beforeend',pair('当前图值范围',fmt(low)+' 至 '+fmt(high)+' 纳特斯拉'))
 }
 function duration(steps){
  const interval=boot.control_period_s?.[b.backend]
  return steps+' 步'+(interval?' · 约 '+fmt(steps*interval)+' 仿真秒':'短程验证')
 }
 function settings(){
  const p=drone.initial_position_enu_m
  $('benchPanel').innerHTML=`<div class="secHead"><h3>${label} · 任务设置</h3></div><fieldset ${edit()?'':'disabled'}>
   <label>实验名称<input id="experimentName" maxlength="70" value="${esc(b.experiment_name)}"></label>
   <div class="libForm">
    <label>无人机数量<select id="aircraftCount">${countOptions(count)}</select></label>
    <label>飞行后端<select id="engineChoice"><option value="kinematic">运动学</option><option value="webots">Webots</option></select></label>
   </div>
   ${alg.id==='fixed_lawnmower'?param('lineCount','总测线数 (2–200)',b.survey_lines||boot.config.planner.y_lines_m.length):''}
   ${team?'<div id="fleetSettings"></div>':''}
   <div id="clearanceWarning"></div>
   ${alg.id==='fc_ipp_concurrent'?'<label>FC-IPP 采样策略<select id="fcSampling"><option value="array">各探头独立采样</option><option value="legacy">共用时钟 · 每轮首条</option><option value="center">仅使用 survey_0</option></select></label>':''}
   <label id="controlField">物理控制器<select id="controlType"><option value="velocity_v2">速度闭环 · 新版</option><option value="stock_v1">原版 · 复现实验</option></select></label>
   <div id="engineScope"></div><p id="actualStart" class="compactHint"></p>
   <div id="hoverPanel" hidden><button id="testHover">Webots 起飞与悬停检查</button><p role="status" id="testResult"></p></div>
   <h3>航速与起点</h3><div class="libForm">${param('speedInput','速度 (m/s)',fmt(drone.tracking_speed_mps))}${param('clearInput','净空 (m)',fmt(drone.terrain_tracking_clearance_m))}
   ${p.map((v,i)=>param('launch'+i,['起点东向','起点北向','起点高程'][i]+' (m)',fmt(v))).join('')}</div>
   <button id="onLand">按障碍上界 + 净空自动设高</button>
   <h3>运行限制</h3><label>执行范围<select id="budget"><option value="0">完整实验</option><option value="80"></option><option value="500"></option></select></label>
   </fieldset><p id="benchHint" class="compactHint"></p><button id="changeAsset">更换地形 / 算法 / 机型</button>`
  if(team)fleetSettings($('fleetSettings'),b,persist,toast)
  $('aircraftCount').onchange=e=>setCount(b,+e.target.value,true,boot.assets)
  if($('lineCount'))$('lineCount').onchange=e=>{
   const n=e.target.valueAsNumber
   if(!Number.isInteger(n)||n<Math.max(2,count)||n>200){e.target.value=b.survey_lines||7;return toast('请填写 '+Math.max(count,2)+'–200 条测线')}
   b.survey_lines=n;persist();updateRoute()
  }
  fieldStatus()
  $('controlType').value=b.control_version||'stock_v1'
  $('controlType').disabled=team||!edit()
  $('controlType').onchange=e=>{b.control_version=e.target.value;hint();persist()}
  $('engineChoice').value=b.backend;$('engineChoice').disabled=team&&!pairAllowed||!edit()||alg.id==='fc_ipp_concurrent'
  if($('fcSampling')){
   $('fcSampling').value=b.fc_sampling||'legacy'
   $('fcSampling').onchange=e=>{b.fc_sampling=e.target.value;persist()}
  }
  $('budget').value=b.verification_steps||0
  $('budget').onchange=e=>{b.verification_steps=+e.target.value;persist()}
  $('changeAsset').onclick=()=>open()
  $('testHover').onclick=async event=>{
   const button=event.currentTarget,report=$('testResult')
   const form=button.closest('fieldset')
   form.disabled=true
   try{
    const draft=structuredClone(b)
    draft.planner='fixed_lawnmower'
    draft.experiment_name='悬停检查 · '+craft.name
    report.textContent='正在试飞，使用当前地形、起点与风速…'
    const {run_id}=await request('start',{draft,backend:'webots',hover_check:true})
    while(button.isConnected){
     await new Promise(resolve=>setTimeout(resolve,800))
     const status=await request('run/'+run_id)
     if(!done(status.state))continue
     report.textContent=(status.state==='COMPLETED'?'通过':'未通过')+' · '+(status.message||status.error?.split('\n').filter(Boolean).at(-1)||status.state)+' · '+run_id
     break
    }
   }catch(err){report.textContent=err.message}
   finally{form.disabled=!edit()}
  }
  $('benchPanel').oninput=()=>{if($('testResult'))$('testResult').textContent=''}
  $('experimentName').oninput=e=>{b.experiment_name=e.target.value;$('title').textContent=b.experiment_name;persist()}
  function hint(){
   for(const id of ['launch0','launch1'])$(id).closest('label').hidden=team
   for(const opt of $('budget').options)if(+opt.value)opt.textContent=duration(+opt.value)
   $('controlField').hidden=b.backend!=='webots'
   $('hoverPanel').hidden=team||!(craft.info?.dynamics&&b.backend==='webots')
   $('launch2').readOnly=team||(b.backend==='webots'||b.planner==='sgp_aipp')
   $('actualStart').textContent=team?(scripted?'各机从分区西侧中点起飞':'各机从分区首条测线起飞')+' · 计划高程 '+fmt(previewPosition()[2])+' 米':'计划起飞位置 · 东 / 北 / 局部高程 '+previewPosition().map(fmt).join(' / ')+' 米'+($('launch2').readOnly?'，高程由地形与净空计算。':'')
   if($('launch2').readOnly)$('launch2').value=fmt(previewPosition()[2])
   else $('launch2').value=fmt(p[2])
   $('onLand').hidden=team||$('launch2').readOnly
   $('engineScope').innerHTML=scopeNotice(b.backend,craft.info,catalog,'settings')
   if(scripted){
    $('benchHint').textContent='多机 Python 仅支持运动学。每架飞机独立规划，航点须在各自的南北分区内。二维航点按地表加净空补高。'
    return
   }
   $('benchHint').textContent=alg.id==='fixed_lawnmower'&&b.backend==='kinematic'?'固定割草在最高障碍上方按目标净空定高。引擎会调整较低的起点高程。':b.backend==='webots'||alg.id==='sgp_aipp'?'引擎按障碍上界和目标净空设置起飞高度。':'起点高程为本地坐标，二维航点按地表加净空补高。'
  }
  hint()
  $('engineChoice').onchange=e=>{b.backend=e.target.value;showArea();if(team){b.control_version='velocity_v2';$('controlType').value=b.control_version}hint();view.locate(previewPosition());persist();updateRoute()}
  for(const [id,k] of [['speedInput','tracking_speed_mps'],['clearInput','terrain_tracking_clearance_m']]){
   $(id).onchange=e=>{const n=e.target.valueAsNumber;if(Number.isFinite(n))drone[k]=n;e.target.value=drone[k];hint();persist();updateRoute()}
  }
  for(let i=0;i<3;i++)$('launch'+i).onchange=e=>{const n=e.target.valueAsNumber;if(Number.isFinite(n))p[i]=n;e.target.value=p[i];hint();view.locate(previewPosition());persist();updateRoute()}
  $('onLand').onclick=()=>{
   const ground=g.ground(...p)
   if(!Number.isFinite(ground))return toast('起点超出地形范围')
   p[2]=ground+drone.terrain_tracking_clearance_m;$('launch2').value=p[2];view.locate(previewPosition());persist()
  }
 }
 function fieldStatus(){
  const surface=document.querySelector('[data-eye="surface"]')
  surface.disabled=!job.data
  surface.title=job.data?'查看正演总场异常的起伏':'正演完成后可查看磁场曲面'
  if(!job.data&&mode==='surface')eye('top')
  const warn=clearanceError()
  const message=alg.name+' 净空要求 '+sgp.clearance_min_m+'–'+sgp.clearance_max_m+' 米，当前 '+drone.terrain_tracking_clearance_m+' 米。'
  for(const id of ['fieldStatus','clearanceWarning']){
   const root=$(id)
   if(!root)continue
   root.innerHTML=id==='fieldStatus'?'<button class="fieldState '+(job.error?'is-error':job.data?'is-ready':'is-busy')+'"><span class="stateDot"></span><span>'+(needsResource()?'待确认测区和机型':job.data?(job.data.sampler==='prism_direct'?'磁场就绪 · 探头直算':'正演磁场已就绪'):job.error?'磁场生成失败 · 查看原因':'正演计算中 · '+esc(job.progress||'准备磁场…'))+'</span>'+icon('next')+'</button>':''
   if(root.firstChild)root.firstChild.onclick=()=>needsResource()?open(site.deleted_at?0:1):page('ore')
   if(warn)root.insertAdjacentHTML('beforeend','<div class="fieldError">'+message+(edit()?'<button class="fixAGL">设为 35 米</button>':'')+'</div>')
   const fix=root.querySelector('.fixAGL')
   if(fix)fix.onclick=()=>{
    drone.terrain_tracking_clearance_m=35
    if($('clearInput'))$('clearInput').value=35
    persist();updateRoute()
   }
  }
  plotField($('benchField'),job,()=>run?job.archived(run):prepare(true))
  if($('showSlice')){
   $('showSlice').disabled=!job.data
   const applySlice=()=>{
    view.slice($('benchField').querySelector('canvas'),job.data.height)
    $('note').textContent='SimPEG 水平切片 · 局部高程 '+fmt(job.data.height)+' 米'
   }
   $('showSlice').onclick=()=>{
    if(mode==='slice')eye('ore')
    else{eye('slice');applySlice()}
   }
  }
 }
 function minerals(){
  const earth=b.earth_field
  $('benchPanel').innerHTML='<div id="benchField" class="fieldCard"></div><div class="libLine fieldActions"><button id="showSlice">三维磁场切片</button><button id="rockView">岩层剖面</button><button id="loadMine">编辑地形磁体</button></div>'+
   '<details class="magEdit"><summary>网格与模型参数</summary><div class="resolution" id="benchResolution"></div>'+
   pair('区域总场',earth.intensity_nt+' nT')+pair('倾角 / 偏角',earth.inclination_deg+'° / '+earth.declination_deg+'°')+
   '<h3>磁体 · '+b.ore_bodies.length+'</h3>'+b.ore_bodies.map((o,i)=>pair((i+1)+' · '+(shapes[o.shape]||'椭球'),o.center_enu_m.map(fmt).join(' / ')+' m')+pair('磁化率',o.susceptibility_si)).join('')+
   '<h3>岩层 · 磁化率</h3>'+b.geology.map(o=>pair(esc(o.name),o.susceptibility_si)).join('')+'</details>'
  fieldResolution($('benchResolution'),b,!edit(),()=>{if(mode==='slice')eye('ore');persist()})
  $('loadMine').onclick=()=>open(0)
  $('rockView').onclick=()=>eye(mode==='layers'?'ore':'layers')
  fieldStatus()
 }
 function page(key){
  updateMap=null
  view.readings(null)
  $('benchPanel').dataset.panel=key
  for(const el of document.querySelectorAll('[data-page]')){
   el.classList.toggle('on',el.dataset.page===key)
   el.setAttribute('aria-pressed',String(el.dataset.page===key))
  }
  if(key==='ore')eye('ore')
  else if(['ore','layers','slice','surface'].includes(mode))eye('top')
  ;({monitor,measured,ore:minerals,task:settings})[key]()
  $('benchPanel').scrollTop=0
 }
 for(const btn of document.querySelectorAll('[data-page]'))btn.onclick=()=>page(btn.dataset.page)

 function render(){
  const short=result?.state==='TIME_LIMIT'&&b.verification_steps&&result.step===b.verification_steps
  $('state').textContent=short?b.verification_steps+' 步验证结束':names[result?.state]||result?.state||(active?'连接中':'草稿预览')
  $('start').textContent=active?(result?.state==='PAUSED'?'继续实验':'暂停实验'):result?'复制并修改':'检查并开始'
  runClock(result?.time_s||0)
  $('state').dataset.phase=result?.state||'draft'
  if(!active&&!result){
   if(clearanceError())$('start').textContent='调整净空'
   else if(!job.data)$('start').textContent=job.error?'检查磁场':'正演中…'
  }
  if(needsResource())$('start').textContent='更换或恢复资源'
  const symbol={'继续实验':'start','暂停实验':'pause','复制并修改':'copy','检查并开始':'start'}[$('start').textContent]
  if(symbol)$('start').insertAdjacentHTML('afterbegin',icon(symbol))
  $('start').disabled=(!site.deleted_at&&!craft.deleted_at&&!result&&!active&&!clearanceError()&&!job.data&&!job.error)||pending||active&&!['RUNNING','PAUSED'].includes(result?.state)
  $('fresh').disabled=(active&&result?.state!=='PAUSED')||pending
  $('quickMode').disabled=pending
  $('benchPanel').inert=pending
  $('stop').hidden=!active;$('stop').disabled=!!result?.stop_requested||pending
  $('report').hidden=!result||active
  $('report').href='review.html?run='+run
  if(result){
   show(result.error?.trim().split('\n').at(-1)||result.message||$('state').textContent)
  }
  telemetry()
 }
 function subscribe(){
  watchRun(run,(next,channel)=>{
   transport=channel
   const changed=!result||next.updated_at==null||next.updated_at!==result.updated_at||
     next.state!==result.state||next.stop_requested!==result.stop_requested
   result=next
   if(done(result.state)){
    active=false
    if(localStorage.getItem('aeromag.single.run')===run)localStorage.removeItem('aeromag.single.run')
    if(['FAILED','INTERRUPTED'].includes(result.state))toast((result.error||result.message||names[result.state]).slice(-150))
   }
   if(changed)view.motion.receive(result)
   render()
  },message=>{
   transport='重连中'
   if($('statusTag'))$('statusTag').textContent=transport
   show(message)
  },()=>{
   active=false
   if(localStorage.getItem('aeromag.single.run')===run)localStorage.removeItem('aeromag.single.run')
   render();$('report').hidden=true
   show('任务已不存在，请检查实验记录或新建实验。')
  })
 }
 async function command(command){
  pending=true;render()
  try{await request('command',{command,run_id:run})}catch(e){toast(e.message)}
  finally{pending=false;render()}
 }
 $('stop').onclick=()=>{
  dialog('结束本次实验？','<p>已采集的数据和轨迹将保留在实验记录中。</p><button id="finish" class="primary">结束并归档</button>')
  $('finish').onclick=()=>{$('dialog').close();command('stop')}
 }
 $('start').onclick=async()=>{
  if(pending)return
  if(active)return command(result.state==='PAUSED'?'resume':'pause')
  if(result){$('fresh').click();return}
  if(site.deleted_at||craft.deleted_at)return open(site.deleted_at?0:1)
  if(clearanceError()||!job.data){page(clearanceError()?'task':'ore');displayPanel(true);return}
  if(!b.experiment_name.trim())return toast('请在任务设置中填写实验名称')
  const issues=alignment(b,g)
  if(issues.length)return toast(issues.join(' · '))
  pending=true;render()
  try{
   const copy=structuredClone(b)
   await request('validate',copy)
   const code=alg.id.startsWith('plugin_')&&alg.protocol!=='Waypoints/v1'
   const inspection=code?await api('library/inspect',{id:alg.id}):null
   if(code&&!/^[a-f0-9]{64}$/.test(alg.sha256||''))throw Error('缺少规划器源码校验值，请在资源库重新导入。')
   const condition=team?esc(fleetCondition(copy)):alg.id==='fixed_lawnmower'&&b.backend==='kinematic'?'定高飞行 · 最低高度为最高障碍加目标净空':b.backend==='webots'||alg.id==='sgp_aipp'?'按障碍上界加目标净空起飞':'按指定起点飞行'
   dialog('确认自定义实验',`${scopeNotice(copy.backend,craft.info,catalog,'confirm')}<h3 translate="no">${esc(copy.experiment_name)}</h3>${pair('无人机数量',count+' 架')}${pair('正演磁场',(copy.field_refine===2?'加密':'标准')+' · '+job.data.key.slice(0,8))}${pair('地形',resourceTitle(site))}${pair('碰撞场景',site.scene.guard.revision.slice(0,10))}${pair('树冠 / 楼体 / 桥段',[site.scene.trees.length,site.scene.buildings.length,site.scene.bridgeDecks.length].join(' / '))}${pair('磁体',copy.ore_bodies.length+' 个')}${pair('机型',craft.name)}${pair('算法',alg.name)}${alg.id==='fixed_lawnmower'?pair('测线数',copy.survey_lines??boot.config.planner.y_lines_m.length):''}${pair('飞行后端',copy.backend==='webots'?'Webots 刚体仿真':'运动学')}${pair('任务',copy.verification_steps?duration(copy.verification_steps):'完整实验')}
   ${craft.info?.assembly?pair('磁力计',craft.info.assembly.instrument_name):''}
   ${alg.id==='fc_ipp_concurrent'?pair('规划器采样',({array:'各探头独立',center:'仅 survey_0',legacy:'共用时钟 · 每轮首条'})[b.fc_sampling||'legacy']):''}
   ${pair('围岩',copy.geology.length+' 层')}
   <p>${condition}。飞行检查地形和三维障碍，正演使用独立地质网格。${site.scene.quality?.ground==='surface_proxy'?'缺少裸地数据，本次使用地表代理。':''}</p>
   ${code?`<details class="trust"><summary>核对即将运行的源码与 SHA-256 校验值</summary><code>${esc(alg.sha256)}</code><pre>${esc(inspection.preview)}</pre></details><p>规划器在限时子进程中运行，仍可能访问本机文件和网络。请仅运行可信代码。</p><label><input id="agreeCode" type="checkbox">我已核对并信任此版本，允许本次运行</label>`:''}
   <p id="launchError"></p><button id="launch" class="primary" ${code?'disabled':''} >按上述模型开始仿真</button>`)
   if(code)$('agreeCode').onchange=e=>$('launch').disabled=!e.target.checked
   $('launch').onclick=async()=>{
    if(pending||code&&!$('agreeCode').checked)return
    pending=true;$('launch').disabled=true;$('close').disabled=true
    try{
     saveBench(copy)
     const r=await request('start',{draft:copy,field_key:job.data.key,backend:copy.backend,verification_steps:copy.verification_steps||0,trust_source:code?alg.sha256:null})
     run=r.run_id;active=true;localStorage.setItem('aeromag.single.run',run)
     $('dialog').close();page('monitor');render();subscribe()
    }catch(e){if(e.message.includes('正演')){$('dialog').close();prepare(true);toast(e.message)}else if($('launchError'))$('launchError').textContent=e.message;else toast(e.message)}
    finally{pending=false;$('close').disabled=false;if($('launch'))$('launch').disabled=false;render()}
   }
  }catch(e){show(e.message);toast(e.message)}
  finally{pending=false;render()}
 }
 $('dialog').oncancel=e=>{if(pending)e.preventDefault()}
 let previewSequence=0,landscapeReady=false
 async function updateRoute(){
  const requestId=++previewSequence
  routes=[]
  let source='',failure=''
  let route=enu(points,alg.output_frame,g,drone.terrain_tracking_clearance_m)
  if(!site.scene.mismatch&&(alg.id==='fixed_lawnmower'||(!team&&!active&&!result&&alg.protocol==='PythonPlanner/v2'))){
   try{
    const a=await api('library/analysis',{id:alg.id,draft:b})
    if(requestId!==previewSequence)return
    routes=a.routes||[]
    route=['command','inferred'].includes(a.kind)?a.points:[]
    source=a.kind==='inferred'?'根据源码推测的路线，实际飞行可能不同。':team?'不同颜色对应不同号机。':''
   }catch(e){failure='暂时无法预览规划航线。'+e.message}
   if(requestId!==previewSequence)return
  }
  const available=!site.scene.mismatch&&route.length>0&&route.every(p=>p.every(Number.isFinite))
  $('plan').disabled=!available
  const online=scripted||['sgp_aipp','fc_ipp_concurrent'].includes(alg.id)
  const reason=site.scene.mismatch?'测区版本不同，已停用规划预览。':online?'在线规划，暂无固定航线。':'当前没有可预览的规划航线。'
  $('planNote').textContent=failure||(available?source:reason)
  if(!available&&$('plan').checked){
   $('plan').checked=false
   $('plan').dispatchEvent(new Event('change',{bubbles:true}))
  }
  if(landscapeReady)view.plan(route,b)
  else{
   await view.landscape(g,b,craft,false,route)
   landscapeReady=true
   eye('top')
  }
  if(scripted)routes=bandStarts(g,count,previewPosition()[2])
  if(team&&routes.length)view.fleet(routes.map(r=>({position:r[0],trajectory:r})),true)
  else view.locate(previewPosition())
 }
 if(alg.protocol==='Waypoints/v1')points=(await api('library/inspect',{id:alg.id})).points
 await updateRoute()
 page(returnToTask?'task':'monitor');if(returnToTask)displayPanel(true);if(active)job.archived(run);else persist();render()
 if(!result)showArea()
 $('load').hidden=true
 if(active)subscribe()
 if(surveyID!==null)import('./organizer.js').then(m=>m.openSurveyRecord(dialog,surveyID,toast)).catch(e=>toast(e.message))
}


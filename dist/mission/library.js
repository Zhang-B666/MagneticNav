import {english} from './i18n/catalog.js'
import {photoPanel} from './photoLayer.js'
import {addEvidence,clearPhoto,modelCounts} from './terrainEvidence.js'
import {terrainCover} from './terrainCover.js'
import {fieldResolution,forwardJob,plotField,magneticEditor} from './forward.js'
import {hangar} from './hangar.js'
import {mapPicker} from './mapPicker.js'
import {editLayers} from './strata.js'
import {analyzeRoute} from './routeSketch.js'
import {api,esc} from './archive.js'
import {icon} from './deskIcons.js'
const $=id=>document.getElementById(id)
const call=(op,body)=>api('library/'+op,body)
import {fleetPlanner,resourceTitle,readyLabel,loadPreview,matchHeight,sameSurvey,matchingCloud,piz,prepareScene,choices,builtins,resource,resources,readBench,saveBench,fresh,applyAsset,alignment,request,grid,enu,launchPoint} from './resources.js'
import {inspect3d} from './inspect3d.js'
const input=(id,label,value,type='number')=>`<label>${label}<input id="${id}" type="${type}" value="${esc(value)}" ${type==='number'?'step="any"':''}></label>`
const frames=`<option value="ENU">东、北、上</option><option value="NED">北、东、下</option><option value="AGL">东、北、离地高度</option>`
const filePick=(id,accept,label)=>`<label class="filePick">${label}<input type="file" id="${id}" accept="${accept}"></label>`
const opt=(v,t)=>`<option value="${esc(v)}">${esc(t)}</option>`
function download(obj,name){
 const link=document.createElement('a')
 link.download=name;link.href=URL.createObjectURL(new Blob([JSON.stringify(obj,null,2)],{type:'application/json'}))
 link.click();setTimeout(()=>URL.revokeObjectURL(link.href),2000)
}
async function fileData(file,limit=60000000){
 if(file.size>limit)throw Error('文件过大，请精简后重试')
 const raw=new Uint8Array(await file.arrayBuffer())
 let text=''
 for(let j=0;j<raw.length;j+=32768)text+=String.fromCharCode(...raw.subarray(j,j+32768))
 return {name:file.name,data:btoa(text)}
}
const upload=async(file,kind)=>apiUpload({...await fileData(file),kind})
async function apiUpload(body){
 const r=await fetch('/api/upload',{method:'POST',body:JSON.stringify(body)})
 const result=await r.json()
 if(!r.ok)throw Error(result.error||'导入失败')
 return result
}

const mapArt=()=>`<div class="codeCover">
<svg class="algoCoverArt" viewBox="0 0 360 220" role="img" aria-label="航磁巡航规划路径与磁异常等值线示意">
 <defs>
  <radialGradient id="magPos" cx="62%" cy="46%" r="34%"><stop offset="0%" stop-color="#f97316" stop-opacity=".34"/><stop offset="55%" stop-color="#f97316" stop-opacity=".08"/><stop offset="100%" stop-color="#f97316" stop-opacity="0"/></radialGradient>
  <radialGradient id="magNeg" cx="34%" cy="58%" r="30%"><stop offset="0%" stop-color="#3b82f6" stop-opacity=".34"/><stop offset="60%" stop-color="#3b82f6" stop-opacity=".08"/><stop offset="100%" stop-color="#3b82f6" stop-opacity="0"/></radialGradient>
  <linearGradient id="pathGlow" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#38bdf8"/><stop offset="55%" stop-color="#818cf8"/><stop offset="100%" stop-color="#34d399"/></linearGradient>
 </defs>
 <rect width="360" height="220" fill="#0b1018"/>
 <g stroke="rgba(148,163,184,0.08)" stroke-width="1">
  <path d="M45 0V220M105 0V220M165 0V220M225 0V220M285 0V220M345 0V220"/>
  <path d="M0 36H360M0 82H360M0 128H360M0 174H360"/>
 </g>
 <rect width="360" height="220" fill="url(#magPos)"/>
 <rect width="360" height="220" fill="url(#magNeg)"/>
 <g fill="none" stroke-width="1">
  <ellipse cx="222" cy="100" rx="74" ry="48" stroke="rgba(249,115,22,0.22)" stroke-dasharray="3 3"/>
  <ellipse cx="222" cy="100" rx="46" ry="30" stroke="rgba(249,115,22,0.34)"/>
  <ellipse cx="222" cy="100" rx="22" ry="14" stroke="rgba(251,146,60,0.52)"/>
  <ellipse cx="122" cy="126" rx="56" ry="36" stroke="rgba(59,130,246,0.22)" stroke-dasharray="3 3"/>
  <ellipse cx="122" cy="126" rx="30" ry="20" stroke="rgba(96,165,250,0.38)"/>
 </g>
 <path d="M52 168 C78 164, 86 64, 122 64 S162 148, 200 132 S226 56, 266 68 S286 140, 314 104" fill="none" stroke="url(#pathGlow)" stroke-opacity=".22" stroke-width="7" stroke-linecap="round"/>
 <path d="M52 168 C78 164, 86 64, 122 64 S162 148, 200 132 S226 56, 266 68 S286 140, 314 104" fill="none" stroke="url(#pathGlow)" stroke-width="2.2" stroke-linecap="round"/>
 <g fill="#0b1018" stroke-width="2">
  <circle cx="52" cy="168" r="5" fill="#f59e0b" stroke="#0b1018"/>
  <circle cx="122" cy="64" r="4" stroke="#38bdf8"/>
  <circle cx="200" cy="132" r="4.5" stroke="#818cf8"/>
  <circle cx="266" cy="68" r="4" stroke="#34d399"/>
  <circle cx="314" cy="104" r="5" fill="#f8fafc" stroke="#34d399"/>
 </g>
 <circle cx="200" cy="132" r="10" fill="none" stroke="rgba(129,140,248,0.45)" stroke-width="1.2"/>
</svg>
<div class="coverPills"><span>Python</span><span>CSV</span><span>JSON</span></div>
</div>`
const pair=(k,v)=>`<div class="data"><span>${esc(k)}</span><b>${esc(v??'未指定')}</b></div>`
const fmt=n=>Number.isFinite(n)?Number(n.toFixed(2)):'—'
const stats=rows=>'<div class="assetStats">'+rows.map(([k,v])=>`<div><small>${k}</small><b>${esc(v)}</b></div>`).join('')+'</div>'
const chooseOrder=[0,2,1]
function art(i){return [`<canvas id="tileLand"></canvas>`,`<canvas id="tileCraft"></canvas>`,mapArt()][i]}
function disposeModal(){
 const modal=$('dialog')
 modal.disposePreview?.();delete modal.disposePreview
}
// A browser click may follow a drag back to the origin or a two-finger pinch.
// Only a single, uninterrupted primary press can set the launch point.
function bindStartPick(canvas,place){
 let press=null
 const cancel=()=>{press=null}
 const plain=e=>e.isPrimary&&!e.shiftKey&&!e.altKey&&!e.ctrlKey&&!e.metaKey
 const moved=e=>Math.hypot(e.clientX-press.x,e.clientY-press.y)>5
 canvas.addEventListener('pointerdown',e=>{
  if(press||!canvas.classList.contains('pickingStart')||!plain(e)||e.button!==0)return cancel()
  press={id:e.pointerId,x:e.clientX,y:e.clientY}
 })
 canvas.addEventListener('pointermove',e=>{
  if(!press||e.pointerId!==press.id)return
  if(!plain(e)||e.buttons!==1||moved(e)||e.getCoalescedEvents?.().some(moved))cancel()
 })
 canvas.addEventListener('pointerup',e=>{
  const ok=press&&e.pointerId===press.id&&plain(e)&&e.button===0&&!moved(e)
  cancel()
  if(ok&&canvas.classList.contains('pickingStart'))place(e)
 })
 for(const event of ['pointercancel','lostpointercapture','wheel'])canvas.addEventListener(event,cancel)
 return cancel
}
export function library(dialog,initial,options={}){
 disposeModal()
 if(initial===undefined){
  const small=['三维地形 · 航片对照 · 地下磁体','机型参数 · 三维装配 · 动力学','算法仓库 · 本地代码 · 航点']
  const badges=['3D TERRAIN','UAV RIG','PATH PLANNER']
  dialog('资源库',`<div class="shelves">${chooseOrder.map(i=>`<button data-kind="${i}"><div class="shelfArt">${art(i)}<span class="shelfBadge">${badges[i]}</span></div><div class="shelfMeta"><strong>${icon(choices[i][0])}${choices[i][1]}<span>→</span></strong><small>${small[i]}</small></div></button>`).join('')}</div>`,true)
  const modal=$('dialog')
  for(const b of modal.querySelectorAll('[data-kind]'))b.onclick=()=>library(dialog,+b.dataset.kind,options)
  const land=$('tileLand')
  land.setAttribute('aria-label','Piz d’Err 实测地形与示意岩层剖面')
  land.title='高山露头地形，岩层为示意'
  request('preview/'+piz).then(({z})=>{
   if(land.isConnected)terrainCover(land,z)
  }).catch(()=>{
   if(land.isConnected)land.replaceWith(document.createTextNode('地形剖面暂不可用'))
  })
  const tile=inspect3d($('tileCraft'))
  modal.disposePreview=tile.destroy
  tile.vehicle({info:{color:'#9ebacc'}}).catch(()=>{})
  return
 }
 const mode=initial,algo=mode===2,drone=mode===1
 dialog(choices[mode][1],`<section class="assetPage">
 <div class="assetBread"><button id="libBack">‹　资源库</button>
 ${chooseOrder.map(i=>`<button data-kind="${i}" aria-pressed="${i===mode}">${icon(choices[i][0])}${choices[i][1]}</button>`).join('')}</div>
 <div class="assetBody"><div class="assetRail">
 <div class="assetHeading"><b id="libSection">可用资源</b><span id="libCount"></span></div>
 ${algo?'':'<button id="assetTrash" aria-pressed="false">已删除</button>'}<input id="filterAsset" type="search" placeholder="${algo?'筛选名称':'查名称、类型或版本号'}" aria-label="按名称、类型或版本筛选">
 <div id="libList"></div></div>
 <div class="assetCenter"><div class="assetHeading"><b id="libName">正在准备…</b><span id="libType"></span></div>
 ${drone?'<div id="kitScope" role="status"></div>':''}
 <div class="inspectBox"><canvas id="inspectCanvas"></canvas><div id="inspectText" hidden></div>
 <div id="inspectNav"><button id="modelReset">复位</button><button id="modelPlus" title="放大" aria-label="放大">＋</button><button id="modelMinus" title="缩小" aria-label="缩小">−</button><button id="modelTop">俯视</button>${mode===0?'<button type="button" data-nearby>低空近看</button><button type="button" data-photo-switch hidden>实景</button>':''}<button id="explodeKit" hidden>分解查看</button><button id="layerView" hidden>编辑岩层</button>
 ${!drone?'<button id="modelCut">编辑磁体</button><button id="modelContour" title="等高距 10 米">等高线</button><button id="enlarge">放大预览</button><button id="pickStart" aria-pressed="false" hidden>点选起点</button>':''}</div>
 <div class="inspectFooter"><div id="inspectTip">左键按所选模式拖动 · 右键旋转 · 中键平移 · 滚轮缩放</div><span data-map-credit></span></div></div><div id="libStats"></div></div>
 <div class="assetRight"><div id="libPane"></div><div id="assetInfo"></div></div></div>
 <div class="assetFoot"><div class="jumpAsset"><button id="jumpRail">列表</button><button id="jumpView">预览</button><button id="jumpForm">参数</button></div><div id="libMsg" role="status">正在读取资源…</div><button id="fitBench" hidden>调整冲突项</button><button class="primary" id="applyBench" disabled>应用到主实验台 →</button></div>
 </section>`,true)
 const root=$('libPane'),message=$('libMsg'),list=$('libList'),modal=$('dialog')
 const right=root.closest('.assetRight')
 const toPreview=()=>$('inspectCanvas').closest('.assetCenter').scrollIntoView({block:'start'})
 $('jumpRail').onclick=()=>list.closest('.assetRail').scrollIntoView({block:'start'})
 $('jumpView').onclick=toPreview
 $('jumpForm').onclick=()=>right.scrollIntoView({block:'start'})
 const active=()=>root.isConnected&&modal.open
 const say=text=>{if(active())message.textContent=text}
 const act=(fn,hint='正在检查…')=>async e=>{
   const el=e.currentTarget,stamp=version
   el.disabled=true;say(hint)
   try{await fn(el,stamp)}catch(err){if(stamp===version)say(err.message)}
   finally{el.disabled=false;if(el.type==='file')el.value=''}
 }
 let version=0,viewer,boot,assets=[],candidate,current,seq=0,iso=false,unsaved=false,busy=false
 function change(i){
  if(busy)return
  if(!loadingPreview&&candidate&&!archived()&&!unsaved&&!layerInvalid&&!magneticError&&(!$('applyBench').disabled||mode===0&&!job.error))options.selection=structuredClone(candidate)
  library(dialog,i,options)
 }
 $('libBack').onclick=()=>change()
 for(const b of modal.querySelectorAll('[data-kind]'))b.onclick=()=>change(+b.dataset.kind)
 let picker
 modal.disposePreview=()=>{job.stop();version++;seq++;viewer?.destroy();kit?.destroy();picker?.close()}
 let kit,picking=false,layerInvalid=false
 function showCanvas(show){
   $('inspectCanvas').hidden=$('inspectNav').hidden=$('inspectTip').hidden=!show
   $('inspectText').hidden=show
   if(show&&!viewer)viewer=inspect3d($('inspectCanvas'))
 }
 $('modelReset').onclick=()=>viewer.mode('scene')
 $('modelTop').onclick=()=>viewer.top()
 $('modelPlus').onclick=()=>viewer.magnify(1.25)
 $('modelMinus').onclick=()=>viewer.magnify(.8)
 if(!drone){
  $('modelCut').textContent=algo||options.locked?'地下透视':'编辑磁体'
  $('modelCut').onclick=()=>{
   if(picking)togglePick(false)
   viewer.mode('ore')
   if($('bodyPanel')){
    $('bodyPanel').open=true
    if(!options.locked)$('moveMine')?.click()
    right.scrollTop=$('bodyPanel').getBoundingClientRect().top-right.getBoundingClientRect().top+right.scrollTop-15
   }
  }
  $('enlarge').onclick=e=>{const zoom=e.target.closest('.inspectBox').classList.toggle('widePreview');e.target.textContent=zoom?'退出放大':'放大预览'}
  const canvas=$('inspectCanvas'),tip=$('inspectTip'),navHint=tip.textContent
  tip.dataset.navigation=navHint
  $('pickStart').hidden=algo
  function togglePick(on){
   cancelPick()
   picking=on;$('pickStart').classList.toggle('lit',on)
   $('pickStart').setAttribute('aria-pressed',String(on))
   canvas.classList.toggle('pickingStart',on)
   tip.textContent=tip.dataset.navigation=on?'单击地形设置起点 · 拖动只调整视角':navHint
   if(on)viewer.mode('top')
  }
  $('pickStart').onclick=()=>togglePick(!picking)
  right.addEventListener('toggle',e=>{
   if(picking&&e.target.open&&e.target.matches('#layerPanel,#bodyPanel'))togglePick(false)
  },true)
  const cancelPick=bindStartPick(canvas,e=>{
   if(!picking||loadingPreview||!active())return
   const p=viewer.pick(e)
   if(!p){say('请选择测区网格内的地表。');return}
   const [x,y,z]=p,g=grid(resource(assets,candidate.terrain_asset))
   candidate.drone.initial_position_enu_m=[x,y,z+candidate.drone.terrain_tracking_clearance_m]
   viewer.locate(launchPoint(candidate,g));togglePick(false);section(g);conflict()
  })
  $('modelContour').onclick=e=>{iso=!iso;viewer.contour(iso);e.currentTarget.classList.toggle('lit',iso)}
 }
 const name=a=>a.kind==='terrain'?'地形':a.kind==='ores'?'磁体组':a.kind==='vehicle'?(a.info?'参数机型':'GLB 模型'):a.protocol==='Waypoints/v1'?'固定航点':a.builtin?'内置算法':'Python'
 const type=a=>({terrain:0,ores:0,vehicle:1,planner:2})[a.kind]
 let trash=false,showVariants=false
 if(!algo)$('assetTrash').onclick=()=>{trash=!trash;renderList()}
 function archived(){
  return !algo&&(current?.deleted_at||mode===0&&resource(assets,candidate?.terrain_asset)?.deleted_at)
 }
 async function recycle(a){
  const restore=!!a.deleted_at
  if(busy||!restore&&!confirm(document.documentElement.lang==='en'?'Move “'+a.name+'” to Trash? Files and existing experiments are kept. You can restore it later.':'将“'+a.name+'”移到已删除？原文件和既有实验会保留，可随时恢复。'))return
  busy=true
  try{
   const result=await api('recycle',{scope:'resource',ids:[a.id],action:restore?'restore':'delete'})
   if(!active())return
   a.deleted_at=result.deleted_at
   if(restore)trash=false
   renderList()
  }catch(err){say(err.message);return}
  finally{busy=false}
  if(!active())return
  if(mode===0&&!loadingPreview)conflict();else updateApply()
  say(restore?'已恢复，点击名称载入预览。':'已移到“已删除”，既有实验仍可读取。')
 }
 function renderList(){
   const q=$('filterAsset').value.toLowerCase().trim()
   const matching=assets.filter(a=>type(a)===mode&&!!a.deleted_at===trash&&[a.name,resourceTitle(a),readyLabel(a),english(resourceTitle(a)),english(readyLabel(a)),a.id,a.ready?.version?'R'+a.ready.version:'',a.ready?.revision,a.ready?.sensor].join(' ').toLowerCase().includes(q))
   const variants=a=>!trash&&a.kind==='terrain'&&matchingCloud(a,assets)
   const rank=a=>a.manifest?.geometry==='classified'||a.info?.dynamics?0:variants(a)?2:1
   const data=matching.filter(a=>!variants(a)||showVariants||q||a.id===current?.id).sort((a,b)=>rank(a)-rank(b))
   $('libCount').textContent=data.length===matching.length?data.length:data.length+' / '+matching.length
   if(!algo){
    $('libSection').textContent=trash?'已删除':'可用资源'
    $('assetTrash').setAttribute('aria-pressed',trash)
    $('assetTrash').textContent=trash?'‹ 返回可用资源':'已删除 · '+assets.filter(a=>type(a)===mode&&a.deleted_at).length
   }
   list.innerHTML=data.map(a=>{
    const picked=a.id===current?.id||mode===0&&!loadingPreview&&[candidate?.terrain_asset,candidate?.ore_asset].includes(a.id)
    const title=esc(resourceTitle(a)),ready=a.ready
    const used=options.draft||readBench()
    const applied=used&&[used.terrain_asset,used.vehicle_asset,used.planner].includes(a.id)
    const state=trash?'':picked&&loadingPreview?'准备中':picked&&applied?'当前实验':picked?'预览中':applied?'已应用':''
    const desc=ready?.counts?[readyLabel(a),modelCounts(a)].filter(Boolean).join(' · '):readyLabel(a)||name(a)
    const note=a.source_error?'来源需检查':ready?.geometry==='landcover'?'地物含估算':ready?.missing?.length?'待补 '+ready.missing.join('、'):a.kind==='vehicle'&&!a.info?.dynamics?(a.builtin?'内置 · 基准刚体':'自存 · 基准刚体'):''
    return `<div class="resourceEntry"><button class="assetItem" title="载入 ${title}" data-resource="${esc(a.id)}" aria-pressed="${picked}" ${trash?'disabled':''}>${icon(a.kind==='ores'?'ore':a.kind==='terrain'?'layers':choices[mode][0])}<span>${title}<small>${esc(desc)}${a.kind==='ores'?' · '+a.ore_bodies.length+' 个':''}</small><small class="versionLine">${[state,note,ready?.version?'检查版本 '+ready.version+(ready.revision?' · '+ready.revision.slice(0,6):''):''].filter(Boolean).map(esc).join(' · ')}</small></span></button>
    ${algo||(!trash&&applied)?'':'<button class="assetRemove" data-recycle="'+esc(a.id)+'" aria-label="'+(trash?'恢复':'删除')+' '+title+'">'+(trash?'恢复':'删除')+'</button>'}</div>`
   }).join('')||'<p>没有匹配项</p>'
   const optional=matching.filter(a=>a.id!==current?.id&&variants(a))
   if(!q&&optional.length){
    list.insertAdjacentHTML('beforeend','<button id="showVariants" aria-expanded="'+showVariants+'">'+(showVariants?'收起同范围其他来源':'同范围其他来源 · '+optional.length)+' </button>')
    $('showVariants').onclick=()=>{showVariants=!showVariants;renderList()}
   }
   for(const b of list.querySelectorAll('[data-resource]'))b.onclick=()=>select(resource(assets,b.dataset.resource))
   for(const b of list.querySelectorAll('[data-recycle]'))b.onclick=()=>recycle(resource(assets,b.dataset.recycle))
 }
 $('filterAsset').oninput=renderList
 function add(a,adopt=false){
   if(!active())return
   assets=assets.filter(item=>item.id!==a.id)
   trash=false;assets.unshift(a);$('filterAsset').value='';select(a,adopt===true)
 }
 let magneticError='',loadingPreview=false
 const job=forwardJob(job=>{
   if(!active())return
   plotField($('libField'),job,()=>conflict(true))
   updateApply()
 })
 function conflict(retry=false){
   if(mode===0)job.update(candidate,archived()?'恢复或选择可用地形后再正演':magneticError||(layerInvalid?'请修正岩层参数':alignment(candidate,grid(resource(assets,candidate.terrain_asset))).join(' · ')),retry===true)
   updateApply()
 }
 function updateApply(){
   if(loadingPreview){$('applyBench').disabled=true;return}
   if(archived()){$('applyBench').disabled=true;say("这份资源已删除。点选可用资源替换，或到「已删除」中恢复。");return}
   if(!resource(assets,candidate?.terrain_asset)?.scene){$('applyBench').disabled=true;return}
   const problems=alignment(candidate,grid(resource(assets,candidate.terrain_asset)))
   if(mode===0&&$('libField')){
    // Local validation is already shown beside the edited parameters.
    $('libField').hidden=!!(magneticError||layerInvalid||problems.length)
   }
   if(candidate.aircraft_count>1&&!fleetPlanner(resource(assets,candidate.planner))){
    $('applyBench').disabled=true
    say('多机可用固定测线或按分区独立规划的 PythonPlanner/v2。共用目标点和其他算法请先切到单机。')
    return
   }
   $('fitBench').hidden=!problems.length||unsaved
   $('applyBench').disabled=!!problems.length||unsaved||!!options.locked||layerInvalid||busy||mode===0&&!job.data
   if(!problems.length&&mode===0&&!options.locked){
    say(job.error||(!job.data?(job.progress||'正在生成三维磁场，完成后可应用到主实验台。'):'正演已完成 · 应用后将使用这份磁场采样。'))
    return
   }
   say(layerInvalid?'请修正岩层参数。':options.locked?'实验运行中，仅可预览和导入。':unsaved?'参数有变动，请先保存或修正输入。':problems.length?problems.join(' · ')+'。可将越界点移回测区并修正高度。':drone?($('adoptFlight')?.checked?'将使用机型内保存的起点、速度和净空。':'将保留当前实验的起点、速度和净空。'):'应用后将在主实验台使用所选资源。')
 }
 $('fitBench').onclick=async()=>{
   alignment(candidate,grid(resource(assets,candidate.terrain_asset)),true)
   const id=seq
   try{
    await preview(current,id)
    if(active()&&seq===id){
     if(drone)vehicle(current)
     conflict()
    }
   }catch(e){say(e.message)}
 }
 $('applyBench').onclick=async()=>{
  if(loadingPreview||archived()||busy||unsaved||options.locked||mode===0&&!job.data||layerInvalid||root.closest('.choosingSite'))return
  const id=seq,copy=structuredClone(candidate)
  busy=true;$('applyBench').disabled=true;say('正在校验地形、磁体和飞行参数…')
  try{
   if(copy.planner.startsWith('plugin_')){
    const alg=resource(assets,copy.planner)
    if(alg?.protocol==='Waypoints/v1'){
     const g=grid(resource(assets,copy.terrain_asset))
     const {points}=await call('inspect',{id:alg.id})
     const path=enu(points,alg.output_frame,g,copy.drone.terrain_tracking_clearance_m)
     if(path.some(p=>!Number.isFinite(g.ground(...p))||p[2]<g.ground(...p)))throw Error('当前航点与地形冲突，请在巡航算法页重新选择。')
    }
   }
   await request('validate',copy)
   if(!active()||seq!==id||unsaved||JSON.stringify(copy)!==JSON.stringify(candidate))return
   if(mode===0&&copy.migration!==copy.terrain_asset)delete copy.migration
   saveBench(copy)
   location.assign('/?bench=1')
  }catch(e){say(e.message)}
  finally{busy=false;if(active()&&seq===id&&!unsaved)$('applyBench').disabled=layerInvalid||mode===0&&!job.data}
 }
 async function select(a,adopt=false){
  if(!active()||busy||!a)return
  picker?.close()
  const id=++seq
  if(algo){$('inspectText').replaceChildren()}
  if(algo&&$('adapter')){$('adapter').replaceChildren();$('files').replaceChildren();$('candidates').replaceChildren()}
  kit?.destroy()
  // Only a completed selection may become the next height reference.
  const next=structuredClone(mode===0&&candidate?candidate:options.selection||options.draft||readBench()||fresh(boot))
  if(!next.geology)next.geology=structuredClone(boot.geology.layers)
  delete next.fitNotice
  loadingPreview=true
  root.closest('.assetRight').scrollTop=0
  current=a;unsaved=false
  if(mode===0){
   job.stop()
   clearPhoto($('inspectCanvas').parentElement)
   $('assetInfo').replaceChildren();$('libStats').replaceChildren()
   $('libName').textContent=resourceTitle(a);$('libType').textContent='准备中'
   $('inspectCanvas').parentElement.classList.remove('failed')
   $('inspectCanvas').parentElement.classList.add('loadingPreview')
  }
  const previous=resource(assets,next.terrain_asset)
  const changedSite=a.kind==='terrain'&&next.terrain_asset!==a.id
  if(a.kind!=='vehicle'||next.vehicle_asset!==a.id)applyAsset(next,a)
  $('applyBench').disabled=true
  $('fitBench').hidden=true
  say('正在建立三维场景并核对障碍范围…')
  renderList()
  const site=resource(assets,next.terrain_asset)
  if(changedSite)options.onSiteChange?.()
  try{
   await prepareScene(site,next)
   if(changedSite&&sameSurvey(previous,a))await loadPreview(previous)
  }catch(e){
   if(active()&&id===seq){$('libType').textContent='请重试';$('inspectCanvas').parentElement.classList.add('failed');say('准备失败 · '+e.message+' · 再次点击资源重试')}
   return
  }
  if(!active()||id!==seq)return
  candidate=next
  if(changedSite){
   if(sameSurvey(previous,a)){
    matchHeight(candidate,previous,a)
   }
   delete candidate.migration;delete candidate.keepOriginal
   const issues=alignment(candidate,grid(a),true)
   if(issues.length)say('已按新测区重新安放，请复核当前坐标。')
  }
  renderList()
  $('applyBench').disabled=true;$('fitBench').hidden=true;$('assetInfo').replaceChildren()
  $('libName').textContent=resourceTitle(a);$('libType').textContent=name(a)
  $('libStats').replaceChildren();say('正在载入预览…')
  if(drone)vehicle(a,adopt)
  try{
   await preview(a,id)
   if(!active()||seq!==id)return
   $('inspectCanvas').parentElement.classList.remove('loadingPreview')
   loadingPreview=false;renderList();conflict()
  }catch(e){if(active()&&seq===id){$('inspectCanvas').parentElement.classList.add('failed');say('预览失败 · '+e.message)}}
 }
 function section(g){
  const [x,y,z]=launchPoint(candidate,g)
  const h=g.ground(x,y)
  if(!Number.isFinite(h)){$('cross').textContent='请点选地形内的起点。';return}
  const sample=g.x.map(e=>g.ground(e,y)),lo=Math.min(...sample),hi=Math.max(...sample)
  const path=sample.map((val,i)=>[300*i/(sample.length-1),65-56*(val-lo)/(hi-lo||1)].join(',')).join(' ')
  const px=300*(x-g.x[0])/g.dx,py=65-56*(h-lo)/(hi-lo||1)
  $('cross').innerHTML=`<h3>起点东西向障碍上界</h3>
  <svg viewBox="0 0 300 74" class="crossPlot" aria-label="起点所在东西方向的相对地形剖面">
   <polygon points="0,74 ${path} 300,74" fill="#4cdabd21"/>
   <polyline points="${path}" fill="none" stroke="#68dbbe" stroke-width="1.7"/>
   <path d="M${px} 0V74" stroke="#edc77f" stroke-dasharray="3 3"/>
   <circle cx="${px}" cy="${py}" r="4" fill="#ffbd57"/></svg>
   <div class="legend"><span>西　${fmt(lo)} 米（最低）</span><span>（最高）${fmt(hi)} 米　东</span></div>
   ${pair('起点东 / 北',fmt(x)+' / '+fmt(y)+' 米')}${pair('障碍上界 / 预计起飞高程',fmt(h)+' / '+fmt(z)+' 米')}`
 }
 async function preview(a,id){
  const g=grid(resource(assets,candidate.terrain_asset)),info=$('assetInfo'),summary=$('libStats')
  const code=algo&&!a.builtin?await call('inspect',{id:a.id}):null
  if(!active()||id!==seq)return
  showCanvas(!algo||!!code?.points)
  if(drone){
    summary.innerHTML=stats([['跟踪速度',candidate.drone.tracking_speed_mps+' 米/秒'],['净空',candidate.drone.terrain_tracking_clearance_m+' 米'],['旋翼跨度',a.info?a.info.rotor_span_m+' 米':'模型自带']])
    await viewer.vehicle(a)
    if(active()&&seq===id)kit?.refresh()
  }else if(!algo){
    const site=resource(assets,candidate.terrain_asset)
    info.innerHTML=`<div id="cross"></div><h3>测区信息</h3>${pair('当前地形',site.name)}${pair('网格',g.x.length+' × '+g.y.length)}${pair('东西跨度',fmt(g.dx)+' 米')}${pair('南北跨度',fmt(g.dy)+' 米')}${pair('地表','三维碰撞与保守上界')}`
    const meta=site.manifest
    const d=site.scene,q=d.quality||{}
    info.insertAdjacentHTML('afterbegin','<div class="surveyModel"><strong>场景与碰撞核查</strong>'+
     pair('地质基准',meta?.doi?'摄影测量高程':q.ground==='surface_proxy'?'地表代理 · 缺少裸地':'地面网格')+
     pair('地形源间距',fmt(q.groundStepM||d.spacing)+' 米')+
     pair('工作网格间距',fmt(q.simulationStepM||g.dx/(g.x.length-1))+' 米')+
     pair('模型数 · 冠 / 楼 / 桥',[d.trees.length,d.buildings.length,d.bridgeDecks?.length||0].join(' / '))+
     pair('场景版本',d.guard.revision.slice(0,10))+
     '<small>树冠与楼体含推断，碰撞使用该次生成的几何。'+esc([...(q.warnings||[]),d.warning].filter(Boolean).join(' · '))+'</small></div>')
    const fine=matchingCloud(site,assets)
    if(meta?.geometry==='stereo'){
     info.insertAdjacentHTML('afterbegin','<h3>双目视差重建</h3>'+pair('有效匹配',meta.samples+' 像素 · '+fmt(meta.match_fraction*100)+'%')+pair('基线',meta.baseline_m+' 米')+pair('最远插补距离',fmt(meta.max_fill_m)+' 米')+'<p>双目估算的相对地表，含植被和建筑，未做绝对高程校核。</p>')
    }
    if(meta?.geometry==='classified'){
     const count=n=>Number(n||0).toLocaleString('zh-CN')
     const c=meta.class_counts
     info.insertAdjacentHTML('afterbegin','<div class="surveyModel"><strong>分类三维点云</strong>'+
      pair('数据来源',meta.sources_las?'瑞士 · '+Array.from(new Set(meta.sources_las.map(x=>x.year))).join(' / '):'本地 LAS / LAZ')+pair('区内回波',count(meta.crop_count))+
      pair('地面点',count(c[2]))+pair('植被点',count((c[3]||0)+(c[4]||0)+(c[5]||0)))+pair('全景显示点',count(meta.point_count))+
      pair('碰撞网格',g.x.length+' × '+g.y.length)+pair('正演基准','裸地')+
      '<small>'+esc(meta.credit)+'</small></div>')
    }else if(meta?.data_kind==='DSM'){
     info.insertAdjacentHTML('afterbegin',`<h3>来源与精度</h3>${pair('中心纬 / 经',meta.center.slice().reverse().join(' / '))}
      ${pair('高程',meta.credit+' · '+meta.vertical)}${pair('源数据间距',meta.source_step_m+' 米 · 含地表物')}
      ${pair('局部高程零点',fmt(meta.origin[2])+' 米')}
      <p>${meta.geometry==='lidar'?'裸地用于磁体埋深和地质正演，飞行按含障碍的网格计算。两层测量年份可能不同。':'地表代替裸地，无法解析细小障碍。'}岩层与磁体为合成假设。</p>`)
     if(meta.geometry==='lidar'&&!fine){
      const saved=assets.find(r=>!r.deleted_at&&r.manifest?.geometry==='classified'&&r.manifest.parent_asset===site.id)
      info.insertAdjacentHTML('afterbegin','<div class="surveyModel"><strong>源数据升级 · 分类点云</strong><small>保留树冠与林下的多层回波。首次需下载原始分区，可能占数百 MB 至数 GB。</small><button id="buildCloud" class="primary">'+(saved?'载入分类点云':'下载并重建点云')+'</button></div>')
      $('buildCloud').onclick=act(async el=>{
       el.textContent='正在读取并校验点云…'
       try{
        const model=saved||await request('terrain/cloud',{id:site.id})
        if(active()&&seq===id)add(model)
       }finally{el.textContent='载入分类点云'}
      },'正在重建分类点云…')
      info.insertAdjacentHTML('afterbegin','<div class="surveyModel"><strong>激光雷达三维实景</strong>'+pair('显示网格',meta.render_shape.join(' × '))+pair('仿真网格',g.x.length+' × '+g.y.length)+'<small>显示间距约 '+fmt(g.dx/(meta.render_shape[1]-1))+' 米。用“地质面”核对正演基准。</small></div>')
     }else if(meta.geometry!=='lidar'&&meta.center[0]>=5.95&&meta.center[0]<=10.5&&meta.center[1]>=45.8&&meta.center[1]<=47.82&&Math.max(g.dx,g.dy)<=1000){
      const next=assets.find(r=>!r.deleted_at&&r.manifest?.parent_asset===site.id)
      info.insertAdjacentHTML('afterbegin','<div class="surveyModel"><strong>普通高程 · '+meta.source_step_m+' 米</strong><small>已建立三维场景。可用实测裸地和地表替换粗高程，保留原测区。</small><button id="lidarBuild" class="primary">'+(next?'载入三维实景':'升级地面数据')+'</button></div>')
      $('lidarBuild').onclick=act(async el=>{
       el.textContent='载入实测几何…'
       try{
        const model=next||await request('terrain/relief',{id:site.id})
        if(active()&&seq===id)add(model)
       }finally{el.textContent='载入三维实景'}
      },'正在下载实测裸地和地表数据…')
     }
    }
    if(meta?.data_kind==='mesh')info.insertAdjacentHTML('afterbegin',pair('模型显示',meta.visual_key?'原始三维几何':'旧版仿真网格')+pair('仿真表面',meta.envelope?'最高包络 · 已封闭多层':'局部单值表面'))
    // Keep data-source and collision diagnostics available outside the scene.
    const details=document.createElement('details')
    details.setAttribute('data-terrain-audit','')
    details.innerHTML='<summary>测区数据与检查</summary><div data-scenery-record></div><div data-terrain-views></div>'
    for(const item of [...info.children]){
     details.append(item)
    }
    info.append(details)
    section(g)
    $('libType').textContent=(site.ready?'检查版本 '+site.ready.version+' · ':'')+readyLabel(site)
    layerInvalid=false
    $('layerView').hidden=false
    info.insertAdjacentHTML('afterbegin','<details id="layerPanel"><summary>岩层编辑 · 分层与磁性</summary><div id="layerFields"></div></details>')
    magneticError=''
    info.insertAdjacentHTML('afterbegin','<div id="magneticEditor"></div>')
    photoPanel(info,site)
    info.prepend(info.querySelector('.aerialLayer'))
    info.insertAdjacentHTML('afterbegin','<div class="fieldCard" id="libField"></div>')
    magneticEditor($('magneticEditor'),candidate,g,viewer,options.locked,error=>{magneticError=error;renderList();conflict()})
    plotField($('libField'),job,()=>conflict(true))
    $('layerView').onclick=()=>{if(picking)$('pickStart').click();$('layerPanel').open=true;viewer.mode('layers');right.scrollTop=$('layerPanel').getBoundingClientRect().top-right.getBoundingClientRect().top+right.scrollTop-10;if(innerWidth<721)$('jumpForm').click()}
    $('layerPanel').ontoggle=()=>{if($('layerPanel')?.open)viewer.mode('layers')}
    editLayers($('layerFields'),candidate,valid=>{
     layerInvalid=!valid
     if(valid)viewer.strata(candidate.geology)
     conflict()
    },boot.geology.layers,options.locked)
    details.insertAdjacentHTML('afterbegin','<div class="resolution" id="libResolution"></div>')
    fieldResolution($('libResolution'),candidate,options.locked,()=>conflict())
    summary.innerHTML=stats([['网格最低点',fmt(g.min)+' 米'],['网格最高点',fmt(g.max)+' 米'],['高差',fmt(g.max-g.min)+' 米']])
    addEvidence(summary,site,g,fine?()=>select(fine):null)
    if(picking)$('pickStart').click()
    await viewer.landscape(g,candidate,resource(assets,candidate.vehicle_asset),a.kind==='ores')
    viewer.contour(iso)
  }else if(code?.points){
    const pts=enu(code.points,a.output_frame,g,candidate.drone.terrain_tracking_clearance_m)
    const outside=pts.filter(p=>!Number.isFinite(g.ground(...p))||p[2]<g.ground(...p)).length
    info.innerHTML=pair('起点',pts[0].map(fmt).join(' / '))+pair('终点',pts.at(-1).map(fmt).join(' / '))+'<details><summary>原始航点</summary><pre>'+esc(code.points.map(p=>p.join(', ')).join('\n'))+'</pre></details>'
    summary.innerHTML=stats([['航点数',pts.length],['坐标系',a.output_frame],['越界或地下',outside]])
    viewer.paths({plan:true,track:false})
    await viewer.landscape(g,candidate,null,false,pts)
    if(outside)throw Error('航点有越界或低于地表的情况，请更换地形或航点。')
  }else{
    const args=Object.entries(a.arguments||{}).map(([k,v])=>pair(k,'← '+v)).join('')
    $('inspectText').innerHTML='<div id="routeSketch"></div><details class="interfaceMore"><summary>查看接口与参数'+(code?' / 源代码':'')+'</summary>'+args+(code?'<pre>'+esc(code.preview)+'</pre>':pair('算法标识',a.id)+pair('执行环境',a.id==='fc_ipp_concurrent'?'Webots':'运动学 / Webots')+pair('目标任务',a.id==='fixed_lawnmower'?'单机 / 多机分区':'航磁单机'))+'</details>'
    const refresh=analyzeRoute($('routeSketch'),()=>({id:a.id,draft:candidate}))
    if(a.id==='fixed_lawnmower'){
      const lines=candidate.survey_lines??boot.config.planner.y_lines_m.length
      $('routeSketch').insertAdjacentHTML('beforebegin',`<div class="surveyPlan">${input('lineCount','当前测区的测线数',lines)}<small>2–200 条 · 应用后用于实验</small></div>`)
      const n=$('lineCount')
      n.min=Math.max(candidate.aircraft_count||1,2);n.max=200;n.step=1
      n.oninput=()=>{
        candidate.survey_lines=n.valueAsNumber
        unsaved=!n.value||!n.checkValidity()
        conflict()
        if(unsaved)say('测线数需为 2 到 200 之间的整数，且不能少于机数')
        refresh()
      }
    }
    $('inspectText').scrollTop=0
    const modeText=a.builtin?(a.id==='fixed_lawnmower'?'固定测线':'在线规划'):(a.mode==='online'?'在线分段':'一次性航线')
    summary.innerHTML=stats([['规划方式',modeText],['来源',a.builtin?'平台内置':a.origin?.repo?'GitHub':'本地导入'],['版本',a.origin?.revision?.slice(0,9)||a.sha256?.slice(0,9)||'内置']])
    info.innerHTML=code?'<h3>已保存的适配器</h3>'+pair('来源',a.origin?.repo||'本地')+pair('输出坐标',a.output_frame)+pair('返回字段',a.output_key||'默认')+pair('算法参数',JSON.stringify(a.options||{})):''
  }
 }

 function geology(){
   root.innerHTML=`<details class="importDrawer"><summary>本地文件导入（NPZ / GeoTIFF / 磁体 JSON）</summary>
    <div class="libLine">${filePick('terrainFile','.npz,.tif,.tiff','导入地形')}${filePick('oreFile','.json','导入磁体')}<button id="oreDemo">磁体模板</button></div></details>`
   $('terrainFile').onchange=act(async el=>{const file=el.files[0];add(await request('survey/import',{ground:await fileData(file)}))})
   picker=mapPicker({root,add,fileData,say,active,onReturn(){if(active()&&candidate&&!loadingPreview)updateApply()},selected:()=>resource(assets,candidate?.terrain_asset)})
   $('oreDemo').onclick=()=>download({ore_bodies:[{shape:'ellipsoid',center_enu_m:[20,-10,-21],dimensions_m:[36,24,18],euler_deg:[0,0,25],susceptibility_si:0.12,remanent_magnetization_enu_am:[0,0,0]}]},'磁体模板.json')
   $('oreFile').onchange=act(async el=>{
     const f=el.files[0]
     if(f.size>1048576)throw Error('磁体文件最大 1 MB')
     const obj=JSON.parse(await f.text())
     add(await call('ores',{name:f.name,ores:obj.ore_bodies||obj.draft?.ore_bodies||obj}))
   })
 }
 function vehicle(asset,adopt=false){
  kit?.destroy()
  $('explodeKit').textContent='分解查看'
  const mission=structuredClone(candidate.drone)
  const parts=document.createElement('div')
  root.replaceChildren(parts)
  kit=hangar({root:parts,asset,assets,catalog:boot.parts,drone:candidate.drone,viewer:()=>viewer,active,
   change:()=>{unsaved=true;$('explodeKit').hidden=false;conflict()},error:say,
   exportFile:download,pick:act(async el=>add(await upload(el.files[0],'vehicle'))),
   commit:async obj=>{
    const edited=flightEdited||$('adoptFlight')?.checked
    const before=seq,saved=await upload(new File([JSON.stringify(obj)],obj.name+'.json'),'vehicle')
    if(active()&&before===seq)add(saved,edited)
   }})
  let flightEdited=false
  const source=asset.drone||asset.info?.drone
  const modeLabel=candidate.backend==='webots'?'Webots 物理飞行':'运动学飞行'
  root.insertAdjacentHTML('afterbegin','<div class="flightChoice"><b>本次任务 · '+modeLabel+'</b><small id="flightOrigin" role="status">沿用当前实验的起点、速度和净空。</small>'+
    (source?'<label><input type="checkbox" id="adoptFlight"> 同时载入机型的飞行设置</label><small>起点 '+source.initial_position_enu_m.map(fmt).join(' / ')+' 米　速度 '+fmt(source.tracking_speed_mps)+' 米/秒　净空 '+fmt(source.terrain_tracking_clearance_m)+' 米</small>':'')+'</div>')
  const choice=$('adoptFlight'),origin=$('flightOrigin')
  parts.oninput=e=>{
   if(!['velocity','agl','pos0','pos1','pos2'].includes(e.target.id))return
   flightEdited=true
   if(choice)choice.indeterminate=true
   origin.textContent='已手动修改飞行设置。保存机型后可一起应用，也可切回实验设置。'
  }
  if(!choice)return
  choice.onchange=()=>{
   flightEdited=false
   choice.indeterminate=false
   origin.textContent=choice.checked?'采用机型保存的起点、速度和净空。':'沿用当前实验的起点、速度和净空。'
   Object.assign(candidate.drone,structuredClone(choice.checked?source:mission))
   const d=candidate.drone
   if($('velocity'))$('velocity').value=fmt(d.tracking_speed_mps)
   if($('agl'))$('agl').value=fmt(d.terrain_tracking_clearance_m)
   d.initial_position_enu_m.forEach((v,i)=>{if($('pos'+i))$('pos'+i).value=fmt(v)})
   $('libStats').innerHTML=stats([['跟踪速度',d.tracking_speed_mps+' 米/秒'],['净空',d.terrain_tracking_clearance_m+' 米'],['旋翼跨度',asset.info?asset.info.rotor_span_m+' 米':'模型自带']])
   conflict()
  }
  if(adopt){choice.checked=true;choice.onchange()}
 }
 function algorithm(){
   root.innerHTML=`<div class="panelCard"><h3>在线检索规划器</h3>
    <div class="libLine"><input type="search" id="repoQuery" placeholder="算法名或 GitHub 仓库" aria-label="算法名或仓库"><button class="primary" id="findRepo">查找</button></div>
    <div class="libLine quickPick"><button>A*</button><button>Dijkstra</button><button>PythonRobotics</button><button>覆盖路径规划</button></div>
    <div id="candidates"></div><div id="files"></div><div id="adapter"></div></div>
    <div class="panelCard"><h3>本地算法与航点导入</h3>
    <div class="libLine">${filePick('pyFile','.py','上传 .py 算法')}${filePick('pointsFile','.csv,.json','导入航点 CSV / JSON')}</div>
    <div class="libLine"><select id="pointFrame" aria-label="航点坐标">${frames}</select><a class="ghostLink" href="python_planner_example.py" download>下载 Python 示例 ↘</a></div>
    <div class="libLine quickPick"><button data-local="fleet">多机观测共享</button><button data-local="astar">A* 地形路径</button><button data-local="dijkstra">Dijkstra 地形路径</button></div>
    <small class="hintLine">离线示例可直接查看源码。多机示例选择在线分段，地形路径需设置单机目标点。仅运行已审阅、可信任的 Python 文件。</small></div>`
   let scan=0
   const generation=version
   const valid=id=>root.isConnected&&mode===2&&id===scan&&generation===version&&!!$('adapter')
   const inspect=async(body,id,example=null)=>{
     say('正在分析入口、参数和导入依赖…')
     const stamp=seq,report=await call('source',body)
     if(!valid(id)||stamp!==seq)return
     seq++;loadingPreview=false;say('')
     for(const b of list.querySelectorAll('[data-resource]'))b.setAttribute('aria-pressed','false')
     adapter(report)
     if(example){
       const fleet=example==='fleet'
       const index=report.entries.findIndex(e=>e.entry_point===(fleet?'plan':example))
       if(index<0)throw Error('示例入口与文件不一致，请刷新后重试')
       $('plannerEntry').value=String(index)
       $('plannerEntry').onchange()
       $('pluginName').value=fleet?'多机观测共享':example==='astar'?'A* 地形路径':'Dijkstra 地形路径'
       $('plannerMode').value=fleet?'online':'route'
     }
     unsaved=true
     $('applyBench').disabled=true
     $('libName').textContent=report.origin.path
     $('libType').textContent='待注册';$('fitBench').hidden=true
     showCanvas(false)
     $('inspectText').innerHTML='<div id="routeSketch"></div><details><summary>检查源代码</summary><pre>'+esc(report.preview)+'</pre></details>'
     const redraw=analyzeRoute($('routeSketch'),()=>({...adapterPayload(report,false),draft:candidate||options.selection||options.draft||readBench()||fresh(boot)}))
     $('adapter').oninput=e=>{if(e.target.id!=='pluginName')redraw()}
     $('adapter').onchange=e=>{if(e.target.id!=='pluginName')redraw()}
     $('libStats').innerHTML=stats([['可能入口',report.entries.length],['导入模块',report.imports.length],['缺失依赖',report.missing.length]])
     $('assetInfo').replaceChildren()
     say('请确认入口、坐标和参数，保存适配器后应用。')
   }
   const selectRepo=async address=>{
     const id=++scan
     $('adapter').replaceChildren();$('files').replaceChildren()
     say('正在锁定仓库版本…')
     const stamp=seq,repo=await call('tree',{address})
     if(!valid(id)||seq!==stamp)return
     if(!repo.files.length)throw Error('没有可检查的独立 Python 文件。其他语言可导出航点后接入。')
     $('files').innerHTML=`<p>${esc(repo.repo)} · ${repo.revision.slice(0,10)} · 许可证 ${esc(repo.license==='NOASSERTION'?'需查看原仓库':repo.license)}${repo.truncated?' · 目录已截取，请用文件链接精确查找':''}</p>
      <div class="libLine"><select id="repoFile" aria-label="算法源文件">${repo.files.map(f=>opt(f,f)).join('')}</select><button id="inspectFile">识别入口</button></div>`
     const load=()=>{const path=$('repoFile').value;$('adapter').replaceChildren();return inspect({repo:repo.repo,revision:repo.revision,path,license:repo.license},++scan)}
     $('inspectFile').onclick=act(load)
     $('repoFile').onchange=act(load)
     await load()
   }
   $('findRepo').onclick=act(async()=>{
     const query=$('repoQuery').value.trim(),id=++scan
     $('candidates').replaceChildren();$('adapter').replaceChildren();$('files').replaceChildren()
     if(query.includes('/'))return selectRepo(query)
     const local=assets.filter(a=>a.kind==='planner'&&a.name.toLowerCase().includes(query.toLowerCase())&&query.length>1)
     if(local.length&&local.some(a=>a.name.toLowerCase()===query.toLowerCase())){
       select(local.find(a=>a.name.toLowerCase()===query.toLowerCase()))
       return
     }
     const {items,source,warning,fetched_at}=await call('search',{query})
     if(!valid(id))return
     if(source==='offline')throw Error((warning||'在线搜索不可用')+'。下方可直接打开离线示例。')
     if(!items.length)throw Error('没有找到匹配的公开仓库，可用英文关键词或粘贴网址')
     if(items.length===1&&source==='github')return selectRepo(items[0].address)
     say(source==='stale'||source==='cache'?((warning?warning+' · ':'')+'检索缓存 · '+new Date(fetched_at*1000).toLocaleString()):'')
     $('candidates').innerHTML=items.map((a,k)=>`<button data-repo="${k}"><b>${esc(a.name)}　${esc(a.language||'')} · ★ ${a.stars}</b><small>${esc(a.description)}</small></button>`).join('')
     for(const b of root.querySelectorAll('[data-repo]'))b.onclick=act(()=>selectRepo(items[+b.dataset.repo].address))
   },'正在查找公开仓库…')
   $('repoQuery').onkeydown=e=>{if(e.key==='Enter')$('findRepo').click()}
   for(const b of root.querySelectorAll('.quickPick button:not([data-local])'))b.onclick=()=>{$('repoQuery').value=b.textContent;$('findRepo').click()}
   for(const b of root.querySelectorAll('[data-local]'))b.onclick=act(async()=>{
     const id=++scan,key=b.dataset.local,fleet=key==='fleet'
     $('candidates').replaceChildren();$('files').replaceChildren();$('adapter').replaceChildren()
     const response=await fetch(fleet?'/api/v3/templates/fleet.py':'/terrain_route_example.py')
     if(!response.ok)throw Error('示例文件不可用')
     const file=new File([await response.blob()],fleet?'多机观测共享示例.py':'terrain_route_example.py')
     if(valid(id))await inspect(await fileData(file,1048576),id,key)
   })
   $('pyFile').onchange=act(async el=>{
     $('candidates').replaceChildren();$('files').replaceChildren();$('adapter').replaceChildren()
     await inspect(await fileData(el.files[0],1048576),++scan)
   })
   $('pointsFile').onchange=act(async el=>add(await call('waypoints',{...await fileData(el.files[0],1048576),output_frame:$('pointFrame').value})))
 }
 function adapterPayload(report,strict){
       const e=report.entries[Number($('plannerEntry')?.value||0)]
       if(!e)return {code:report.code}
       const needsGoal=!!$('goalE')
       const args=structuredClone(e.arguments)
       for(const box of root.querySelectorAll('[data-arg]')){
         if(strict&&!box.value)throw Error('请映射参数 '+box.dataset.arg)
         args[box.dataset.arg]=box.value
       }
       let options
       try{options=JSON.parse($('plannerOptions').value)}catch{throw Error('请填写有效的 JSON 参数')}
       if(!options||typeof options!=='object'||Array.isArray(options))throw Error('算法选项应为 JSON 对象')
       if(needsGoal)options.goal_m=[$('goalE').valueAsNumber,$('goalN').valueAsNumber]
       if(e.grid)options.resolution_m=$('spacing').valueAsNumber
       if($('columns').checked)options.return_xy_columns=true
       return {code:report.code,entry:e.name,name:$('pluginName').value,arguments:args,options,
          output_frame:$('frameType').value,mode:$('plannerMode').value,output_key:$('outputKey').value.trim()}
 }
 function adapter(report){
   const {entries,missing,origin}=report
   const url=origin.repo?'https://github.com/'+origin.repo+'/blob/'+origin.revision+'/'+origin.path.split('/').map(encodeURIComponent).join('/'):''
   $('adapter').innerHTML=`<details><summary>查看源码 · ${esc(origin.path)} · ${report.sha256.slice(0,10)}</summary>${url?`<a href="${esc(url)}" target="_blank" rel="noopener">查看固定版本 ↗</a>`:''}<pre>${esc(report.preview)}</pre></details>
   ${missing.length?`<p class="issue">当前环境未找到 ${esc(missing.join('、'))}。请提供独立文件或手动补齐依赖。</p>`:''}
   ${entries.length?`<div class="libLine"><select id="plannerEntry" aria-label="规划器入口">${entries.map((e,i)=>opt(String(i),e.name)).join('')}</select></div><div id="mapping"></div>`:'<p class="issue">未发现同步规划入口，请换一个文件或导入航点。</p>'}`
   if(!entries.length)return
   function show(){
     const e=entries[+$('plannerEntry').value]
     const needsGoal=Object.values(e.arguments||{}).some(x=>x.startsWith('goal'))
     const formatted=e.arguments===null?'完整请求对象':Object.entries(e.arguments).map(([k,v])=>k+' ← '+v).join('，')||'无需参数'
     $('mapping').innerHTML=`<p>${esc(e.protocol)} · ${esc(formatted)}</p>
     ${e.request_keys?.length?`<p>依据源码中的取值操作识别请求字段　${esc(e.request_keys.join('、'))}</p>`:''}
     ${e.suggested_key?`<p>从返回结构推断航点字段　${esc(e.suggested_key)}。请在参数与返回格式中核对。</p>`:''}
     ${e.issue?`<p class="issue">${esc(e.issue)}</p>`:''}
     <div class="libForm">${input('pluginName','算法名称',e.name,'text')}
      <label>输出坐标<select id="frameType" ${e.grid?'disabled':''}>${frames}</select></label>
      <label>规划方式<select id="plannerMode" ${e.grid?'disabled':''}><option value="route">一次性航线</option><option value="online">在线分段</option></select></label>
      ${e.unknown.map(k=>`<label>${esc(k)} 的输入<select data-arg="${esc(k)}"><option value="">请选择映射</option>${report.fields.map(f=>opt(f,f)).join('')}</select></label>`).join('')}
      ${needsGoal?input('goalE','目标东向（米）',0)+input('goalN','目标北向（米）',0):''}
      ${e.grid?input('spacing','网格边长（米）',5):''}</div>
      ${e.grid?'<p>二维网格仅将测区边界设为障碍，沿地表按净空补高。请确认目标在范围内。</p>':''}
      <details><summary>参数与返回格式</summary><p>自定义 options 用 JSON 表示。目标参数也可填写 {"goal_m":[0,0]}。</p><input id="plannerOptions" aria-label="算法选项" value="{}"><input id="outputKey" value="${esc(e.suggested_key||'')}" placeholder="可选路径字段，如 path.points"><label><input type="checkbox" id="columns"> 返回两列坐标数组</label></details>
      <div class="libLine"><button class="primary" id="registerEntry" ${e.issue||missing.length?'disabled':''}>保存适配器</button><span id="registered"></span></div>`
     $('registerEntry').onclick=act(async()=>{
       const result=await call('register',adapterPayload(report,true))
       if(!active()||!$('registered'))return
       $('registered').textContent='已注册'
       add(result)
     })
   }
   $('plannerEntry').onchange=show;show()
 }

 Promise.all([resources(),fetch('mission/parts.json').then(r=>r.json())]).then(([data,parts])=>{
  data.parts=parts
  if(!active())return
  boot=data;assets=data.assets
  showVariants=mode===0&&assets.filter(a=>a.kind==='terrain'&&!a.deleted_at).length<=6
  const b=options.selection||options.draft||readBench()||fresh(boot)
  if(mode===0)geology()
  if(algo)algorithm()
  const id=[b.terrain_asset,b.vehicle_asset,b.planner][mode]
  const preferred=resource(assets,mode===0&&options.suggested||id)
  delete options.suggested
  // Keep replacements visible even when an old draft points into the recycle bin.
  if(preferred?.deleted_at&&!algo)trash=!assets.some(a=>type(a)===mode&&!a.deleted_at)
  select(preferred||assets.find(a=>a.kind===['terrain','vehicle','planner'][mode]&&!a.deleted_at)||preferred)
 }).catch(e=>{
   if(!active())return
   say('读取资源失败 · '+e.message)
   const retry=document.createElement('button')
   retry.textContent='重新读取资源'
   retry.onclick=()=>library(dialog,mode,options)
   root.replaceChildren(retry)
 })
}

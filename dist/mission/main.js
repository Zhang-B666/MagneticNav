import {sourceText} from './i18n/ui.js'
import {build} from './view.js'
import {icon,hues,spark,bindLayers} from './hud.js'
import {selected,limit,linkState,defaults,unpack,lanes} from './scenario.js'
import {api,records,active,owner,uid,frameData,product,scopeName,provenance,esc,status,diffLabels} from './archive.js'
import {setupEditor} from './edit.js'
import {initMode,modeReady,modePath,switchMode,loadProblem,experimentMenu} from './modeSwitch.js'
import {tools} from './dialogs.js'
import {fieldPlot,errorPlot,metric,plotTime} from './plots.js'
const $=k=>document.getElementById(k),all=k=>[...document.querySelectorAll(k)]
const time=t=>[Math.floor(t/60),Math.floor(t%60)].map(x=>String(x).padStart(2,'0')).join(':')
const nowName=c=>(c.mode==='team'?'三机航测':'单机航测')+' '+new Date().toLocaleTimeString('zh-CN',{hour12:false})
const s={product,kind:'draft',t:0,tab:'monitor',mode:'over',slot:0,scope:-1,which:1,layers:{},dirty:true,epoch:0,frames:[],clean:false}
let worker,view,editor,last=0,toastTimer,layout='',prevUI='',prevPlot=''
const frontier=()=>Math.max(0,s.frames.length-1)
const total=()=>s.kind==='replay'?frontier():limit(s.config)
const editable=()=>s.kind==='draft'&&!s.pending
function toast(text){
 clearTimeout(toastTimer);$('toast').textContent=text;$('toast').hidden=false
 toastTimer=setTimeout(()=>$('toast').hidden=true,4500)
}
function fail(e){
 console.error(e);s.running=false;$('load').hidden=false
 loadProblem('载入失败 · '+(e.message||e))
 modeReady(false)
}
function dialog(title,body,wide=false){
 if(s.running&&s.kind==='replay')pause()
 $('dialog').classList.toggle('wide',wide)
 $('dialog').querySelector('h2').textContent=title
 $('content').innerHTML=body
 if(!$('dialog').open)$('dialog').showModal()
}
function panel(toggle){
 document.body.classList.toggle('showPanel',toggle)
 $('toggleSide').innerHTML=toggle?'收起':icon('field')+'监测'
 s.dirty=true
}
function tab(key){
 s.tab=key;s.editing=key==='geology'
 for(const el of all('[data-tab]')){
   const on=el.dataset.tab===key
   el.classList.toggle('on',on);$(el.dataset.tab).hidden=!on
 }
 if(s.editing){editor.geology();choose('ore')}
 if(key==='settings')editor.settings()
 s.dirty=true
}
function choose(mode){
 const keep=['ore','over'].includes(mode)&&['ore','over'].includes(s.mode)
 s.mode=mode;if(!keep)view.reset();$('large').hidden=true;s.dirty=true
 for(const el of all('[data-view]')){
   el.classList.toggle('on',el.dataset.view===mode)
   el.setAttribute('aria-pressed',el.dataset.view===mode)
 }
}
function prepareControls(){
 const ids=selected(s.config),solo=ids.length===1
 if(!ids.includes(s.which))s.which=ids[0]
 if(s.scope>=0&&!ids.includes(s.scope))s.scope=-1
 for(const el of all('[data-mode]')){
   el.classList.toggle('on',el.dataset.mode===s.config.mode)
   el.setAttribute('aria-pressed',el.dataset.mode===s.config.mode)
 }
 $('airTitle').textContent=solo?'飞行状态':'机群状态'
 $('ships').innerHTML=ids.map(i=>'<button class="ship" data-ship="'+i+'" style="--ship:'+hues[i]+'" title="跟飞 · '+lanes[i]+'"><i></i><strong>UAV 0'+(i+1)+' · '+lanes[i]+'</strong><canvas width="200" height="72"></canvas><output></output></button>').join('')
 for(const b of all('[data-ship]'))b.onclick=()=>{s.which=+b.dataset.ship;choose('chase');panel(false)}
 $('scope').innerHTML='<option value="-1">任务估计图</option>'+
   (solo?'':ids.map(i=>'<option value="'+i+'">0'+(i+1)+' 机载图</option>').join(''))+'<option value="-2">模拟参考场</option>'
 $('scope').value=s.scope
 $('series').innerHTML='<option value="-1">已匹配平均</option>'+s.config.ores.map((o,i)=>o.gain?'<option value="'+i+'">矿体 M'+(i+1)+'</option>':'').join('')
 $('ticks').innerHTML=Array.from({length:6},(_,i)=>'<span>'+time(Math.round(total()*i/5))+'</span>').join('')
 $('seek').max=total()
 $('waves').disabled=solo||!s.config.radio
 prevUI=prevPlot=''
}
function addFrames(frames){
 for(const raw of frames){
   if(raw.t!==s.frames.length)throw Error('存档时间不连续，请重新加载')
   const f=frameData(raw)
   s.frames.push(f)
   for(const p of f.planes){
     if(f.t<=120)s.signals[p.i][f.t]=p.probes
     if(f.t===0){
       const pose=p.pose.slice();pose[2]-=s.config.height-15;s.tracks[p.i][0]=pose
     }else if(f.t<=120)s.tracks[p.i].splice(f.t*10-9,10,...p.steps)
   }
 }
}
function configure(log=null){
 worker?.terminate()
 s.epoch++;s.ready=false;s.reference=null
 s.tracks=s.site.tracks.map(a=>a.slice())
 s.frames=[];s.signals=[[],[],[]]
 s.t=0;s.running=false;s.map=null;s.dirty=true
 if(log)addFrames(log.frames)
 prepareControls()
 if(log?.source==='quick'){
   if(log.reference)s.reference=unpack(log.reference)
   s.ready=true
   return
 }
 // The browser computes draft previews and legacy derived maps only.
 worker=new Worker('mission/compute.js',{type:'module'})
 worker.onerror=fail
 const {centres,grid,noise,bodies,moment,z,events}=s.site
 worker.onmessage=({data:r})=>{
   if(r.epoch!==s.epoch)return
   if(r.type==='ready'){
     s.reference=r.reference;s.ready=true
     if(!log)worker.postMessage({type:'advance',epoch:s.epoch,to:0})
   }else if(r.type==='frame'){
     s.frames.push(r.frame)
     for(const p of r.frame.planes)s.signals[p.i].push(p.probes)
   }else if(r.type==='rebuilt'){
     Object.assign(s.frames[r.t],{maps:r.maps,inputs:r.inputs})
   }
   s.dirty=true
 }
 worker.postMessage({type:'init',epoch:s.epoch,config:s.config,site:{centres,grid,noise,bodies,moment,z,events,tracks:s.tracks},history:log?s.signals:null,last:log?.last})
}
function pause(){s.running=false;s.dirty=true}
function seek(t){
 pause()
 if(s.kind==='live')s.follow=false
 s.t=Math.max(0,Math.min(frontier(),t));s.dirty=true
}
function draft(c=defaults(s.site),name=nowName(c),parent=null){
 queueNote(null)
 $('toast').hidden=true
 Object.assign(s,{kind:'draft',archive:null,replayID:null,scope:-1,slot:0,name,config:c,parent,source:null,manifest:null,follow:false,disconnected:false})
 modePath('/?quick=1')
 configure();tab('monitor');choose('over')
}
function copy(){
 if(s.kind==='live'){toast('请先结束并归档本次飞行');return}
 draft(structuredClone(s.config),(s.name+' 副本').slice(0,70),s.replayID)
 tab('settings');panel(true)
}
function changeMode(mode){
 if(s.config.mode===mode)return
 if(!editable()){toast('当前记录已锁定，请先复制或新建实验');return}
 if(s.name.match(/^(三机航测|单机航测) [0-9][0-9]:/))s.name=nowName({mode})
 s.config.mode=mode;s.scope=-1;configure()
 if(s.tab==='settings')editor.settings()
 if(s.tab==='geology')editor.geology()
}
function remember(){
 if(!s.config)return
 if(s.kind==='draft'){
   localStorage.setItem('aeromag.quick.draft',JSON.stringify({config:s.config,name:s.name,parent:s.parent}))
 }else if(s.kind==='replay'||s.kind==='live'){
   const id=s.archive?.id||s.replayID
   if(id)sessionStorage.setItem('view.'+id,JSON.stringify({scope:s.scope,t:s.t,follow:s.follow}))
 }
}
// Show the queue as returned by the same local scheduler. Never auto-resume
// another session just because the user opens a demo or goes back.
function queueNote(a){
 const note=$('queueNote')
 if(!note)return
 const rank=a?.queue_position
 note.hidden=!['queued','paused'].includes(a?.state)
 note.textContent=note.hidden?'':a.state==='paused'?'已暂停 · 已让出计算名额，继续时按顺序排队':
   (a.last>=0?'等待继续':'等待计算')+(rank?' · 排队第 '+rank+' 位':'')
}
function openRecord(log){
 if($('dialog').open)$('dialog').close()
 const live=active(log)
 if(!live&&!log.frames.length)throw Error(log.error||'没有可用帧')
 const {frames,reference,...meta}=log
 Object.assign(s,{kind:live?'live':'replay',archive:live?meta:null,replayID:log.id,config:log.config,
   name:log.name,scope:-1,parent:log.parent,manifest:log.manifest,source:log.source,follow:live,disconnected:false,recordState:log.state})
 configure(log);tab('monitor');choose('over');panel(false);queueNote(s.archive)
 s.t=live?frontier():0
 if(live){
   $('speed').value=log.rate+'×'
   setTimeout(()=>poll(meta),100)
 }
 modePath('/?log='+log.id)
 $('toast').hidden=true
 if(log.error)toast(log.error)
 if(live)$('load').hidden=true
}
async function poll(a){
 if(s.archive!==a)return
 if(document.body.hasAttribute('data-covered')){
   window.addEventListener('modevisibility',()=>poll(a),{once:true})
   return
 }
 try{
   const {frames,reference,...meta}=await api('read',{id:a.id,owner,after:s.frames.length-1})
   if(s.archive!==a)return
   const oldState=a.state,wasControl=a.control
   Object.assign(a,meta);queueNote(a)
   if(reference)s.reference=unpack(reference)
   addFrames(frames)
   if(s.follow&&(!active(a)||a.state==='paused'||a.state==='queued'||document.hidden))s.t=frontier()
   if(!a.control||wasControl!==a.control)$('speed').value=a.rate+'×'
   if(wasControl&&!a.control)toast('另一窗口已接管，本窗口只读')
   if(s.disconnected||oldState!==a.state||wasControl!==a.control||frames.length)s.dirty=true
   s.disconnected=false
   if(!active(a)){
     s.kind='replay';s.recordState=a.state;s.archive=null;s.running=false
     modePath('/?log='+a.id)
     prepareControls()
     if(s.tab!=='monitor')tab(s.tab)
     toast((status[a.state]||a.state)+' · '+(a.error||'已存至 '+time(frontier())))
     if(!s.frames.length){draft();toast(a.error||'任务已取消，未产生记录')}
     return
   }
 }catch(e){
   if(s.archive!==a)return
   if(!s.disconnected)toast('连接中断，保留最后画面 · '+e.message)
   s.disconnected=true;s.dirty=true
 }
 if(s.archive===a)setTimeout(()=>poll(a),s.disconnected?1800:document.hidden?1200:a.state==='running'?Math.min(600,Math.max(150,500/a.rate)):550)
}
async function command(action){
 if(!s.archive||s.pending)return
 s.pending=true;s.dirty=true
 const body={id:s.archive.id,owner,request:uid(),action,rate:parseFloat($('speed').value)}
 try{
   await api('commands',body)
   if(action==='claim')toast('已请求接管')
   if(action==='resume')s.follow=true
 }catch(e){toast(e.message)}
 finally{s.pending=false;s.dirty=true}
}
async function begin(){
 if(!s.name.trim()){tab('settings');panel(true);toast('请先填写实验名称');return}
 if($('warning')?.textContent&&s.tab==='geology'){toast('请先修正矿体参数');return}
 s.pending=true;s.dirty=true
 const body={config:structuredClone(s.config),name:s.name,owner,request:uid(),parent:s.parent,rate:parseFloat($('speed').value)}
 try{
   const report=await api('preflight',body)
   body.check=report.check
   const c=body.config
   dialog('确认实验条件','<h3 translate="no">'+esc(body.name)+'</h3>'+
     '<div class="data">飞行方式 <b>'+report.count+' 机 · 固定测线 · '+c.height+' 米</b></div>'+
     '<div class="data">磁场 <b>相对垂向异常 · '+c.ores.filter(o=>o.gain).length+' 个模拟矿体</b></div>'+
     '<div class="data">采集 <b>每秒四探头一组 · 120 秒</b></div>'+
     '<div class="data">通信 <b>'+(report.end===132?'事件交换 · 另有 12 秒中继':'无机间通信')+'</b></div>'+
     '<p>测区与噪声版本 '+report.manifest.files['site.json'].slice(0,10)+' · 原始图值约 '+(report.size/1e6).toFixed(1)+' MB · 可用 '+Math.floor(report.free/1e6)+' MB</p>'+
     (s.parent?'<p>与原实验相比　'+esc(diffLabels(report.changes)||'配置相同')+'</p>':'')+
     '<p>开始后由本机服务计算，关页继续。回看不会暂停计算。</p><p id="launchError"></p>'+
     '<div class="actions"><button id="revise">返回修改</button><button id="launch" class="primary">开始实验</button></div>')
   $('revise').onclick=()=>{$('dialog').close();tab('settings');panel(true)}
   $('launch').onclick=async()=>{
     if(s.pending)return
     s.pending=true;s.dirty=true
     $('launch').disabled=$('revise').disabled=$('close').disabled=true
     try{
       remember()
       const {id}=await api('runs',body)
       openRecord(await api('read',{id,owner}))
     }catch(e){
       if($('launchError'))$('launchError').textContent=e.message
       if($('launch'))$('launch').disabled=$('revise').disabled=false
     }finally{$('close').disabled=false;s.pending=false;s.dirty=true}
   }
 }catch(e){toast('无法开始 · '+e.message)}
 finally{s.pending=false;s.dirty=true}
}
async function play(){
 if(s.pending)return
 if(s.kind==='live'&&!s.archive.control)return toast('只读窗口，请先接管')
 if(s.kind==='live'){
  if(!['running','paused'].includes(s.archive.state))return
  return command(s.archive.state==='paused'?'resume':'pause')
 }
 if(!s.frames.length)return
 if(s.running){pause();return}
 if(s.kind==='draft')return begin()
 if(s.t>=total())s.t=0
 last=performance.now();s.cursor=s.t;s.running=true;s.dirty=true
}

function setClean(on){
 s.clean=on;document.body.classList.toggle('clean',on);$('exit').hidden=!on;s.dirty=true
}
function setup(){
 for(const el of all('[data-icon]')){
   el.insertAdjacentHTML('afterbegin',icon(el.dataset.icon))
   if(el.dataset.view||el.closest('header'))el.title=sourceText(el)
   if(el.title)el.setAttribute('aria-label',el.title)
 }
 for(const el of all('[data-tab]'))el.onclick=()=>tab(el.dataset.tab)
 for(const el of all('[data-view]'))el.onclick=()=>choose(el.dataset.view)
 for(const el of all('[data-mode]'))el.onclick=()=>changeMode(el.dataset.mode)
 bindLayers(layers=>{s.layers=layers;s.dirty=true;prevUI=''})
 $('scope').onchange=e=>{s.scope=+e.target.value;s.dirty=true}
 $('series').onchange=()=>s.dirty=true
 $('toggleSide').onclick=()=>panel(!document.body.classList.contains('showPanel'))
 $('clean').onclick=()=>setClean(true);$('exit').onclick=()=>setClean(false)
 $('plus').onclick=()=>view.zoom(1.2);$('minus').onclick=()=>view.zoom(1/1.2)
 $('reset').onclick=view.reset
 $('close').onclick=()=>$('dialog').close()
 $('dialog').onclose=()=>{$('dialog').disposePreview?.();delete $('dialog').disposePreview;$('content').replaceChildren()}
 $('dialog').oncancel=e=>{if(s.pending)e.preventDefault()}
 $('dialog').onclick=e=>{if(!s.pending&&e.target===$('dialog'))$('dialog').close()}
 $('customMode').onclick=()=>{
  if(s.pending)return
  remember();pause();switchMode('bench')
 }
 document.querySelector('.brand').onclick=e=>{e.preventDefault();$('customMode').click()}
 window.addEventListener('openquick',event=>{
  if(s.kind==='live'&&s.archive.state!=='paused'&&s.archive.id!==event.detail.id)return toast('示例任务正在运行，请先结束或另页查看记录')
  try{remember();openRecord(event.detail)}catch(e){toast(e.message)}
 })
 window.addEventListener('modevisibility',()=>{last=performance.now();s.dirty=true})
 window.addEventListener('aeromaglanguage',()=>{prevPlot=prevUI='';s.dirty=true})
 $('experiments').onclick=()=>{
   remember()
   experimentMenu(dialog,'quick',()=>$('customMode').click(),()=>{tab(s.kind==='draft'?'settings':'monitor');panel(true)})
 }
 $('logs').onclick=()=>{remember();records(dialog,openRecord,toast,s)}
 $('takeover').onclick=()=>command('claim')
 $('speed').onchange=()=>{if(s.kind==='live')command('rate')}
 window.addEventListener('pagehide',remember)
 document.addEventListener('visibilitychange',()=>{
  last=performance.now()
  if(!document.hidden&&s.follow&&s.kind==='live'){s.t=frontier();s.dirty=true}
 })
 $('fresh').onclick=async()=>{
   if(s.kind==='live'&&s.archive.state!=='paused')return
   try{
    const {newExperiment,resources,readBench}=await import('./resources.js')
    newExperiment(dialog,await resources(),readBench(),presetNew)
   }catch(e){toast(e.message)}
 }
 function presetNew(){
   if(s.kind==='live'&&s.archive.state!=='paused')return
   const saved=localStorage.getItem('aeromag.quick.draft')
   if(saved&&s.kind==='replay'){
     dialog('仿真实验','<p>可恢复之前的草稿，或从默认测线重新开始。</p><div class="actions"><button id="empty">新建空白实验</button><button id="restoreDraft" class="primary">恢复草稿</button></div>')
     $('restoreDraft').onclick=()=>{
       const d=JSON.parse(saved)
       $('dialog').close();draft(d.config,d.name,d.parent);tab('settings');panel(true)
     }
     $('empty').onclick=()=>{$('dialog').close();draft();tab('settings');panel(true)}
     return
   }
   const c=defaults(s.site);c.mode=s.config.mode
   draft(c);tab('settings');panel(true)
 }
 $('start').onclick=play
 $('stop').onclick=()=>{
   const waiting=s.archive?.state==='queued',a=s.archive
   const desc=s.frames.length?'已保存到 '+time(frontier())+'，结束后可从实验记录回放。':'还没有采集数据，将保留取消记录。'
   dialog(waiting?'取消排队？':'结束本次飞行？','<p><span translate="no">'+esc(s.name)+'</span> · '+desc+'</p><div class="actions"><button id="cancel">继续查看</button><button class="primary" id="confirm">'+(waiting?'取消排队':'结束并归档')+'</button></div>')
   $('cancel').onclick=()=>$('dialog').close()
   $('confirm').onclick=()=>{
     $('dialog').close()
     if(a!==s.archive||!a)return
     if(waiting&&a.state!=='queued')return toast('已轮到本次实验，请确认是否结束飞行')
     command('stop')
   }
 }
 $('saveStatus').onclick=()=>{
   if(s.kind==='replay')copy()
   else if(s.kind==='live'){s.follow=true;s.t=frontier();s.dirty=true}
   else{tab('settings');panel(true)}
 }
 $('back').onclick=()=>seek(0)
 $('seek').oninput=e=>seek(+e.target.value)
 const chart=$('chart')
 chart.onpointerdown=e=>{chart.setPointerCapture(e.pointerId);seek(plotTime(chart,e,s))}
 chart.onpointermove=e=>{
   const t=plotTime(chart,e,s),v=metric(product(s,s.frames[t])?.score,+$('series').value)
   chart.title=time(t)+' · '+(v==null?'无匹配':v.toFixed(2)+' m')
   if(chart.hasPointerCapture(e.pointerId))seek(t)
 }
 window.addEventListener('keydown',e=>{
   if($('dialog').open)return
   if(e.key==='Escape'){$('large').hidden=true;setClean(false);panel(false)}
   if(e.target.matches('input,select,a')&&!s.clean)return
   if(e.code==='Space'&&(s.clean||!e.target.matches('button'))){e.preventDefault();play()}
   if(e.key==='ArrowRight'||e.key==='ArrowLeft')seek(Math.floor(s.t)+(e.key==='ArrowRight'?1:-1))
 })
 let saveTimer
 document.addEventListener('change',()=>{if($('dialog').open)return;clearTimeout(saveTimer);saveTimer=setTimeout(remember,250)})
 document.addEventListener('input',()=>{if($('dialog').open)return;clearTimeout(saveTimer);saveTimer=setTimeout(remember,250)})
 s.persist=remember;tools(s,dialog,toast)
}
function ui(f,t){
 const live=s.kind==='live',ready=s.kind==='draft',ids=selected(s.config)
 const a=s.archive,can=!!a?.control&&!s.disconnected
 const key=[s.kind,s.running,s.pending,!!f,s.t>=total(),s.name,s.tab,s.mode,a?.state,can,s.follow,s.disconnected].join('/')
 if(prevUI!==key){
   prevUI=key
   const paused=a?.state==='paused',waiting=a?.state==='queued'
   $('stop').textContent=waiting?'取消排队':'结束'
   $('stop').title=waiting?'退出队列并归档':'结束并归档'
   $('start').innerHTML=icon((live?!paused&&!waiting:s.running)?'pause':'play')+(live?(waiting?'排队中':paused?'继续实验':'暂停实验'):s.running?'暂停回放':ready?'检查并开始':s.t>=total()?'重新播放':'播放记录')
   $('customMode').disabled=!!s.pending;$('experiments').disabled=!!s.pending;$('more').disabled=!!s.pending
   $('start').disabled=!!s.pending||(live?(!can||!['running','paused'].includes(a.state)):!f||(!ready&&!total()))
   $('drawer').inert=!!s.pending
   $('stop').hidden=!live;$('stop').disabled=s.pending||!can||a?.state==='stopping'
   $('takeover').hidden=!live||a?.control||s.disconnected
   $('speed').disabled=live&&!can
   $('speed').title=live?'服务端运行速度':ready?'计划运行速度':'回放速度'
   $('fresh').disabled=(live&&!paused)||s.pending;$('logs').disabled=!!s.pending
   $('logs').title=live?'另页查看，不暂停计算':'查看实验记录'
   $('title').textContent=s.name
   $('title').title=s.replayID||s.name
   $('state').textContent='相对垂向异常 · '+(ready?'草稿预览':live?(s.disconnected?'断线重连中':(a.control?'':'只读 · ')+(s.follow?'':'回看 · ')+status[a.state]):(status[s.recordState]||'存档')+' · 回放')
   $('note').textContent=s.mode==='ore'?'模拟矿体 · 地形透视':s.mode==='map'?'曲面高度表示相对磁异常':s.mode==='chase'?'四探头阵列':[s.layers.plan&&'虚线为规划航线',s.layers.paths&&'实线为已飞航迹'].filter(Boolean).join(' · ')
   $('seek').disabled=$('back').disabled=ready||!f
 }
 const ti=time(s.t)
 $('time').textContent=ti+' / '+time(total())
 $('seek').value=s.t;$('seek').style.setProperty('--done',100*s.t/(total()||1)+'%')
 $('seek').style.setProperty('--recorded',100*frontier()/(total()||1)+'%')
 $('saveStatus').hidden=ready
 $('saveStatus').textContent=!live?'复制并修改':(s.follow?'已存 ':'返回最新 ')+time(frontier())
 $('download').disabled=!f||!s.map||!!s.pending
 $('inputs').disabled=!f||!s.map||s.scope===-2
 $('scoring').hidden=s.scope===-2
 $('results').disabled=!s.map?.score
 const ship=f?.planes.find(p=>p.i===s.which)
 $('probe').hidden=s.mode!=='chase'||!ship
 if(!$('probe').hidden)$('probe').innerHTML='<strong>UAV 0'+(s.which+1)+'<small>相对强度</small></strong>'+ship.probes.map((v,i)=>'<div>'+['原点','纵向 +X','横向 +Y','垂向 +Z'][i]+'<output>'+v.toFixed(4)+'</output></div>').join('')
 if(!$('large').hidden){
   $('largeInfo').textContent=sourceText($('scope').selectedOptions[0])+' · '+ti
   fieldPlot($('detailMap'),s)
 }
 if(s.tab==='geology'){fieldPlot($('pick'),s,true);return}
 if(s.tab!=='monitor')return
 const {active,synced}=s.exchange
 $('radioState').textContent=ids.length===1?lanes[ids[0]]:!s.config.radio?'独立采样':synced?'全机同步':active?'0'+(active.left+1)+' ⇄ 0'+(active.right+1)+' 传输中':'等待交换'
 $('scope').options[0].textContent=ids.length===1?'单机估计图':synced?'全机融合图':'分区拼图'
 $('mapInfo').textContent=s.scope===-2?'模拟参考 · 不参与评分':!s.map?'正在载入':ti+' · '+s.map.peaks.length+' 峰'
 const own=Math.min(t,120)+1
 const count=f?.inputs?.[s.scope]?.length??s.exchange.stores[s.scope]?.length
 $('inputs').textContent=s.scope===-2?'模拟真值 · 未参与建图':!s.map?'等待当前图层':provenance(s)+' · '+(s.scope<0?'采集 '+(own*ids.length)+' 组':'自采 '+own+' + 外来 '+(count-own)+' 组')+'　来源 ↗'
 fieldPlot($('field'),s)
 const series=+$('series').value
 const score=s.map?.score,err=metric(score,series)
 $('error').textContent=err==null?'—':err.toFixed(2)+' m'
 $('coverage').textContent=score?(score.sources?'配对 '+score.count+' / '+score.sources:'无启用矿体'):'暂无评分'
 errorPlot($('chart'),s,series)
 const plotKey=[s.epoch,t,s.which,!!f,innerWidth,s.tab].join('/')
 if(prevPlot!==plotKey){
   prevPlot=plotKey
   for(const el of all('.ship')){
     const i=+el.dataset.ship,p=f?.planes.find(a=>a.i===i)
     el.classList.toggle('active',s.which===i)
     el.querySelector('output').textContent=p?p.distance.toFixed(1)+' m':'—'
     if(p)spark(el.querySelector('canvas'),s.signals[i],Math.min(120,t),i)
   }
   const sum=f?.planes.reduce((a,b)=>a+b.distance,0)||0
   $('flightStats').innerHTML='<span><b>'+time(Math.min(t,120))+'</b>飞行用时</span><span><b>'+sum.toFixed(1)+' m</b>累计航程</span><span><b>'+(f?(Math.min(t,120)+1)*ids.length:0)+'</b>总采集组数</span>'
 }
}
let lastPanel=0
function frame(now){
 if(document.body.hasAttribute('data-covered')){
  window.addEventListener('modevisibility',()=>requestAnimationFrame(frame),{once:true})
  return
 }
 const refresh=s.dirty,previous=Math.floor(s.t)
 const dt=Math.max(0,Math.min(.35,(now-last)/1000))
 if(!document.hidden&&s.kind==='live'&&s.follow&&s.t<frontier()){
   // Keep a small reserve for uneven polling. A late packet should not
   // multiply playback speed by the number of seconds in that packet.
   const gap=frontier()-s.t,rate=s.archive.rate
   const correction=Math.max(-.12,Math.min(.25,(gap-.65-rate*.12)*.16))
   s.t=Math.min(frontier(),s.t+dt*rate*(1+correction))
   s.dirty=true
 }
 if(s.running&&s.kind==='replay'&&!document.hidden&&!s.pending){
   s.cursor=Math.min(total(),s.cursor+dt*parseFloat($('speed').value))
   s.t=s.cursor
   if(s.t>=total())pause()
   s.dirty=true
 }
 last=now
 const k=JSON.stringify([innerWidth,innerHeight,view.controls])
 if(s.dirty||layout!==k){
   const panel=refresh||layout!==k||now-lastPanel>=80||previous!==Math.floor(s.t)||s.t>=frontier()
   layout=k;s.dirty=false
   const t=Math.floor(s.t),f=s.frames[t]
   s.exchange=linkState(s.site,s.config,s.t)
   s.map=product(s,f)
   // Maps and the telemetry DOM rarely change between samples. Keep the
   // aircraft, camera and 3D trails on the display's animation clock.
   if(panel){ui(f,t);lastPanel=now}
   view.draw(s)
   if(f)$('load').hidden=true
 }
 requestAnimationFrame(frame)
}
async function start(){
 const query=new URLSearchParams(location.search)
 if(query.has('bench')||!['log','quick','clean','mode'].some(k=>query.has(k))){
   if(!initMode('bench'))return
   const {bench}=await import('./bench.js')
   const ready=await bench(dialog,toast)
   modeReady(ready!==false)
   return
 }
 if(!initMode('quick'))return
 const get=async n=>(await fetch('mission/'+n+'.json')).json()
 const [raw,shape,flux]=await Promise.all(['site','ore_mesh','flux'].map(get))
 s.site={...raw,shape,flux}
 view=await build(s.site,$('gl'),$('hud'),msg=>$('status').textContent=msg)
 editor=setupEditor(s,{configure,notify:toast,showTab:tab,copy,mode:changeMode})
 setup()
 const params=new URLSearchParams(location.search)
 let id=params.get('log')
 if(!id&&query.has('quick')){
   try{
     const tasks=(await api('catalog')).items.filter(x=>x.source==='quick'&&active(x))
     id=(tasks.find(x=>['running','preparing'].includes(x.state))||tasks.find(x=>x.queue_position===1)||tasks[0])?.id
   }catch{}
 }
 if(id){
   try{
     const log=await api('read',{id,owner})
     openRecord(log)
     const remembered=JSON.parse(sessionStorage.getItem('view.'+id)||'null')
     if(remembered){
       if([...$('scope').options].some(o=>+o.value===remembered.scope)){
         s.scope=remembered.scope;$('scope').value=s.scope
       }
       if(!remembered.follow&&Number.isFinite(remembered.t))seek(remembered.t)
     }
   }catch(e){
     s.kind='unavailable'
     loadProblem('无法打开示例记录 · '+e.message)
     modeReady(false)
     return
   }
 }else{
   try{
     const saved=JSON.parse(localStorage.getItem('aeromag.quick.draft')||'null')
     if(saved?.config?.version===1&&saved.config.site==='FATDOM-DB_2024-0008')draft(saved.config,saved.name,saved.parent)
     else draft()
   }catch{draft()}
 }
 if(['ore','over','chase','map'].includes(params.get('mode')))choose(params.get('mode'))
 if(params.get('clean')==='1')setClean(true)
 requestAnimationFrame(frame)
 modeReady()
}
start().catch(fail)

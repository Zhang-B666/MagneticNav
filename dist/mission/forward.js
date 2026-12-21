import {request} from './resources.js'
import {esc} from './archive.js'
import {paintGrid,legend} from './fieldPaint.js'

// One computation per scientific field, shared by the resource panel and bench.
// A changed draft is revalidated before displaying any result from an older draft.
const live=new Map()
function calculation(key,draft){
 if(live.has(key))return live.get(key)
 const token=crypto.randomUUID(),since=performance.now(),controller=new AbortController()
 const task={token,key,readers:new Set(),progress:'正在准备计算…',data:null,error:''}
 live.set(key,task)
 const emit=()=>{for(const cb of task.readers)cb(task)}
 let busy=false
 const poll=setInterval(async()=>{
  if(busy)return
  busy=true
  try{
   const p=await request('forward/progress',{job:token})
   if(!p.active||!live.has(key))return
   const elapsed=Math.floor((performance.now()-since)/1000)
   task.progress=p.stage+(p.total?' '+Math.floor(100*p.done/p.total)+'%　'+p.done.toLocaleString()+' / '+p.total.toLocaleString():'')+'　已用 '+elapsed+' 秒'
   emit()
  }catch{}finally{busy=false}
 },1050)
 request('forward',{draft,job:token},controller.signal).then(data=>{
  if(data.key!==key)throw Error('磁场输入在计算时已更改，请重新检查')
  task.data=data
 }).catch(e=>{task.error=e.message}).finally(()=>{
  clearInterval(poll)
  task.progress=''
  if(live.get(key)===task)live.delete(key)
  emit()
 })
 task.cancel=()=>{
  if(live.get(key)!==task||task.readers.size)return
  live.delete(key);clearInterval(poll)
  // The last consumer left. Close its pending HTTP response as well as
  // cancelling this subscription at the server. Shared readers continue.
  controller.abort()
  fetch('/api/forward/progress',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json'},body:JSON.stringify({job:token,cancel:true})}).catch(()=>{})
 }
 return task
}

export function forwardJob(changed){
 let timer,version=0,last='',task=null,cached=null,checking=false
 function detach(immediate=false){
  if(!task)return
  const prior=task
  prior.readers.delete(refresh);task=null
  if(immediate)prior.cancel()
  else setTimeout(prior.cancel,900)
 }
 function refresh(result){
  if(task!==result||checking)return
  Object.assign(job,{data:result.data,error:result.error,progress:result.progress})
  if(result.data)cached=result.data
  changed(job)
 }
 const job={data:null,progress:'',error:'',async archived(run_id){
  job.stop()
  const id=++version
  try{
   const data=await request('forward',{run_id})
   if(id===version)job.data=data
  }catch(e){if(id===version)job.error=e.message}
  if(id===version)changed(job)
 },update(draft,error='',force=false){
  const signature=JSON.stringify([draft.terrain_asset,draft.world_revision,draft.field_refine,draft.field_coupling,draft.ore_bodies,draft.geology,draft.earth_field,draft.drone,draft.vehicle_asset,draft.backend,draft.aircraft_count,draft.survey_lines,draft.planner,error])
  if(!force&&last===signature)return
  last=signature
  clearTimeout(timer)
  const id=++version
  checking=true;job.data=null;job.error=error
  job.progress=error?'':task?.progress||'正在检查测区与磁场范围…'
  if(error)detach()
  changed(job)
  if(error)return
  const snapshot=structuredClone(draft)
  timer=setTimeout(async()=>{
   try{
    const {key}=await request('forward/key',snapshot)
    if(!key)throw Error('未获取正演模型编号，请重新检查')
    if(id!==version)return
    checking=false
    if(key&&!force&&task?.key===key&&!task.error){refresh(task);return}
    detach(true)
    if(key&&!force&&cached?.key===key){job.data=cached;job.progress='';changed(job);return}
    task=calculation(key,snapshot)
    task.readers.add(refresh);refresh(task)
   }catch(e){
    if(id!==version)return
    checking=false;detach();job.error=e.message;job.progress='';changed(job)
   }
  },220)
 },stop(immediate=false){version++;clearTimeout(timer);checking=false;detach(immediate);job.progress='';job.data=null;job.error='';last=''},
 pause(){job.stop(true);job.error='已取消本次正演，重新检查可再次计算。';changed(job)}}
 return job
}

export function fieldResolution(root,draft,locked,change){
 root.innerHTML='<label>显示网格<select title="仅影响正演预览的网格间距" id="fieldDensity"><option value="1">标准间距</option><option value="2">加密 · 三轴间距减半</option></select></label><label>磁体间作用<select title="自退磁与相互感应只联立磁体单元，围岩磁化固定" id="fieldCoupling"><option value="linear">线性叠加</option><option value="ore_cells">自退磁与相互感应</option></select></label>'
 const density=root.querySelector('#fieldDensity'),coupling=root.querySelector('#fieldCoupling')
 density.value=String(draft.field_refine||1)
 coupling.value=draft.field_coupling||'linear'
 density.disabled=coupling.disabled=!!locked
 density.onchange=()=>{draft.field_refine=Number(density.value);change()}
 coupling.onchange=()=>{draft.field_coupling=coupling.value;change()}
}

export function plotField(root,job,retry){
 if(!root)return
 const f=job.data
 if(!f){
  root.innerHTML=job.error?'<div class="fieldError">'+esc(job.error)+'</div><button>重新检查</button>':'<div class="precompute" role="status">SimPEG · '+esc(job.progress||'正在准备三维磁场…')+'</div>'
  if(job.error)root.querySelector('button').onclick=retry
  else if(job.pause&&job.progress){
   const cancel=document.createElement('button')
   cancel.textContent='取消本次正演'
   cancel.onclick=()=>job.pause()
   root.append(cancel)
  }
  return
 }
 root.innerHTML=`<div class="fieldTitle">正演 · 总场异常<small>局部高程 ${Number(f.height.toFixed(1))} 米</small></div>
 <div class="fieldImage" style="margin-top:10px"><canvas aria-label="正演总场异常水平切片，向上为北，向右为东"></canvas><b>↑ 北</b><output class="fieldHover"></output></div>
 <div class="fieldScale"></div><div class="fieldRange values"></div>`
 const canvas=root.querySelector('canvas'),hint=root.querySelector('output')
 const nx=f.x.length,ny=f.y.length,ratio=(f.x.at(-1)-f.x[0])/(f.y.at(-1)-f.y[0])
 const values=f.anomaly.flat(),low=Math.min(...values),high=Math.max(...values)
 Object.assign(canvas.style,{aspectRatio:String(ratio),width:'min(100%, '+ratio*310+'px)',height:'auto',maxHeight:'none'})
 paintGrid(canvas,nx,ny,values,low,high)
 legend(root,low,high)
 canvas.onpointermove=e=>{
  const r=canvas.getBoundingClientRect()
  const i=Math.max(0,Math.min(nx-1,Math.floor((e.clientX-r.left)/r.width*nx)))
  const j=Math.max(0,Math.min(ny-1,Math.floor((r.bottom-e.clientY)/r.height*ny)))
  hint.textContent='东 '+f.x[i].toFixed(1)+' / 北 '+f.y[j].toFixed(1)+' 米 · '+f.anomaly[j][i].toFixed(3)+' 纳特斯拉'
 }
 canvas.onpointerleave=()=>hint.textContent=''
}

export {magneticEditor} from './oreEditor.js'

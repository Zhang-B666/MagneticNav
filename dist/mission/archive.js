import {unpack,linkState,limit,UNIT,transform} from './scenario.js'
import {fieldPlot} from './plots.js'
const $=id=>document.getElementById(id)
export const uid=()=>crypto.randomUUID()
export const owner=uid()
export const active=r=>['running','paused','queued','preparing','stopping'].includes(r.state)
export async function api(op,body={}){
 const r=await fetch('/api/v2/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(25000)})
 const data=await r.json()
 if(!r.ok)throw Error(data.error||'服务暂不可用')
 return data
}
export function esc(text){
 const e=document.createElement('span')
 e.textContent=String(text)
 return e.innerHTML.replaceAll('"','&quot;')
}
export function frameData(f){
 const result=unpack(f)
 for(const [k,m] of Object.entries(result.maps||{}))result.maps[k]=unpack(m)
 return result
}
export const product=(s,f)=>s.scope===-2?s.reference:s.scope===-1?f:f?.maps?.[s.scope]
export const scopeName=(s,f)=>s.scope===-2?'模拟参考场':s.scope>=0?'0'+(s.scope+1)+' 号机':s.config.mode==='solo'?'单机估计':f?.planes.every(p=>p.records===363)?'全量融合':'分区拼图'
export function provenance(s){
 if(s.kind==='draft')return '草稿预览'
 if(s.source==='mission')return s.scope===-1?'旧档':'离线重建'
 return '服务端存档'
}
export function exportView(s,toast){
 const t=Math.floor(s.t), f=s.frames[t], map=product(s,f)
 if(!map||!f||s.map!==map)return toast('正在载入当前图层，请稍后导出')
 const id=s.archive?.id||s.replayID||'draft'
 const key=frame=>[id,s.scope,frame.t].join('/')
 const data={version:2,id,parent:s.parent,name:s.name,config:s.config,manifest:s.manifest,source:provenance(s),
   time_s:t,planned_s:limit(s.config),truth:s.config.ores.map((o,i)=>({id:i+1,enabled:!!o.gain,center_m:transform(s.site,o).center,moment:s.site.moment[o.shape]*o.gain})),
   units:'local ENU m; relative vertical field, fixed reference '+UNIT,
   map_id:key(f),selectedLayer:s.scope,product:scopeName(s,f),displayedMap:Array.from(map.values),
   score:map.score??null,peaks:map.peaks,grid:s.site.grid.map(([x,y],i)=>[x,y,map.values[i]]),
   columns:['east_m','north_m','vertical_relative'],inputEncoding:'121 * aircraft_index_zero_based + sample_second',
   series:s.frames.slice(0,t+1).map(frame=>{
     const m=product(s,frame)
     const inputs=frame.inputs||linkState(s.site,s.config,frame.t).stores
     return {t:frame.t,map_id:key(frame),product:scopeName(s,frame),planes:frame.planes,exchange:frame.exchange,
       inputs:s.scope===-2?null:s.scope<0?inputs:inputs[s.scope],score:m?.score??null,peaks:m?.peaks??null}
   })}
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([JSON.stringify(data)],{type:'application/json'}))
 a.download='航磁_'+id+'_'+data.product+'_'+t+'s.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
export const status={completed:'已完成',partial:'已保存片段',stopped:'提前结束',interrupted:'异常中断',running:'仿真中',queued:'排队中',preparing:'准备中',stopping:'正在停止',paused:'已暂停',failed:'失败',COMPLETED:'已完成',TIME_LIMIT:'达到上限',STOPPED:'提前结束',FAILED:'失败',INTERRUPTED:'服务中断',PAUSED:'已暂停',RUNNING:'飞行中',QUEUED:'等待计算',PREPARING:'准备中',BUILDING_WORLD:'构建场景',STOPPING:'归档中',complete:'计算完成'}
const fields={height:'名义高度',radio:'机间通信',mode:'飞行模式',lane:'测线',ores:'矿体设置',site:'测区',version:'配置版本'}
export const diffLabels=keys=>keys.map(k=>fields[k]||k).join('、')
async function compare(ids,dialog,s){
 const logs=await Promise.all(ids.map(id=>api('read',{id})))
 for(const log of logs)log.frames=log.frames.map(frameData)
 if(!$('compare')||!$('dialog').open)return
 const [a,b]=logs,end=Math.min(a.last,b.last)
 const changes=Object.keys(a.config).filter(k=>JSON.stringify(a.config[k])!==JSON.stringify(b.config[k]))
 const same=JSON.stringify(a.manifest)===JSON.stringify(b.manifest)
 const team=logs.every(l=>l.config.mode==='team')
 dialog('对比实验 · 共同时间 0–'+end+' 秒',
   '<p>配置差异　'+esc(diffLabels(changes)||'无')+(same?'':' · 模型或资源版本不同')+'。仅并排查看，配对对象不同时请分别核对各矿体。</p>'+
   '<div class="row"><select id="compareScope" aria-label="对比对象">'+(team?[0,1,2].map(i=>'<option value="'+i+'">0'+(i+1)+' 号机</option>').join(''):'')+'<option value="-1">任务图</option></select><strong id="compareTime"></strong><input id="compareSeek" aria-label="共同时间" type="range" min="0" max="'+end+'" value="'+Math.min(85,end)+'"></div>'+
   '<label><input type="checkbox" id="compareTracks" autocomplete="off"> 叠加已飞航迹</label><div class="split">'+logs.map((l,i)=>'<section><h3>'+esc(l.name)+'</h3><small>'+(l.config.mode==='team'?(l.config.radio?'开通信':'关通信'):'单机')+' · '+l.config.height+' 米 · 截止 '+l.last+' 秒 · '+l.id.slice(-8)+'</small><canvas id="cm'+i+'"></canvas><div id="cs'+i+'"></div></section>').join('')+'</div><p>使用同一相对垂向异常色标。仅显示共同时间段，额外中继不进入对比。</p>',true)
 function render(){
   if(!$('compareSeek'))return
   const t=+$('compareSeek').value,scope=+$('compareScope').value
   $('compareTime').textContent=t+' 秒'
   logs.forEach((l,i)=>{
     const f=l.frames[t], m=scope<0?f:f.maps[scope],sc=m.score
     fieldPlot($('cm'+i),{config:l.config,layers:{paths:$('compareTracks').checked,marks:true},map:m,t,tracks:s.site.tracks,site:s.site})
     $('cs'+i).textContent=(scope<0?'全机采集 '+f.planes.length*(Math.min(120,t)+1):'持有 '+f.inputs[scope].length)+' 组 · 配对 '+sc.count+' / '+sc.sources+' · '+(sc.mean==null?'无均值':sc.mean.toFixed(2)+' 米')+'　'+sc.pairs.map(p=>'M'+(p.i+1)).sort().join('、')
   })
 }
 $('compareSeek').oninput=$('compareScope').onchange=$('compareTracks').onchange=render
 render()
}
export {compare}
export async function records(...args){
 const {organizer}=await import('./organizer.js')
 return organizer(...args)
}

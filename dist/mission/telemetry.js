// Apply ordered patches without changing any trail still used for interpolation.
export function mergeFlight(previous,patch){
 const next={...previous,...patch.set}
 for(const key of patch.remove||[])delete next[key]
 for(const [key,change] of Object.entries(patch.edit||{}))next[key]=mergeFlight(previous[key],change)
 if(patch.planes)next.aircraft=patch.planes.map((change,i)=>mergeFlight(previous.aircraft[i],change))
 if(patch.trail){
  const [keep,tail]=patch.trail
  next.trajectory=previous.trajectory.slice(0,keep).concat(tail)
 }
 if(patch.poses){
  const [start,tail]=patch.poses
  next.motion_poses=previous.motion_poses.slice(start).concat(tail)
 }
 for(const [key,[length,updates]] of Object.entries(patch.rows||{})){
  const rows=previous[key].slice(0,length)
  for(const [i,row] of updates)rows[i]=row
  next[key]=rows
 }
 return next
}

export const finished=state=>['COMPLETED','FAILED','STOPPED','TIME_LIMIT','INTERRUPTED'].includes(state)

export function watchRun(id,receive,notice,missing){
 const key=encodeURIComponent(id)
 let current,cursor,stream,request,timer,watchdog,failures=0,closed=false
 let retryAt=0
 const visible=()=>!document.hidden&&!document.body.hasAttribute('data-covered')
 function release(){
  clearTimeout(timer);clearTimeout(watchdog)
  stream?.close();stream=null
  request?.abort();request=null
 }
 function close(){
  if(closed)return
  closed=true
  release()
  document.removeEventListener('visibilitychange',resume)
  window.removeEventListener('modevisibility',resume)
  window.removeEventListener('pagehide',hide)
  window.removeEventListener('pageshow',resume)
 }
 function hide(event){if(event.persisted)release();else close()}
 function accept(state,transport){
  if(finished(state.state))close()
  receive(state,transport)
 }
 async function poll(){
  if(closed||!visible())return
  if(window.EventSource&&Date.now()>=retryAt)return connect()
  const controller=request=new AbortController()
  const timeout=setTimeout(()=>controller.abort(),10000)
  let delay=1200
  try{
   const response=await fetch('/api/run/'+key,{signal:controller.signal,cache:'no-store'})
   const state=await response.json()
   if(request!==controller)return
   if(response.status===404){close();missing();return}
   if(!response.ok)throw Error(state.error||'读取飞行状态失败')
   delay=state.state==='RUNNING'?440:900
   accept(state,'轮询')
  }catch(e){
   if(request===controller)notice('连接中断，保留最后画面并重试')
  }finally{
   clearTimeout(timeout)
   if(request===controller&&!closed){request=null;timer=setTimeout(poll,delay)}
  }
 }
 function fallback(){
  if(closed)return
  release()
  retryAt=Date.now()+30000
  notice('正在重新读取飞行状态')
  poll()
 }
 function connect(){
  if(closed||!visible())return
  release()
  if(!window.EventSource){poll();return}
  failures=0;cursor=null;current=null
  let source
  try{source=stream=new EventSource('/api/v3/runs/'+key+'/stream')}
  catch{return fallback()}
  function alive(){
   clearTimeout(watchdog)
   watchdog=setTimeout(fallback,14000)
   failures=0
  }
  function update(event){
   if(source!==stream)return
   try{
    const data=JSON.parse(event.data)
    if(event.type==='delta'&&(!current||data.base!==cursor))return fallback()
    current=event.type==='delta'?mergeFlight(current,data.patch):data
    cursor=event.lastEventId
    alive()
   }catch{return fallback()}
   accept(current,'实时')
  }
  source.addEventListener('snapshot',update)
  source.addEventListener('delta',update)
  source.addEventListener('resync',()=>{if(source===stream)fallback()})
  source.addEventListener('ping',()=>{if(source===stream)alive()})
  source.onerror=()=>{
   if(source!==stream)return
   if(++failures>=2||source.readyState===EventSource.CLOSED)return fallback()
   // Let EventSource resume once with its native Last-Event-ID header.
   notice('连接中断，保留最后画面并重连')
  }
  alive()
 }
 function resume(){
  if(!visible())release()
  else if(!closed&&!stream&&!request)connect()
 }
 document.addEventListener('visibilitychange',resume)
 window.addEventListener('modevisibility',resume)
 window.addEventListener('pagehide',hide)
 window.addEventListener('pageshow',resume)
 connect()
 return close
}

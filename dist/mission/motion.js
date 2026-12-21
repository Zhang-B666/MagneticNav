// The solver publishes wall-clock snapshots, with a bounded window of
// [simulation seconds, east, north, height, qx, qy, qz, qw] for each UAV.
// Only the renderer consumes this clock. Never predict past a received pose.
function path(start,end,a,b){
 const poses=[[start,...a.position,...(a.orientation_xyzw||[])]]
 for(const row of b.motion_poses||[]){
  if(row[0]>poses.at(-1)[0]&&row[0]<end&&row.length===8&&row.every(Number.isFinite))poses.push(row)
 }
 poses.push([end,...b.position,...(b.orientation_xyzw||[])])
 return {poses,history:a.trajectory,index:1}
}

export function flightMotion(still,move){
 let last,offset,frame
 const queue=[]
 function cancel(){
  if(frame!=null)cancelAnimationFrame(frame)
  queue.length=0;frame=last=offset=null
 }
 function tick(now){
  frame=null
  if(document.hidden){const planes=last.planes;cancel();still(planes);return}
  while(queue.length>1&&now>=queue[0].end)queue.shift()
  const part=queue[0]
  const fraction=Math.max(0,Math.min(1,(now-part.start)/(part.end-part.start)))
  const t=part.t0+(part.t1-part.t0)*fraction
  for(const p of part.lines){
   while(p.index+1<p.poses.length&&p.poses[p.index][0]<t)p.index++
  }
  if(fraction===1&&last.finished)still(last.planes)
  else move(part.lines,t)
  if(fraction===1)queue.shift()
  if(queue.length)frame=requestAnimationFrame(tick)
 }
 function receive(data){
  const time=data.time_s
  const planes=(data.aircraft||[data]).map(p=>({
   position:p.position||p.trajectory?.at(-1),orientation_xyzw:p.orientation_xyzw,
   trajectory:p.trajectory,motion_poses:p.motion_poses
  }))
  if(!planes.length||!planes.every(p=>p.position?.length===3&&p.position.every(Number.isFinite))){cancel();return}
  const now=performance.now(),stamp=Number.isFinite(data.updated_at)?data.updated_at*1000:now
  const before=last,finished=['TIME_LIMIT','COMPLETED'].includes(data.state)
  const current={planes,time,stamp,finished}
  // Pausing, cancelling or returning after a gap must not replay stale motion.
  if(!before||document.hidden||(!finished&&data.state!=='RUNNING')||planes.length!==before.planes.length||
     !Number.isFinite(time)||!Number.isFinite(before.time)||time<before.time||
     stamp<before.stamp||stamp-before.stamp>1800||queue.length>=4){
   cancel()
   if(!document.hidden&&!finished&&['RUNNING','PAUSED'].includes(data.state))last=current
   offset=now-stamp
   still(planes)
   return
  }
  last=current
  if(time===before.time){
   if(finished&&!queue.length)still(planes)
   return
  }
  // A short playout delay covers the 400–450 ms publication period plus
  // polling jitter. Schedule from publication times, not network arrival times.
  offset=Math.min(offset,now-stamp)
  const start=Math.max(now,queue.at(-1)?.end||0)
  const end=Math.max(start+80,Math.min(now+900,stamp+offset+710))
  const lines=planes.map((p,i)=>path(before.time,time,before.planes[i],p))
  queue.push({start,end,t0:before.time,t1:time,lines})
  if(frame==null)frame=requestAnimationFrame(tick)
 }
 return {receive,cancel}
}

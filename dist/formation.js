// North-up view of the recorded flight. Positions are in metres.
export function planView(canvas,record,colors,extent=126){
 const scale=97/extent,ctx=canvas.getContext('2d'),toXY=([e,n])=>[112+e*scale,117-n*scale]
 const base=toXY(record.station)
 canvas.width=448;canvas.height=462;ctx.scale(2,2)
 let paths=record.tracks.map(t=>{let p=new Path2D();for(let v of t)p.lineTo(...toXY(v.slice(1)));return p})
 const edge=([x,y],[u,v],col,w=1)=>{ctx.strokeStyle=col;ctx.lineWidth=w;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(u,v);ctx.stroke()}
 return (vehicles,links)=>{
  if(!canvas.clientWidth)return
  ctx.clearRect(0,0,224,231);ctx.fillStyle='#051c27ad';ctx.fillRect(0,0,224,231)
  for(let k=17;k<=215;k+=19.25){
   edge([k,19],[k,213],'#71b3c326');edge([15,k],[209,k],'#71b3c326')
  }
  ctx.font='12px Consolas';ctx.fillStyle='#d8efed';ctx.fillText('N ↑',9,16);ctx.fillText('50 m',172,16);edge([211.5-50*scale,21],[211.5,21],'#d8efed')
  for(let [i,u] of vehicles.entries()){
   ctx.strokeStyle=colors[i];ctx.lineWidth=1.3;ctx.globalAlpha=.68;ctx.stroke(paths[i]);ctx.globalAlpha=1
   let p=toXY(u.g.position.toArray()),[x,y]=p
   if(links[i].visible){ctx.setLineDash([4,4]);edge(p,base,colors[i]);ctx.setLineDash([])}
   let [a,b,c,d]=u.g.quaternion.toArray(),yaw=Math.atan2(2*(a*b+c*d),1-2*(b*b+c*c))
   ctx.save();ctx.translate(x,y);ctx.rotate(-yaw);ctx.fillStyle=colors[i]
   ctx.beginPath();ctx.moveTo(10,0);ctx.lineTo(-6,7);ctx.lineTo(-3,0);ctx.lineTo(-6,-7);ctx.closePath();ctx.lineWidth=3;ctx.strokeStyle='#062732';ctx.stroke();ctx.fill();ctx.restore()
   ctx.font='bold 15px Consolas';ctx.fillStyle=colors[i];ctx.lineWidth=3;ctx.strokeStyle='#092c39'
   ctx.strokeText('0'+(i+1),x-7,y-10);ctx.fillText('0'+(i+1),x-7,y-10)
  }
  ctx.fillStyle='#ffffff';ctx.fillRect(base[0]-3,base[1]-3,6,6)
  ctx.font='12px Microsoft YaHei';ctx.fillText('地面站',base[0]-18,base[1]+18)
 }
}

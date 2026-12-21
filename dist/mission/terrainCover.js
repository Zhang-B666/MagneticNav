// A fixed oblique diagram of the Piz d’Err height samples. Section colours
// illustrate strata only. No live camera, flight geometry or ore is modified.
export function terrainCover(canvas,z){
 const c=canvas.getContext('2d'),N=96,S=310,H=202
 canvas.width=S*3;canvas.height=H*3
 c.scale(3,3)
 const path=(ps,fill,stroke,width=.5)=>{
  c.beginPath()
  for(const [x,y] of ps)c.lineTo(x,y)
  if(fill){c.closePath();c.fillStyle=fill;c.fill()}
  if(stroke){c.strokeStyle=stroke;c.lineWidth=width;c.stroke()}
 }
 const glow=c.createRadialGradient(162,98,5,162,98,166)
 glow.addColorStop(0,'#27505c');glow.addColorStop(1,'#0b121c')
 c.fillStyle=glow;c.fillRect(0,0,S,H)
 const base=(u,v)=>[171-153*u+122*v,103+35*u+50*v]
 for(let k=-16;k<26;k++)for(let a of [false,true]){
  const edge=t=>a?base(t,k/8):base(k/8,t)
  path([edge(-3),edge(3)],null,'rgba(137,211,227,.11)',.42)
 }
 const lo=Math.min(...z.map(r=>Math.min(...r))),hi=Math.max(...z.map(r=>Math.max(...r)))
 const seq=Array.from({length:N+1},(_,i)=>i)
 const terrain=seq.map(j=>seq.map(i=>{
  const [x,y]=base(i/N,j/N),rr=z[Math.round((1-j/N)*(z.length-1))]
  const t=(rr[Math.round((1-i/N)*(rr.length-1))]-lo)/(hi-lo||1)
  return [x,y-25-64*t,t]
 }))
 const tint=(h,f)=>{
  const colors=[[15,92,110],[33,141,149],[86,182,170],[169,208,184],[223,234,222],[250,253,245]]
  const k=Math.min(4,Math.floor(h*5)),t=h*5-k
  return 'rgb('+colors[k].map((v,q)=>Math.round((v+(colors[k+1][q]-v)*t)*f)).join(',')+')'
 }
 const facet=(a,b,d,sign=1)=>{
  const h=(a[2]+b[2]+d[2])/3
  const dx=(b[2]-a[2])*N*.92*sign,dy=(d[2]-a[2])*N*.92*sign
  const f=.625+.40*(.92+dx*.8-dy*.34)/Math.hypot(1,dx,dy)
  const color=tint(h,f)
  path([a,b,d],color,color,.32)
  const edges=[a,b,d]
  const max=Math.max(a[2],b[2],d[2])*15
  for(let l=Math.ceil(Math.min(a[2],b[2],d[2])*15);l<max;l++){
   const points=[]
   for(let k=0;k<3;k++){
    const p=edges[k],q=edges[(k+1)%3],t=(l/15-p[2])/(q[2]-p[2])
    if(t>=0&&t<1)points.push([p[0]+t*(q[0]-p[0]),p[1]+t*(q[1]-p[1])])
   }
   if(points.length===2)path(points,null,'rgba(222,255,246,.55)',.36)
  }
 }
 for(let j=0;j<N;j++)for(let i=0;i<N;i++){
  const a=terrain[j][i],b=terrain[j][i+1],d=terrain[j+1][i],e=terrain[j+1][i+1]
  facet(a,b,d);facet(e,d,b,-1)
 }
 for(const left of [true,false]){
  const side=left?terrain.map(row=>row[N]):terrain[N]
  const colors=left?['#18464b','#866143','#d89b5c','#674138','#372e31','#202b36']:['#23636c','#ac794e','#ffc476','#8b5741','#503a37','#293943']
  let top=side
  for(const [k,w] of [.12,.34,.43,.57,.77,1].entries()){
   const bottom=side.map(([x,y],idx)=>{
    const t=idx/N,by=(left?base(1,t):base(t,1))[1],wave=Math.sin(x/16+k*.24)*.09+Math.sin(x/30)*.08
    return [x,y+(by-y)*(w+wave*Math.sin(w*Math.PI))]
   })
   path([...top,...bottom.slice().reverse()],colors[k],colors[k],.45)
   path(top,null,k===0?'#c4f5df':'#ffdfaa88',k===0 ? .9 : .44)
   top=bottom
  }
  path([side[0],top[0],top[N],side[N]],null,'#86d8d8a6',.65)
 }
 canvas.dataset.ready='true'
}

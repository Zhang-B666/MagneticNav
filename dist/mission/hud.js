const paths={
 return:'M20 12H4m7-7-7 7 7 7',
 cube:'M12 2 3 7v10l9 5 9-5V7L12 2ZM3 7l9 5 9-5m-9 5v10',
 trail:'M6 7a2.5 2.5 0 1 1 0-5 2.5 2.5 0 1 1 0 5M8.5 4.5H16a3.7 3.7 0 0 1 0 7.4H8a3.8 3.8 0 0 0 0 7.6h7m0 0a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0',
 book:'M4 3h16v18H4zM8 3v18m3-13h6m-6 4h5',
 down:'M12 3v12m-5-5 5 5 5-5M3 16v5h18v-5',
 over:'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5 M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
 cam:'M3 6h12v12H3zM15 10l6-4v12l-6-4',
 field:'M2 17q4-3 6-10t7 0q3 10 7 10M3 20h18M4 13h16M8 17q4-19 8 0',
 ore:'M2 8l10-5 10 5-10 5zM2 8v9l10 5 10-5V8M12 13v9M7 14l5 3 5-3',
 fleet:'M3 3h6v4H3zM15 3h6v4h-6zM3 17h6v4H3zM15 17h6v4h-6zM6 7l12 10m0-10L6 17M10 10h4v4h-4z',
 video:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M10 8l6 4-6 4z',
 auto:'M2 6h20v13H2zM2 10h20M6 10l3-4m3 4 3-4m3 4 3-4M11 13l3 1.5-3 1.5z',
 tune:'M3 6h5m4 0h9M3 12h11m4 0h3M3 18h4m4 0h10M8 4h4v4H8zM14 10h4v4h-4zM7 16h4v4H7z',
 info:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v6M12 7v.2',
 north:'M12 2l8 19-8-5-8 5zM12 2v14',plus:'M4 12h16M12 4v16',minus:'M4 12h16',
 layers:'M2 8l10-5 10 5-10 5zM2 12l10 5 10-5M2 16l10 5 10-5',
 clean:'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',
 pin:'M12 22Q4 14 4 10a8 8 0 1 1 16 0q0 4-8 12M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
 radio:'M10 12a2 2 0 1 1 4 0 2 2 0 1 1-4 0M8 7q-5 5 0 10M16 7q5 5 0 10M5 4q-8 8 0 16M19 4q8 8 0 16',
 close:'M5 5l14 14M19 5 5 19',back:'M5 5v14M19 5 8 12l11 7z',
 play:'M6 3l14 9-14 9z',pause:'M6 4h4v16H6zM14 4h4v16h-4z'
}
export const icon=k=>'<svg aria-hidden="true" viewBox="0 0 24 24" fill="'+(['play','pause'].includes(k)?'currentColor':'none')+'" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.65"><path d="'+paths[k]+'"/></svg>'
export const hues=['#34f3cb','#ffb52c','#caacff']
// Layer visibility belongs to the open view. Never write it into the mission.
export function bindLayers(onChange){
 const button=document.getElementById('layers'),panel=document.getElementById('options')
 function toggle(open){
  panel.hidden=!open
  button.setAttribute('aria-expanded',String(open))
 }
 button.setAttribute('aria-controls',panel.id)
 button.onclick=()=>toggle(panel.hidden)
 toggle(false)
 document.addEventListener('pointerdown',event=>{
  if(!panel.hidden&&!panel.contains(event.target)&&!button.contains(event.target))toggle(false)
 })
 document.addEventListener('keydown',event=>{
  if(!panel.hidden&&event.key==='Escape'){
   toggle(false)
   button.focus({preventScroll:true})
  }
 })
 const boxes=[...panel.querySelectorAll('input[type=checkbox]')],trail=document.getElementById('paths')
 let visible=false
 function sync(){
  const selected=Object.fromEntries(boxes.map(box=>[box.id,box.checked]))
  button.classList.toggle('lit',selected.plan||selected.contour)
  trail.setAttribute('aria-pressed',String(visible))
  trail.title=visible?'隐藏飞行轨迹':'显示飞行轨迹'
  onChange({...selected,paths:visible})
 }
 trail.onclick=()=>{visible=!visible;sync()}
 panel.onchange=sync
 sync()
}
export function spark(canvas,series,n,j){
 const c=canvas.getContext('2d'),w=canvas.width,h=canvas.height
 c.clearRect(0,0,w,h);c.lineWidth=1;c.strokeStyle='#ffffff26'
 c.beginPath();c.moveTo(0,h*.76);c.lineTo(w,h*.76);c.stroke()
 c.beginPath()
 const start=Math.max(0,n-58)
 let x,y
 for(let i=start;i<=n;i++){
   const v=series[i].reduce((s,x)=>s+x,0)/4
   x=(58+i-n)*(w-10)/58;y=Math.max(6,Math.min(h-6,h*(.76-v*.4)))
   c.lineTo(x,y)
 }
 c.strokeStyle=hues[j];c.lineWidth=2.6;c.stroke()
 const g=c.createLinearGradient(0,0,0,h)
 g.addColorStop(0,hues[j]+'72');g.addColorStop(1,hues[j]+'02')
 c.lineTo(x,h);c.lineTo(0,h);c.fillStyle=g;c.fill()
 c.beginPath();c.arc(x,y,4,0,Math.PI*2);c.fillStyle=hues[j];c.fill()
}
const tau=Math.PI*2
function pulse(c,[x,y],[u,v],f,color){
 const d=Math.hypot(x-u,y-v)
 if(d<70)return
 c.save();c.translate(x,y);c.rotate(Math.atan2(v-y,u-x))
 c.shadowColor=color;c.shadowBlur=12;c.globalCompositeOperation='lighter'
 for(let k=0;k<5;k++){
   const h=f*1.56-k*.14
   if(h<=0||h>=1)continue
   const r=32+(d-64)*h,a=Math.min(.55,49/r)
   const g=c.createLinearGradient(0,-r*a,0,r*a)
   g.addColorStop(0,color+'00');g.addColorStop(.5,color);g.addColorStop(1,color+'00')
   c.strokeStyle=g
   for(let j=0;j<4;j++){
     c.beginPath();c.arc(0,0,r-j*2,-a,a);c.globalAlpha=Math.sin(h*Math.PI)*(.86-j*.22);c.lineWidth=2.8;c.stroke()
   }
 }
 c.restore()
}
export function flightOverlay(c,air,paths,active,r,enabled,colors=hues){
 for(const i of enabled){
   const col=colors[i],[x,y]=air[i]
   c.save()
   if(paths){
     c.beginPath()
     for(const [u,v] of paths[i])if(Math.hypot(u-x,v-y)>r*.55)c.lineTo(u,v)
     c.strokeStyle='#071418bb';c.lineWidth=4;c.stroke()
     c.strokeStyle=col;c.lineWidth=1.7;c.stroke()
   }
   c.translate(x,y);c.shadowBlur=6;c.shadowColor='#000';c.strokeStyle=col
   c.lineWidth=1.8
   for(let q=0;q<4;q++){
     c.rotate(tau/4);c.beginPath();c.arc(0,0,r,.31,1.26);c.stroke()
     c.beginPath();c.moveTo(r+2,0);c.lineTo(r+7,0);c.stroke()
   }
   c.fillStyle=col;c.font='bold 12px Consolas';c.textAlign='center';c.fillText('0'+(i+1),0,-r-11)
   c.restore()
 }
 if(active){
   const {left:l,right:b,fraction:f,lr,rl}=active
   if(lr.length)pulse(c,air[l],air[b],rl.length?Math.min(1,f*2):f,hues[l])
   if(rl.length)pulse(c,air[b],air[l],lr.length?Math.max(0,f*2-1):f,hues[b])
 }
}
export function peakOverlay(c,points){
 points.forEach(([x,y],j)=>{
   c.save();c.translate(x,y);c.lineWidth=1.6;c.strokeStyle='#fff9dc';c.shadowColor='#051114';c.shadowBlur=6
   c.beginPath();c.arc(0,0,10,0,tau);c.stroke()
   c.beginPath();c.moveTo(0,-5);c.lineTo(0,5);c.moveTo(-5,0);c.lineTo(5,0);c.stroke()
   c.font='bold 12px Consolas';c.fillStyle='white';c.fillText('P'+(j+1),13,-10);c.restore()
 })
}

// Each miniature plots the origins and sample IDs currently available
// on that particular receiver, including records delivered by relay.
export function receivers(c,stores,tracks,air,w,h){
 const pw=Math.min(140,w*.15),ph=Math.min(132,h*.2)
 const y=h*.68
 for(let i=0;i<3;i++){
   c.save()
   c.translate(air[i][0],y)
   c.fillStyle='#06131ebd';c.strokeStyle=hues[i];c.lineWidth=1.6
   c.beginPath();c.roundRect(-pw/2,-ph/2,pw,ph,8);c.fill()
   for(let dx of [-1,1])for(let dy of [-1,1]){
     c.beginPath();c.moveTo(dx*(pw/2-10),dy*ph/2);c.lineTo(dx*pw/2,dy*ph/2);c.lineTo(dx*pw/2,dy*(ph/2-10));c.stroke()
   }
   c.textAlign='center';c.font='600 11px Segoe UI';c.fillStyle=hues[i]
   c.fillText('UAV 0'+(i+1)+'    /    '+stores[i].length,0,ph/2-10)
   for(const key of stores[i]){
     const j=Math.floor(key/121),[x,n]=tracks[j][key%121*10]
     c.fillStyle=hues[j];c.fillRect(x*pw/161-1.2,2-n*(ph-38)/118-1.2,2.4,2.4)
   }
   c.restore()
 }
}

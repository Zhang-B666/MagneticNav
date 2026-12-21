import {hues} from './hud.js'
import {selected,limit} from './scenario.js'
function context(el){
 const w=el.clientWidth,h=el.clientHeight,d=Math.min(2,devicePixelRatio)
 if(!w||!h)return null
 if(el.width!==Math.round(w*d)||el.height!==Math.round(h*d)){
   el.width=Math.round(w*d);el.height=Math.round(h*d)
 }
 const c=el.getContext('2d')
 c.setTransform(d,0,0,d,0,0);c.clearRect(0,0,w,h)
 return {c,w,h}
}
// Scientific diverging geophysical scale for relative vertical magnetic anomaly.
const colors=[[-.35,30,64,175],[0,15,23,42],[.22,56,189,248],[.42,226,232,240],[.62,251,146,60],[.82,239,68,68],[1,185,28,28]]
const tex=document.createElement('canvas')
tex.width=tex.height=81
const ctx=tex.getContext('2d'),image=ctx.createImageData(81,81)
let previous
function texture(values){
 if(values===previous)return tex
 previous=values
 for(let n=0;n<values.length;n++){
   const v=Math.min(1,Math.max(-.35,values[n]))
   let j=1
   while(v>colors[j][0])j++
   const a=colors[j-1],b=colors[j],f=(v-a[0])/(b[0]-a[0])
   const offset=((80-Math.floor(n/81))*81+n%81)*4
   for(let i=1;i<=3;i++)image.data[offset+i-1]=a[i]+(b[i]-a[i])*f
   image.data[offset+3]=255
 }
 ctx.putImageData(image,0,0)
 return tex
}
export function fieldPlot(el,s,pick=false){
 const g=context(el)
 if(!g)return
 const {c,w,h}=g,sc=Math.min(w-8,h-8)/156
 const point=([x,y])=>[w/2+sc*x,h/2-sc*y]
 c.fillStyle='#0c1118';c.fillRect(0,0,w,h)
 if(!pick&&s.map)c.drawImage(texture(s.map.values),w/2-79*sc,h/2-79*sc,158*sc,158*sc)
 c.strokeStyle='rgba(148,163,184,0.16)';c.lineWidth=.8;c.beginPath()
 for(let i=-60;i<=60;i+=20){
   c.moveTo(...point([i,-78]));c.lineTo(...point([i,78]))
   c.moveTo(...point([-78,i]));c.lineTo(...point([78,i]))
 }
 c.stroke()
 c.strokeStyle='rgba(148,163,184,0.34)';c.strokeRect(w/2-sc*78,h/2-sc*78,sc*156,sc*156)
 c.fillStyle='rgba(15,20,28,0.78)';c.fillRect(8,8,34,18)
 c.fillStyle='#cbd5e1';c.textAlign='center';c.font='600 10px Consolas,monospace';c.fillText('N ↑',25,20)
 const l=Math.max(22,sc*20)
 c.fillStyle='rgba(15,20,28,0.78)';c.fillRect(w-l-20,h-26,l+12,18)
 c.fillStyle='#cbd5e1';c.fillRect(w-14-l,h-12,l,1.5);c.fillText('20 m',w-14-l/2,h-15)
 for(const i of selected(s.config)){
   const path=s.tracks[i],n=Math.min(1200,Math.floor(s.t*10))
   c.strokeStyle=hues[i]
   if(s.layers.plan){
     c.globalAlpha=.55;c.lineWidth=1.1;c.beginPath();c.setLineDash([3,3])
     for(let j=0;j<=1200;j+=10)c.lineTo(...point(path[j]))
     c.stroke();c.setLineDash([]);c.globalAlpha=1
   }
   if(!pick&&s.layers.paths){
     c.lineWidth=1.6;c.beginPath()
     for(let j=0;j<=n;j+=3)c.lineTo(...point(path[j]))
     c.stroke()
   }
   if(!pick){
     c.fillStyle=hues[i];c.beginPath();c.arc(...point(path[n]),3.6,0,2*Math.PI);c.fill();c.strokeStyle='#090c11';c.lineWidth=1.4;c.stroke()
   }
 }
 if(pick){
   s.config.ores.forEach((o,i)=>{
     if(!o.gain&&s.slot!==i)return
     const [x,y]=point([o.x,o.y])
     c.fillStyle=s.slot===i?'#f59e0b':'#94a3b8'
     c.beginPath();c.arc(x,y,5.5,0,Math.PI*2);c.fill()
     c.fillStyle='#e2e8f0';c.fillText('M'+(i+1),x,y>22?y-10:y+17)
   })
 }else if(s.map&&s.layers.marks){
   s.map.peaks.forEach((k,i)=>{
     const [x,y]=point(s.site.grid[k])
     c.strokeStyle='#ffffff';c.lineWidth=1.5
     c.beginPath();c.arc(x,y,5,0,Math.PI*2);c.stroke()
     if(el.id==='detailMap'){c.fillStyle='#f8fafc';c.fillText('P'+(i+1),x+16,y-10)}
   })
 }
}
export const metric=(score,id)=>id<0?score?.mean:score?.pairs.find(p=>p.i===id)?.error
export function errorPlot(el,s,id){
 const g=context(el)
 if(!g)return
 const {c,w,h}=g,end=s.kind==='replay'?Math.max(1,s.frames.length-1):limit(s.config),left=36,right=w-12,top=10,bot=h-20
 const sequence=s.frames.map(f=>metric(s.product(s,f)?.score,id)),max=Math.max(5,...sequence.filter(v=>v!=null))
 const ceil=Math.ceil(max/5)*5
 const x=t=>left+(right-left)*t/end,y=v=>bot-(bot-top)*v/ceil
 c.font='10.5px Consolas,monospace';c.fillStyle='#64748b';c.textAlign='right'
 for(const n of [0,ceil/2,ceil]){
   c.fillStyle='#64748b';c.fillText(n+'m',31,y(n)+3)
   c.fillStyle='rgba(148,163,184,0.12)';c.fillRect(left,y(n),right-left,1)
 }
 c.textAlign='center';c.fillStyle='#64748b'
 for(let i=0;i<=4;i++){const n=Math.round(end*i/4);c.fillText(n+'s',x(n),h-5)}
 // Soft area fill under curve
 const grad=c.createLinearGradient(0,top,0,bot)
 grad.addColorStop(0,'rgba(59,130,246,0.22)')
 grad.addColorStop(1,'rgba(59,130,246,0)')
 c.strokeStyle='#3b82f6';c.lineWidth=1.8;c.beginPath()
 let pen=false,firstX=null,lastX=null
 sequence.forEach((v,t)=>{
   if(v==null){pen=false;return}
   const px=x(t),py=y(v)
   if(pen)c.lineTo(px,py)
   else{c.moveTo(px,py);if(firstX===null)firstX=px}
   lastX=px;pen=true
 })
 c.stroke()
 if(firstX!==null&&lastX!==null){
  c.lineTo(lastX,bot);c.lineTo(firstX,bot);c.closePath();c.fillStyle=grad;c.fill()
 }
 c.fillStyle='rgba(148,163,184,0.45)';c.fillRect(x(s.t),top,1,bot-top)
 const current=sequence[Math.floor(s.t)]
 if(current!=null){
  c.fillStyle='#3b82f6';c.beginPath();c.arc(x(s.t),y(current),3.8,0,Math.PI*2);c.fill()
  c.strokeStyle='#090c11';c.lineWidth=1.5;c.stroke()
 }
 if(!sequence.some(v=>v!=null)){
   c.fillStyle='#64748b';c.font='12px "Microsoft YaHei UI",sans-serif';c.fillText(document.documentElement.lang==='en'?'Waiting for matched peaks':'等待异常峰匹配',w/2+10,h*.46,w-25)
 }
}
export function plotTime(el,event,s){
 const r=el.getBoundingClientRect()
 return Math.max(0,Math.min(s.frames.length-1,Math.round((event.clientX-r.left-36)/(r.width-48)*(s.kind==='replay'?s.frames.length-1:limit(s.config)))))
}

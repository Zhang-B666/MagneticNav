import {OrthographicCamera,Vector3} from 'three'


// All positions here come from the main workbench, never the demo's tracks.
const front=new Vector3()
export function heading(model){
 front.set(1,0,0).applyQuaternion(model.quaternion)
 return Math.atan2(front.y,front.x)
}
export function followGround(g,eye,span){
 let z=-Infinity
 const near=Math.min(1,span)
 for(const dx of [-near,0,near])for(const dy of [-near,0,near]){
  const level=g.ground(eye.x+dx,eye.y+dy)
  if(Number.isFinite(level))z=Math.max(z,level)
 }
 return z
}

export function surveyView(hud,colors){
 const camera=new OrthographicCamera(-1,1,1,-1,.05,9000)
 const ctx=hud.getContext('2d'),pos=new Vector3()
 let pixel=1,symbol=1,ring=20
 // Keep the whole survey and edge aircraft in view at reset. Square metres
 // have equal sides on screen, even when the survey itself is rectangular.
 function frame(g,w,h,zoom,yaw,elev,ceiling,observed){
  ring=Math.max(14,Math.min(29,w*.033,h*.044))
  const clean=document.body.classList.contains('clean')
  const side=Math.min(w*.14,ring+21)
  const top=Math.min(h*.24,clean?ring+22:84)
  const bottom=Math.min(h*.24,clean?ring+14:117)
  pixel=Math.max(g.dx/(w-2*side),g.dy/(h-top-bottom))/zoom
  symbol=ring*1.65*pixel*Math.min(1,zoom)
  camera.left=-w*.5*pixel;camera.right=-camera.left
  camera.top=(h+top-bottom)*.5*pixel;camera.bottom=camera.top-h*pixel
  camera.up.set(-Math.sin(yaw)*Math.sin(elev),Math.cos(yaw)*Math.sin(elev),Math.cos(elev))
  return 2*g.span+Math.max(g.max,ceiling??g.max,observed??g.max)-g.min
 }
 function overlay(models,w,h,zoom,tracked){
  hud.hidden=!models
  if(!models)return
  const ratio=Math.min(2,devicePixelRatio)
  const width=Math.round(w*ratio),height=Math.round(h*ratio)
  if(hud.width!==width||hud.height!==height){hud.width=width;hud.height=height}
  ctx.setTransform(ratio,0,0,ratio,0,0)
  ctx.clearRect(0,0,w,h)
  const visible=[],points=models.map((model,i)=>{
   pos.copy(model.position).project(camera)
   if(model.visible&&Math.abs(pos.x)<=1&&Math.abs(pos.y)<=1&&Math.abs(pos.z)<=1)visible.push(i)
   return [(pos.x+1)*w/2,(1-pos.y)*h/2]
  })
  const radius=ring*Math.max(.7,Math.min(1,zoom))
  // Draw the selected aircraft last, with a bright identifier on dense lines.
  for(const i of visible.filter(j=>j!==tracked).concat(visible.includes(tracked)?[tracked]:[])){
   ctx.globalAlpha=i===tracked?1:.87
   const [x,y]=points[i],color=models.length>1?colors[i]:'#fff'
   ctx.save()
   ctx.translate(x,y)
   ctx.shadowColor='#16212ac0';ctx.shadowBlur=4
   ctx.strokeStyle=color;ctx.lineWidth=i===tracked?2.1:1.3
   ctx.beginPath();ctx.arc(0,0,radius,0,Math.PI*2);ctx.stroke()
   ctx.fillStyle=i===tracked?'#17212f':'#32404d'
   const top=y<radius+25?radius-1:-radius-18
   ctx.beginPath();ctx.roundRect(-14,top,28,19,5);ctx.fill()
   ctx.shadowBlur=0;ctx.fillStyle=color;ctx.textAlign='center'
   ctx.font='650 12px "Inter UI",sans-serif';ctx.fillText(String(i+1).padStart(2,'0'),0,top+14)
   ctx.restore()
  }
  ctx.globalAlpha=1
  if(w<340||h<250)return
  const maxDistance=pixel*Math.min(w*.17,100)
  const unit=10**Math.floor(Math.log10(maxDistance))
  const metres=[5,2,1].find(n=>n*unit<=maxDistance)*unit
  const length=metres/pixel
  ctx.save()
  ctx.translate(w<520?17:24,h-(w<820&&!document.body.classList.contains('clean')?100:43))
  ctx.strokeStyle=ctx.fillStyle='#effaff'
  ctx.shadowColor='#031119';ctx.shadowBlur=4
  ctx.lineWidth=1.4
  ctx.beginPath();ctx.moveTo(0,-5);ctx.lineTo(0,0);ctx.lineTo(length,0);ctx.lineTo(length,-5);ctx.stroke()
  ctx.font='500 12px "Inter UI","Noto Sans SC UI",sans-serif'
  ctx.fillText(Number(metres.toPrecision(3))+' m',0,-10)
  ctx.restore()
 }
 return {camera,frame,overlay,get pixel(){return pixel},get symbol(){return symbol}}
}

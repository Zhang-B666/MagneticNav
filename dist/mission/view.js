import {liftEye,sheetHeight,wheelScale} from './terrainNavigation.js'
import {bindDragMode} from './dragMode.js'
import {selected,transform} from './scenario.js'
import * as T from 'three'
import {outcrop} from '../outcrop.js'
import {createFleet} from './aircraft.js'
import {createLayers} from './layers.js'
import {receivers,flightOverlay,peakOverlay} from './hud.js'
const V=(...args)=>new T.Vector3(...args),cl=(x,a,b)=>Math.max(a,Math.min(x,b))
const smooth=x=>(x=cl(x,0,1),x*x*(3-2*x))
export async function build(site,gl,hud,progress){
 const renderer=new T.WebGLRenderer({canvas:gl,antialias:true,powerPreference:'high-performance'})
 const scene=new T.Scene(),ortho=new T.OrthographicCamera(-1,1,1,-1,.05,9000)
 const perspective=new T.PerspectiveCamera(43,1,.035,9000)
 const land=await outcrop(scene,site,progress)
 const terrainFog=scene.fog
 const {rigs,fans}=createFleet(scene)
 const L=createLayers(scene,renderer,land,site,rigs)
 const templates=L.body.children.map(o=>o.geometry)
 let lastLayout
 function layout(config){
   const key=JSON.stringify(config.ores)
   if(key===lastLayout)return
   lastLayout=key
   config.ores.forEach((o,i)=>{
     const mesh=L.body.children[i],{center}=transform(site,o)
     mesh.visible=o.gain>0
     mesh.position.fromArray(center)
     mesh.geometry=templates[o.shape]
     mesh.scale.set(o.sx,o.sy,o.sz);mesh.rotation.z=o.yaw*Math.PI/180
     for(const line of L.field.children)if(line.userData.source===i){
       line.visible=o.gain>0;line.position.copy(mesh.position);line.rotation.z=.7*o.shape+mesh.rotation.z
       line.scale.set(.6*o.sx,.61*o.sy,.68*o.sz)
     }
   })
 }
 const c=hud.getContext('2d'),v=V(),q=new T.Quaternion()
 let w,h,dpr,cam,prevMap,prevRaise
 const eye=V(),target=V(),up=V(0,0,1)
 const project=(p,dz=0)=>{
   v.fromArray(p);v.z+=dz;v.project(cam)
   return [(v.x+1)*w/2,(1-v.y)*h/2]
 }
 function resize(){
   w=gl.clientWidth;h=gl.clientHeight
   dpr=Math.min(2.5,Math.max(1.25,devicePixelRatio),Math.sqrt(8500000/Math.max(1,w*h)))
   renderer.setPixelRatio(dpr);renderer.setSize(w,h,false)
   hud.width=w*dpr;hud.height=h*dpr;c.setTransform(dpr,0,0,dpr,0,0)
 }
 resize()
 const controls={az:0,tilt:0,zoom:1,x:0,y:0}
 const chaseDistance=2.12,chaseMinimum=.66
 let currentMode,record,baseElevation=0
 function visibleHeight(x,y){
   let z=-Infinity
   if(land.world.visible){
     z=sheetHeight(land.context,x,y)
     // The local sampler clamps external XY to the edge of the survey.
     if(Math.abs(x)<=96&&Math.abs(y)<=96)z=Math.max(z,land.ground(x,y))
   }
   return L.ground.visible?Math.max(z,sheetHeight(L.ground.children[0],x,y)):z
 }
 function reset(){Object.assign(controls,{az:0,tilt:0,zoom:1,x:0,y:0})}
 function zoom(f,e){
   if(!Number.isFinite(f)||f<=0)return
   const maximum=cam===ortho?100:currentMode==='chase'?chaseDistance/chaseMinimum:10
   const before=controls.zoom,after=cl(before*f,.15,maximum)
   if(after===before)return
   if(cam===ortho){
     const rect=gl.getBoundingClientRect(),k=after/before
     if(!rect.width||!rect.height)return
     const x=e?(e.clientX-rect.left)/rect.width-.5:0,y=e?(e.clientY-rect.top)/rect.height-.5:0
     controls.x=cl(x+(controls.x-x)*k,-after,after)
     controls.y=cl(y+(controls.y-y)*k,-after,after)
   }
   controls.zoom=after
 }
 const pointers=new Map(),modes=bindDragMode(gl)
 function pan(dx,dy){
   // setViewOffset is already in screen space in every demonstration view.
   const limit=cam===ortho?controls.zoom:.6
   controls.x=cl(controls.x+dx/w,-limit,limit)
   controls.y=cl(controls.y+dy/h,-limit,limit)
 }
 function dragCursor(){
   if(!pointers.size)delete gl.dataset.dragAction
   else gl.dataset.dragAction=pointers.size===1?pointers.values().next().value.action:'pan'
 }
 gl.onpointerdown=e=>{
   if(e.button>2||pointers.size>=2)return
   e.preventDefault()
   gl.setPointerCapture(e.pointerId)
   pointers.set(e.pointerId,{x:e.clientX,y:e.clientY,action:modes.action(e)})
   dragCursor()
 }
 gl.onpointerup=gl.onpointercancel=gl.onlostpointercapture=e=>{
   if(pointers.delete(e.pointerId))dragCursor()
 }
 window.addEventListener('blur',()=>{pointers.clear();dragCursor()})
 gl.oncontextmenu=e=>e.preventDefault()
 gl.onpointermove=e=>{
   const p=pointers.get(e.pointerId)
   if(!p||!w||!h)return
   const dx=e.clientX-p.x,dy=e.clientY-p.y
   if(pointers.size===2){
     const b=[...pointers.values()].find(q=>q!==p)
     const previous=Math.hypot(p.x-b.x,p.y-b.y),next=Math.hypot(e.clientX-b.x,e.clientY-b.y)
     // Scale about the previous midpoint, then move it to the new midpoint.
     if(previous>2&&next>2)zoom(next/previous,{clientX:(p.x+b.x)/2,clientY:(p.y+b.y)/2})
     pan(dx/2,dy/2)
   }else if(p.action==='pan'){
     pan(dx,dy)
   }else{
     controls.az+=dx*.007
     const tilt=controls.tilt+dy*.006
     controls.tilt=cam===ortho?cl(tilt,0,Math.PI/2-.47):
       currentMode==='chase'?cl(tilt,-1,1.1):cl(tilt,.1-baseElevation,1.56-baseElevation)
   }
   p.x=e.clientX;p.y=e.clientY
 }
 gl.onwheel=e=>{e.preventDefault();zoom(wheelScale(e,h),e)}
 function draw(s){
   if(!gl.clientWidth||!gl.clientHeight)return
   if(gl.clientWidth!==w||gl.clientHeight!==h)resize()
   const {t,mode,which,config,exchange,map,layers,auto,clean}=s
   // Orthographic offsets are in screen widths. Never carry e.g. a 100×
   // offset into a perspective view or into another experiment.
   const idKey=s.archive?.id||s.replayID
   if(mode!==currentMode||record!==idKey)reset()
   currentMode=mode;record=idKey
   layout(config)
   const enabled=selected(config),tracks=s.tracks||site.tracks
   const sec=Math.min(t,120),lift=config.height-15,over=mode==='over',follow=mode==='chase',ore=mode==='ore',surface=mode==='map'
   const {az,tilt,zoom:z}=controls,aspect=w/h,small=w<=740||h<=600
   const cutFlight=ore&&layers.aircraft
   const slide=auto?smooth((t-132)/10):1,raise=surface?slide:0
   land.world.visible=!(ore||surface&&raise>.88)
   L.ground.visible=Boolean(map&&surface)
   if(L.ground.visible&&(prevMap!==map||prevRaise!==raise)){
     L.fill(map.values,raise);L.surfmat.uniforms.morph.value=raise
     prevMap=map;prevRaise=raise
   }
   const top=1
   const relay=auto&&config.radio&&over&&!small&&z===1&&!tilt&&!az?
     smooth((t-117)/3)*(1-smooth((t-130)/2)):0
   const span=Math.max(105+top*96-relay*76,(94+top*57)/(aspect*(small?.83:.7)))
   const size=cl(Math.min(w*.063,h*.095),28,100)
   const id=Math.min(1199,Math.floor(sec*10)),f=sec*10-id
   rigs.forEach((g,j)=>{
     const a=tracks[j]
     g.position.fromArray(a[id]).lerp(v.fromArray(a[id+1]),f);g.position.z+=lift
     g.quaternion.fromArray(a[id],3).slerp(q.fromArray(a[id+1],3),f)
     g.visible=enabled.includes(j)&&(cutFlight||over||(follow&&which===j))
     // Enlarged overview symbols must not push arms or probes into the hillside.
     const headroom=g.position.z-land.ground(g.position.x,g.position.y)
     const symbol=Math.max(1,Math.min(size*span/h/Math.max(1,z),headroom*.72))
     g.scale.setScalar(over?symbol:cutFlight?10:1)
     fans[j].forEach((o,k)=>o.rotation.z=(k%3?1:-1)*t*79+k*2.7)
   })
   // The survey camera sits 4 km back only for clipping clearance. Using
   // that artificial distance for fog hides the ground and all drag landmarks.
   scene.fog=over?null:terrainFog
   cam=over?ortho:perspective
   let radius,angle,elev
   if(over){
     const half=span/2/z
     Object.assign(cam,{left:-half*aspect,right:half*aspect,top:half,bottom:-half})
     target.set(0,10+relay*36,10)
     radius=4000;angle=az;elev=cl(Math.PI/2-tilt,.47,Math.PI/2)
   }else if(follow){
     const ship=rigs[which]
     target.copy(ship.position);target.z+=.045
     radius=chaseDistance/z*Math.max(1,.93/aspect)
     angle=az+Math.atan2(v.set(1,0,0).applyQuaternion(ship.quaternion).y,v.x)+.5+(auto?.3*Math.sin(t*.27):0)
     elev=cl(.35+tilt,-.65,1.45)
   }else{
     target.set(0,ore?17:7,ore?-15:12+raise*62)
     if(surface)target.z=Math.max(target.z,visibleHeight(target.x,target.y)+.5)
     radius=(ore?313:302)*Math.max(1,1.39/aspect)/z
     angle=az+(ore?(auto?.45-.42*smooth((t-144)/8):.39):.45*slide)
     baseElevation=ore?.49:1.555-.86*slide
     elev=cl(baseElevation+tilt,.1,1.56)
   }
   eye.set(Math.sin(angle)*Math.cos(elev),-Math.cos(angle)*Math.cos(elev),Math.sin(elev)).multiplyScalar(radius).add(target)
   // The cutaway deliberately exposes the subsurface. The parallel overview
   // is already above the highest context vertex even at its shallowest tilt.
   if(follow||surface)liftEye(eye,target,visibleHeight,follow?1.8:1.2,follow)
   cam.position.copy(eye)
   if(over)cam.up.set(-Math.sin(angle)*Math.sin(elev),Math.cos(angle)*Math.sin(elev),Math.cos(elev))
   else cam.up.copy(up)
   cam.lookAt(target)
   cam.setViewOffset(w,h,((0)-controls.x)*w,((0)-controls.y)*h,w,h)
   cam.updateProjectionMatrix();cam.updateMatrixWorld()
   land.contour(layers.contour)
   L.dim.value=follow?.13:.63
   L.slab.visible=L.section.visible=ore
   L.veil.value=1
   L.field.visible=ore&&layers.lines
   L.progress.value=1;L.tickTime.value=t

   L.voidmesh.visible=ore||surface&&raise>.88
   L.backdrop.visible=ore||surface
   L.backdrop.position.z=ore?-76:-47+100*raise
   L.floorMat.uniforms.opacity.value=ore?1:raise
   land.drape(over&&layers.heat?map?.values:null,.78*(1-relay))
   L.opacity.value=.97*(over?1-relay:1)
   renderer.render(scene,cam)
   c.clearRect(0,0,w,h)
   if(over||cutFlight){
     const air=rigs.map(g=>project(g.position.toArray()))
     const trails=layers.paths&&relay<.95&&tracks.map(a=>{
       const pts=[]
       for(let j=0;j<=id;j+=5)pts.push(project(a[j],lift))
       return pts
     })
     if(layers.plan&&over&&sec<120){
       c.save();c.setLineDash([6,6]);c.lineWidth=1.45
       for(const j of enabled){
         c.strokeStyle=['#7affdd','#ffce64','#dbbdff'][j]
         c.beginPath()
         for(let k=id;k<=1200;k+=5)c.lineTo(...project(tracks[j][k],lift))
         c.stroke()
       }
       c.restore()
     }
     flightOverlay(c,air,trails,layers.waves&&exchange.active,cl(cutFlight?h*.032*z:size*.54*Math.min(z,1),14,108),enabled)
     if(ore&&s.editing)config.ores.forEach((o,i)=>{
       if(!o.gain)return
       const [x,y]=project(transform(site,o).center)
       c.fillStyle='#05151edf';c.fillRect(x-19,y-15,38,26)
       c.fillStyle=i===s.slot?'#ffbf51':'white';c.font='bold 14px Consolas';c.textAlign='center';c.fillText('M'+(i+1),x,y+3)
     })
     if(relay>.95&&w>930&&layers.waves){
       receivers(c,exchange.stores,site.tracks,air,w,h)
     }
   }
   if(map&&!s.editing&&layers.marks&&(surface||ore)){
     const p=map.peaks.map(k=>{
       const [x,y]=site.grid[k]
       return project([x,y,ore?land.ground(x,y):L.pos.getZ(k)])
     })
     peakOverlay(c,p)
   }
 }
 return {draw,zoom,reset,controls,renderer}
}

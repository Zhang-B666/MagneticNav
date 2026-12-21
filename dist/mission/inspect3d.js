import {airframePortrait} from './airframePortrait.js'
import {fieldSurface} from './fieldSurface.js'
import {worldView} from './worldView.js'
import {oreGeometry} from './oreShape.js'
import {localContext} from './regionSurface.js'
import {bindDragMode} from './dragMode.js'
import {grabTranslation,sheetHeight,liftEye,surveyPin,wheelScale} from './terrainNavigation.js'
import {surveyView,heading} from './surveyView.js'
import {flightMotion} from './motion.js'
import {assemble} from './assembly3d.js'
import {layerMesh} from './strata.js'
import {sectionRim} from './sectionRim.js'
import {oreHandles,oreTranslation,paintOre} from './oreMove.js'
import * as T from 'three'
import {readingLayer} from './observationView.js'
import {GLTFLoader} from '../vendor/GLTFLoader.js'
import {createFleet} from './aircraft.js'
import {launchPoint,fleetColors} from './resources.js'
const v=(...a)=>new T.Vector3(...a)
const clamp=(x,a,b)=>Math.max(a,Math.min(x,b))
function release(root){
 const seen=new Set()
 root.traverse(obj=>{
  obj.geometry?.dispose()
  for(const m of [obj.material].flat()){
   if(!m||seen.has(m))continue
   seen.add(m);for(const value of Object.values(m))if(value?.isTexture)value.dispose()
   m.dispose()
  }
 })
 root.clear()
}
function line(points,color,opacity=1){
 return new T.Line(new T.BufferGeometry().setFromPoints(points.map(p=>v(...p))),new T.LineBasicMaterial({color,transparent:opacity<1,opacity}))
}
async function craft(asset){
 if(asset.info?.assembly){
  const model=asset.info.model_url?await craft({url:asset.info.model_url}):null
  return assemble(asset.info,asset.explode,model)
 }
 if(asset.url?.endsWith('.glb')){
  const buf=await (await fetch(asset.url)).arrayBuffer()
  const dv=new DataView(buf)
  if(dv.getUint32(0,true)!==0x46546c67)throw Error('无效的 GLB 文件')
  const meta=JSON.parse(new TextDecoder().decode(new Uint8Array(buf,20,dv.getUint32(12,true))))
  if([...(meta.images||[]),...(meta.buffers||[])].some(a=>a.uri&&!a.uri.startsWith('data:')))throw Error('请导入自包含的 GLB 文件')
  const manager=new T.LoadingManager()
  manager.setURLModifier(u=>{if(!/^(blob:|data:)/.test(u))throw Error('不加载外部文件');return u})
  const model=(await new GLTFLoader(manager).parseAsync(buf,'')).scene
  model.rotation.x=Math.PI/2
  const bounds=new T.Box3().setFromObject(model)
  if(bounds.isEmpty())throw Error('GLB 里没有可见网格')
  model.position.sub(bounds.getCenter(v()))
  return model
 }
 const tmp=new T.Group(),{rigs}=createFleet(tmp),model=rigs[0]
 model.removeFromParent()
 const info=asset.info||{},[x,y,z]=info.dimensions_m||[.36,.3,.12],span=(info.rotor_span_m||.6)/.6
 model.scale.set(x/.36*span,y/.3*span,z/.12)
 model.traverse(o=>{
  if(o.material?.name==='paint'){
   o.material.color.set(info.color);o.material.emissive.set(info.color);o.material.emissiveIntensity=.18
  }
 })
 return model
}
function terrain(g){
 const {x,y}=g
 const z=g.site.preview.z,min=Math.min(...z.map(r=>Math.min(...r))),max=Math.max(...z.map(r=>Math.max(...r)))
 const geo=new T.PlaneGeometry(1,1,x.length-1,y.length-1),pos=geo.attributes.position
 const colors=new Float32Array(pos.count*3)
 const palette=['#154559','#24776e','#699376','#acb384','#cfb78e','#eef1eb'].map(c=>new T.Color(c))
 const shade=new T.Color()
 for(let k=0;k<pos.count;k++){
  const i=k%x.length,j=y.length-1-Math.floor(k/x.length),h=z[j][i]
  pos.setXYZ(k,x[i],y[j],h)
  const t=clamp((h-min)/Math.max(.001,max-min),0,.99999)*5,a=Math.floor(t)
  shade.copy(palette[a]).lerp(palette[a+1],t-a).toArray(colors,k*3)
 }
 geo.setAttribute('color',new T.BufferAttribute(colors,3))
 geo.computeVertexNormals()
 const mat=new T.MeshStandardMaterial({vertexColors:true,roughness:1,side:T.DoubleSide})
 const contour={value:0}
 mat.onBeforeCompile=s=>{
  s.uniforms.isoLines=contour
  s.vertexShader='varying float elevation;\n'+s.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nelevation=position.z;')
  s.fragmentShader='uniform float isoLines;varying float elevation;\n'+s.fragmentShader.replace('#include <opaque_fragment>',`
    float band=elevation/10.;
    float edge=1.-smoothstep(0.,min(.25,fwidth(band)+.001),abs(fract(band+.5)-.5));
    outgoingLight=mix(outgoingLight,vec3(.83,1.,.99),isoLines*edge*.62);
    #include <opaque_fragment>`)
 }
 const mesh=new T.Mesh(geo,mat);mesh.userData.contour=contour
 const perimeter=[]
 for(let i=0;i<x.length;i++)perimeter.push([x[i],y[0],z[0][i]])
 for(let j=1;j<y.length;j++)perimeter.push([x.at(-1),y[j],z[j].at(-1)])
 for(let i=x.length-2;i>=0;i--)perimeter.push([x[i],y.at(-1),z.at(-1)[i]])
 for(let j=y.length-2;j>=0;j--)perimeter.push([x[0],y[j],z[j][0]])
 mesh.add(line(perimeter,0xa7e3ca,.8))
 return mesh
}
// Cropped survey triangles may stop short of the rectangular site. Fill
// uncovered pixels from the site's measured elevation grid. The stencil
// prevents coarser heights from ever painting over the original survey.
function closeSurveyGaps(land,world){
 const raw=land.material
 raw.stencilWrite=true
 raw.stencilRef=1
 raw.stencilZPass=T.ReplaceStencilOp
 const fill=new T.Mesh(world.geometry,new T.MeshStandardMaterial({
  color:0x909191,roughness:1,side:T.DoubleSide,
  stencilWrite:true,stencilWriteMask:0,stencilRef:1,stencilFunc:T.NotEqualStencilFunc
 }))
 fill.name='surveyElevationFill'
 fill.renderOrder=1
 land.parent.add(fill)
}
export function inspect3d(canvas){
 const renderer=new T.WebGLRenderer({canvas,alpha:true,antialias:true,stencil:true,powerPreference:'high-performance'})
 const scene=new T.Scene(),perspective=new T.PerspectiveCamera(36,1,.01,5000),root=new T.Group()
 const bench=canvas.id==='benchCanvas'
 const aircraftPreview=canvas.id==='tileCraft'||!!canvas.parentElement.querySelector('#explodeKit')&&!canvas.parentElement.querySelector('#modelCut')
 const modes=bindDragMode(canvas,{initial:aircraftPreview?'rotate':'pan',visible:canvas.id!=='tileCraft'})
 const survey=bench?surveyView(canvas.parentElement.querySelector('#hud'),fleetColors):null
 let portrait=null,cam=perspective
 const sun=new T.DirectionalLight(0xfff5d8,2.15)
 sun.position.set(-4,-6,8)
 scene.add(root,sun,new T.HemisphereLight(0xe6f7ff,0xc5d9ec,1.65))
 cam.up.set(0,0,1)
 let generated,region,graph
 let target=v(),unit=1,g,world,ores,ship,anchor,alt,bands,profile,showBands=false,cut=false,follow=false,angle,elev,zoom,dead=false,token=0
 let worldMode='scene'
 let tracked=0
 const pan=v(),mouse=new Map(),lastAim=v()
 let pivot=false,lastRadius=0
 function terrainZ(x,y){
  const exact=sheetHeight(generated?.pick(),x,y)
  if(Number.isFinite(exact))return exact
  const bed=g.bed(x,y)
  if(Number.isFinite(bed))return bed
  return sheetHeight(generated?.surrounding||(region?.visible?region:null),x,y)
 }
 function guardZ(x,y){
  const z=g.ground(x,y)
  return Math.max(Number.isFinite(z)?z:-Infinity,terrainZ(x,y))
 }
 function limitPan(){
  if(!g||cut||graph||follow){pan.clampLength(0,follow&&bench?alt*.7:unit*.72);return}
  if(pivot==='pan'){
   // Allow panning beyond the survey edge without losing the entire map.
   // A camera translated in its own plane may look at an empty point below
   // the surface. Only liftEye constrains the eye, never snap the aim to a hill.
   const w=cam.isOrthographicCamera?cam.right-cam.left:unit/zoom
   const h=cam.isOrthographicCamera?cam.top-cam.bottom:unit/zoom
   const maxX=g.dx*.5+w*.32,maxY=g.dy*.5+h*.32
   pan.x=clamp(pan.x,-maxX,maxX)
   pan.y=clamp(pan.y,-maxY,maxY)
   pan.z=clamp(pan.z,-unit-h*.5,unit+h*.5)
   return
  }
  const outside=Math.abs(pan.x)>g.dx*.5||Math.abs(pan.y)>g.dy*.5
  pan.x=clamp(pan.x,-g.dx*.5,g.dx*.5)
  pan.y=clamp(pan.y,-g.dy*.5,g.dy*.5)
  // A valid zoom anchor may be below the canopy. Snapping the aim to the
  // obstacle grid here prevents inverse zoom from returning to the same view.
  // The actual camera is always protected separately by liftEye in draw().
  if(pivot&&outside){
   const z=guardZ(target.x+pan.x,target.y+pan.y)
   pan.z=clamp(pan.z,Math.max(g.min,z)-target.z,Math.max(g.max,z)-target.z)
  }
 }
 function reset(top=false){
  pivot=false
  angle=top?0:.66;elev=top?(cam.isOrthographicCamera?Math.PI/2:1.569):g?.73:.43;zoom=1;pan.set(0,0,0);draw()
 }
 // Fit the projected surface and skirts, caching the result between telemetry frames.
 let fit,flightCeiling
 function fitTerrain(){
  const ceiling=observed?.layer.visible?observed.ceiling:plane?.position.z??flightCeiling
  const floor=bands?.visible?bands.userData.floor:null
  const key=[token,angle,elev,cam.aspect,cut,ceiling,floor].join(',')
  if(fit?.key===key)return fit
  const right=v(Math.cos(angle),Math.sin(angle),0)
  const back=v(Math.sin(angle)*Math.cos(elev),-Math.cos(angle)*Math.cos(elev),Math.sin(elev))
  const up=v().crossVectors(back,right)
  const sy=Math.tan(cam.fov*Math.PI/360)*.83,sx=sy*cam.aspect*1.055
  let l=-Infinity,r=l,t=l,b=l
  const point=v()
  function include(){
   point.sub(target)
   const x=point.dot(right),y=point.dot(up),z=point.dot(back)
   l=Math.max(l,z-x/sx);r=Math.max(r,z+x/sx)
   t=Math.max(t,z+y/sy);b=Math.max(b,z-y/sy)
  }
  for(const height of [ceiling,floor]){
   if(height==null)continue
   for(const east of [g.x[0],g.x.at(-1)])for(const north of [g.y[0],g.y.at(-1)]){
    point.set(east,north,height)
    include()
   }
  }
  const pos=world.geometry.attributes.position
  for(let i=0;i<pos.count;i+=Math.max(1,Math.floor(pos.count/64000))){
   point.fromBufferAttribute(pos,i)
   include()
  }
  return fit={key,radius:Math.max((l+r)/2,(t+b)/2,unit*.62),offset:right.multiplyScalar((r-l)*sx/2).addScaledVector(up,(t-b)*sy/2)}
 }
 function draw(){
  if(dead||!canvas.clientWidth||!canvas.clientHeight||!Number.isFinite(zoom))return
  const w=canvas.clientWidth,h=canvas.clientHeight,r=Math.min(2.5,Math.max(2,devicePixelRatio),Math.sqrt(8400000/(w*h)))
  if(canvas.width!==Math.floor(w*r)||canvas.height!==Math.floor(h*r)){
   renderer.setPixelRatio(r);renderer.setSize(w,h,false)
  }
  cam.aspect=w/h
  const aerial=cam.isOrthographicCamera
  const trackedPlane=members[tracked-1]||ship
  const aim=(follow&&trackedPlane?trackedPlane.position:target).clone().add(pan)
  if(g&&!cut&&!follow&&!graph&&!pivot){
   const floor=g.ground(aim.x,aim.y)
   if(Number.isFinite(floor))aim.z+=clamp((zoom-1)*.65,0,1)*(floor-aim.z)
  }
  const viewFit=g&&!follow&&!cut&&!aerial&&!graph?fitTerrain():null
  if(viewFit)zoom=Math.min(zoom,Math.max(32,viewFit.radius/1.5))
  if(viewFit&&!pivot)aim.addScaledVector(viewFit.offset,clamp((2.5-zoom)/1.5,0,1))
  const yaw=follow&&bench&&trackedPlane?heading(trackedPlane)+angle:angle
  let radius=aerial?survey.frame(g,w,h,zoom,yaw,elev,flightCeiling,observed?.ceiling):
   (viewFit?.radius??((follow?alt*(bench?3.3:2.4):unit*(g?2.26:1.82))*Math.max(1,1.06/cam.aspect)))/zoom
  if(region)region.visible=!!(aerial||follow)
  // Moving a parallel camera back along its axis does not change map scale.
  // Keep the near plane clear even on a tilted view of the surrounding tile.
  const surround=generated?.surrounding||(region?.visible?region:null)
  if(aerial&&surround){
   const geo=surround.geometry
   if(!geo.boundingSphere)geo.computeBoundingSphere()
   radius=Math.max(radius,geo.boundingSphere.radius+aim.clone().sub(surround.position).distanceTo(geo.boundingSphere.center)+unit)
  }
  lastAim.copy(aim);lastRadius=radius
  cam.position.set(Math.sin(yaw)*Math.cos(elev),-Math.cos(yaw)*Math.cos(elev),Math.sin(elev)).multiplyScalar(radius).add(aim)
  if(g&&!cut&&!aerial&&!graph){
   const clearance=follow?Math.min(1,alt):clamp(radius*.018,.24,1.4)
   liftEye(cam.position,aim,guardZ,clearance,follow)
  }
  // Preserve centimetre-scale depth separation at map scale. The overview
  // camera is far outside the site, so no need to reserve depth in front
  // of it for objects a few centimetres away. Stay close in aircraft view.
  const outside=g?Math.max(0,g.x[0]-cam.position.x,cam.position.x-g.x.at(-1),
   g.y[0]-cam.position.y,cam.position.y-g.y.at(-1),cam.position.z-Math.max(g.max,flightCeiling??g.max,trackedPlane?.position.z??g.max)):0
  cam.near=Math.max(.0001,radius*.001,Math.min(radius*.08,outside*.25))
  cam.far=Math.max(unit*12,radius*5,aim.distanceTo(target)+unit*4,bands?.visible?cam.position.z-bands.userData.floor+unit*2:0)
  if(region&&follow)cam.far=Math.max(7000,cam.far)
  if(g&&generated?.photo)cam.far=Math.max(cam.far,4600)
  if(surround&&!aerial){
   // The old near plane was derived from distance outside the *small* survey.
   // That incorrectly sliced through mountains inside the larger background.
   cam.near=Math.min(cam.near,Math.max(.025,radius*.0002))
  }
  cam.lookAt(aim);cam.updateProjectionMatrix();cam.updateMatrixWorld()
  const sky=g&&!cut&&!graph&&!aerial&&worldMode==='scene'&&cam.matrixWorld.elements[10]<.62&&radius<unit
  canvas.classList.toggle('groundHorizon',!!sky)
  if(ship&&g){
   const ground=g.ground(ship.position.x,ship.position.y)
   const headroom=Number.isFinite(ground)?Math.max(alt,(ship.position.z-ground)*1.5):Infinity
   const size=follow||zoom>=2.5?1:Math.max(1,Math.min(aerial?survey.symbol:unit*.088,radius*.055,headroom)/alt)
   ship.scale.setScalar(size)
   ship.visible=!cut&&!showBands
   if(anchor)anchor.visible=!cut&&!follow&&!showBands&&zoom<2.5
  }
  for(const member of members){
   member.scale.copy(ship.scale);member.visible=ship.visible
  }
  if(!graph)generated?.draw(cam,aim,follow?10:zoom)
  renderer.render(scene,cam)
  survey?.overlay(aerial&&ship?[ship,...members]:null,w,h,zoom,tracked)
  handles.update(oreMoveEnabled&&editor&&cut?ores?.children[selected]:null)
  const north=canvas.parentElement.querySelector(bench?'#reset svg':'.northArrow')
  if(north)north.style.transform='rotate('+(-yaw)+'rad)'
 }
 const obs=new ResizeObserver(draw);obs.observe(canvas)
 function magnify(k,event,midpoint){
  if(drag||!(k>0)||!Number.isFinite(k)||!Number.isFinite(zoom))return
  const map=g&&!cut&&!graph&&!follow
  const aerial=cam.isOrthographicCamera
  const maximum=follow?3.9:map?(aerial?Math.max(80,unit/2):Math.max(32,(fit?.radius||unit)/1.5)):g?120:8
  const next=clamp(zoom*k,follow?.06:.12,maximum)
  if(next===zoom&&!midpoint)return
  if(map&&lastRadius>0&&next!==zoom){
   const pin=surveyPin(rayAt(event).ray,g,terrainZ)
   const ratio=zoom/next
   // Similar triangles preserve the screen point in both projections.
   // At overview scale, zooming out returns gently to the whole survey.
   pan.copy(lastAim)
   if(pin)pan.lerp(pin,1-ratio)
   if(next<1&&next<zoom)pan.lerp(target,1-next/Math.min(1,zoom))
   pan.sub(target)
   // Explicit drag offsets have room beyond the survey boundary. Preserve
   // that room on a subsequent wheel event rather than snapping to the edge.
   if(!pivot)pivot='zoom'
   limitPan()
  }
  zoom=next
  if(midpoint)midpoint(next)
  draw()
 }
 canvas.oncontextmenu=e=>e.preventDefault()
 canvas.onwheel=e=>{
  e.preventDefault()
  magnify(wheelScale(e,canvas.clientHeight),e)
  for(const p of mouse.values())p.grab=null
 }
 let editor=null,drag=null,selected=0,oreMoveEnabled=true
 const handles=oreHandles(canvas,cam,(e,axis)=>beginMove(e,selected,axis))
 function highlight(i){
  selected=i
  ores?.children.forEach((m,k)=>paintOre(m,k===i,g))
  draw()
 }
 function rayAt(e){
  const rect=canvas.getBoundingClientRect(),ray=new T.Raycaster()
  const point=e?new T.Vector2(2*(e.clientX-rect.left)/rect.width-1,1-2*(e.clientY-rect.top)/rect.height):new T.Vector2()
  ray.setFromCamera(point,cam)
  return ray
 }
 function findOre(e){
  const ray=rayAt(e),mesh=ray.intersectObjects(ores.children,false)[0]?.object
  if(mesh)return ores.children.indexOf(mesh)
  // A small underground body can occupy less than one pixel in a large survey.
  const r=canvas.getBoundingClientRect()
  let best=11,found=-1
  ores.children.forEach((m,i)=>{
   const p=m.position.clone().project(cam)
   const d=Math.hypot(r.left+(1+p.x)*r.width/2-e.clientX,r.top+(1-p.y)*r.height/2-e.clientY)
   if(p.z>=-1&&p.z<=1&&d<best){best=d;found=i}
  })
  return found
 }
 function beginMove(e,index,axis){
  if(drag||e.button!==0||!editor||!cut||index<0||editor.select(index)===false)return
  e.preventDefault()
  highlight(index)
  const mesh=ores.children[index]
  if(!oreMoveEnabled||!mesh)return
  canvas.setPointerCapture(e.pointerId)
  const start=mesh.position.clone()
  drag={id:e.pointerId,mesh,start,translate:oreTranslation(cam,canvas.clientHeight,start,e,p=>rayAt(p).ray,axis)}
  canvas.style.cursor='grabbing'
  document.addEventListener('keydown',cancelMove,true)
 }
 function cancelMove(e){
  if(e.key!=='Escape'||!drag)return
  e.preventDefault();e.stopPropagation()
  endMove(false)
 }
 function endMove(commit){
  if(!drag)return
  const {mesh,start,id}=drag
  document.removeEventListener('keydown',cancelMove,true)
  drag=null;canvas.style.cursor=''
  if(canvas.hasPointerCapture(id))canvas.releasePointerCapture(id)
  if(!commit)mesh.position.copy(start)
  paintOre(mesh,true,g)
  editor.move(mesh.position.toArray(),true,!mesh.position.equals(start))
  draw()
 }
 function moveOres(on){
  if(!on)endMove(false)
  oreMoveEnabled=!!on
  draw()
 }
 // Grab once, then use displacement from that grab rather than summing
 // deltas. Reversing the pointer returns to the exact same world point.
 function startGrab(p){
  if(!lastRadius)return
  const map=g&&!graph&&!cut&&!follow
  let pin
  if(!cam.isOrthographicCamera&&!follow){
   const ray=rayAt(p)
   if(map){
    const mesh=generated?.pick()||world
    if(mesh?.geometry?.type==='PlaneGeometry')pin=surveyPin(ray.ray,g,terrainZ)
    else if(mesh)pin=ray.intersectObject(mesh,true)[0]?.point
    if(!pin)pin=surveyPin(ray.ray,g,terrainZ)
   }else if(graph)pin=ray.intersectObject(graph.model.children[0],false)[0]?.point
   else if(cut&&ores)pin=ray.intersectObjects(ores.children,false)[0]?.point
  }
  const translate=grabTranslation(cam,canvas.getBoundingClientRect(),pin||lastAim)
  if(!translate)return
  const origin=map?lastAim.clone().sub(target):pan.clone()
  const x=p.clientX,y=p.clientY
  return (u,v)=>{
   if(map)pivot='pan'
   pan.copy(origin).add(translate(u-x,v-y))
   limitPan()
  }
 }
 function stopPointers(){
  const ids=[...mouse.keys()]
  mouse.clear()
  delete canvas.dataset.dragging
  for(const id of ids)if(canvas.hasPointerCapture(id))canvas.releasePointerCapture(id)
 }
 function blur(){
  stopPointers()
  if(drag)endMove(false)
 }
 window.addEventListener('blur',blur)
 canvas.onpointerdown=e=>{
  if(drag||e.button>2||!lastRadius)return
  if(editor&&cut&&e.button===0&&!mouse.size){
   const index=findOre(e)
   if(index>=0){beginMove(e,index);return}
  }
  if(e.button===1)e.preventDefault()
  canvas.setPointerCapture(e.pointerId)
  const p={clientX:e.clientX,clientY:e.clientY,action:modes.action(e)}
  mouse.set(e.pointerId,p)
  canvas.dataset.dragging=mouse.size>1?'pan':p.action
 }
 canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=e=>{
  if(mouse.delete(e.pointerId)){
   if(mouse.size===0)delete canvas.dataset.dragging
   else for(const p of mouse.values()){
    p.grab=null
    canvas.dataset.dragging=mouse.size>1?'pan':p.action
   }
  }
  if(drag?.id===e.pointerId)endMove(e.type==='pointerup')
 }
 canvas.onpointermove=e=>{
  if(drag?.id===e.pointerId){
   const {mesh,translate}=drag
   const pos=translate(e)
   if(!pos.toArray().every(Number.isFinite))return
   mesh.position.copy(pos)
   paintOre(mesh,true,g)
   editor.move(pos.toArray(),false,true)
   draw();return
  }
  if(cut&&editor&&!mouse.size&&!drag)canvas.style.cursor=findOre(e)>=0?(oreMoveEnabled?'move':'pointer'):''
  const p=mouse.get(e.pointerId)
  if(!p)return
  const dx=e.clientX-p.clientX,dy=e.clientY-p.clientY
  if(!dx&&!dy)return
  if(mouse.size===2){
   const q=[...mouse.values()].find(x=>x!==p)
   const previous=Math.hypot(p.clientX-q.clientX,p.clientY-q.clientY)
   const center={clientX:(p.clientX+q.clientX)/2,clientY:(p.clientY+q.clientY)/2}
   const scale=previous>2?Math.hypot(e.clientX-q.clientX,e.clientY-q.clientY)/previous:1
   const before=zoom
   const pin=g&&!cut&&!graph&&!follow&&!cam.isOrthographicCamera?surveyPin(rayAt(center).ray,g,terrainZ):null
   const translate=grabTranslation(cam,canvas.getBoundingClientRect(),pin||lastAim)
   magnify(scale,center,after=>{
    if(translate){
     if(g&&!cut&&!graph&&!follow){
      if(!pivot)pan.copy(lastAim).sub(target)
      pivot='pan'
     }
     pan.addScaledVector(translate(dx/2,dy/2),before/after)
     limitPan()
    }
   })
   p.clientX=e.clientX;p.clientY=e.clientY;return
  }
  if(mouse.size>2){p.clientX=e.clientX;p.clientY=e.clientY;return}
  if(p.action==='pan'){
   p.grab??=startGrab(p)
   p.grab?.(e.clientX,e.clientY)
  }else{
   if(cam.isOrthographicCamera){
     angle+=dx*.007;elev=clamp(elev-dy*.006,.47,Math.PI/2)
    }else if(g&&!cut&&!graph&&!follow){
     angle+=dx*.007;elev=clamp(elev-dy*.006,.16,1.569)
    }else if(follow&&bench){
     angle+=dx*.007;elev=clamp(elev+dy*.006,-.65,1.45)
    }else{angle-=dx*.008;elev=clamp(elev+dy*.007,g&&!cut?.16:-1.3,1.569)}
  }
  p.clientX=e.clientX;p.clientY=e.clientY;draw()
 }
 function wipe(){
  lastRadius=0;pivot=false
  clearGraph();motion.cancel();motionLines=null;cam=perspective
  observed=null
  generated?.dispose();generated=null
  handles.clear();document.removeEventListener('keydown',cancelMove,true)
  drag=null;stopPointers();plane=null
  members=[];tracked=0;worldMode='scene';fit=null
  region=null;release(root);ship=world=g=ores=anchor=bands=profile=null;cut=follow=showBands=false
  routes.clear();trails.clear()
  return ++token
 }
 function gridFloor(x,y,z){
  const grid=new T.GridHelper(unit*2.3,32,0x487080,0x385660)
  grid.name="floorGrid";grid.rotation.x=Math.PI/2;grid.position.set(x,y,z)
  grid.material.transparent=true;grid.material.opacity=.38;root.add(grid)
 }
 async function vehicle(asset,keepView=false){
  const n=wipe(),model=await craft(asset)
  if(n!==token||dead){release(model);return}
  root.add(model)
  if(asset.physicsOverlay&&asset.info.resolved){
   const physics=asset.info.resolved
   const outline=(geometry,point)=>{
    const edges=new T.LineSegments(new T.EdgesGeometry(geometry),new T.LineBasicMaterial({color:0x60ebcf,depthTest:false,transparent:true,opacity:.82}))
    geometry.dispose()
    edges.position.fromArray(point);edges.renderOrder=8;model.add(edges)
   }
   outline(new T.BoxGeometry(...physics.dimensions_m),[0,0,0])
   outline(new T.BoxGeometry(.05,.05,.05),physics.probe_m)
   for(const hub of physics.hubs_m)outline(new T.CylinderGeometry(physics.diameter_m/2,physics.diameter_m/2,.012,48).rotateX(Math.PI/2),hub)
   const center=new T.Mesh(new T.SphereGeometry(asset.info.rotor_span_m*.028),new T.MeshBasicMaterial({color:0xffbf48,depthTest:false,transparent:true}))
   center.position.fromArray(physics.center_m);center.renderOrder=10;model.add(center)
  }
  const bounds=new T.Box3().setFromObject(model)
  target=bounds.getCenter(v());unit=Math.max(.01,...bounds.getSize(v()).toArray())
  gridFloor(0,0,bounds.min.z-unit*.05);if(keepView)draw();else reset()
 }
 function minerals(items){
  release(ores)
  for(const item of items){
   const mesh=new T.Mesh(oreGeometry(item),new T.MeshStandardMaterial({color:0xff963b,emissive:0xa73808,emissiveIntensity:.42,roughness:.44}))
   mesh.position.fromArray(item.center_enu_m);mesh.scale.fromArray(item.dimensions_m)
   mesh.rotation.set(...(item.euler_deg||[0,0,0]).map(T.MathUtils.degToRad),'ZYX')
   ores.add(mesh)
  }
  if(editor)highlight(selected);else draw()
 }
 let plane,observed
 function readings(cells,pigment){
  if(!cells?.length){
   if(observed?.layer.visible){observed.layer.visible=false;draw()}
   return
  }
  if(!observed){observed=readingLayer();root.add(observed.layer)}
  // Cache the upper extent in height bands so minor altitude changes do not
  // reframe the whole scene at every telemetry update.
  const step=Math.max(1,unit/25)
  const top=cells.reduce((max,row)=>Math.max(max,row[8]),g.max)
  observed.ceiling=Math.max(observed.ceiling??-Infinity,Math.ceil(top/step)*step)
  observed.layer.visible=true
  observed.fill(cells,pigment)
  draw()
 }
 function slice(canvas,height){
  if(plane){root.remove(plane);plane.geometry.dispose();plane.material.map.dispose();plane.material.dispose();plane=null}
  if(canvas&&g){
   const tex=new T.CanvasTexture(canvas)
   tex.colorSpace=T.SRGBColorSpace
   tex.offset.set(.5/canvas.width,.5/canvas.height)
   tex.repeat.set(1-1/canvas.width,1-1/canvas.height)
   plane=new T.Mesh(new T.PlaneGeometry(g.dx,g.dy),new T.MeshBasicMaterial({map:tex,side:T.DoubleSide,transparent:true,opacity:.79,depthWrite:false}))
   plane.position.set(g.mid[0],g.mid[1],height)
   root.add(plane)
  }
  draw()
 }
 function followAngle(){
  if(bench){angle=.5;elev=.35;pan.set(0,0,0);return}
  const p=(members[tracked-1]||ship)?.position
  if(!p||!g)return
  // Look back over the site when tracking a flight line near the edge.
  const dx=p.x-g.mid[0],dy=p.y-g.mid[1],r=Math.hypot(dx,dy)
  angle=r>1?Math.atan2(dx,-dy):2.35
  elev=clamp(Math.atan2(p.z-g.bed(...g.mid),Math.max(.68*r,.1*g.span)),.58,1.25)
 }
 function clearGraph(){
  if(!graph)return
  scene.remove(graph.model);release(graph.model)
  graph=null;root.visible=true
  canvas.parentElement.querySelector('#surfaceLegend').hidden=true
 }
 function mode(value,keepView=false,field){
  stopPointers()
  canvas.style.cursor=''
  clearGraph()
  if(plane)slice(null)
  cam=bench&&value==='top'?survey.camera:perspective
  perspective.fov=bench&&value==='follow'?43:36
  if(bench)canvas.parentElement.dataset.eyeMode=value
  showBands=value==='layers'
  cut=value==='ore'
  if(editor)editor.view(cut)
  follow=value==='follow'&&!!ship
  if(world){
   world.material.transparent=cut;world.material.opacity=cut?.19:1;world.material.depthWrite=!cut
   ores.visible=cut
   const grid=root.getObjectByName('floorGrid')
   if(grid)grid.visible=cut
   target=v(...g.mid);unit=g.span
  }
  generated?.mode(cut)
  if(bench&&value==='surface'&&field){
   const caption=canvas.parentElement.querySelector('#surfaceLegend')
   graph=fieldSurface(field,caption)
   caption.hidden=false;root.visible=false;scene.add(graph.model)
   target=graph.target;unit=graph.span;angle=.45;elev=.695;zoom=1;pan.set(0,0,0)
   draw();return
  }
  if(keepView){draw();return}
  pivot=false
  if(value==='scene'&&g.site.manifest?.auto_photo){
   angle=-.78;elev=.59;zoom=1.24;pan.set(0,0,0);draw()
  }else reset(value==='top')
  if(showBands){elev=.38;draw()}else if(cut){if(bench)angle=.39;elev=editor?.88:bench?.49:.28;draw()}else if(follow){followAngle();draw()}
 }
 async function landscape(data,b,asset,showOre=false,points=[]){
  const n=wipe();g=data;unit=g.span;target=v(...g.mid)
  flightCeiling=undefined
  world=terrain(g);world.visible=false;ores=new T.Group();ores.visible=false
  if(bench&&g.site.id==='asset_fa7000000008'&&g.site.scene?.meshURL==='/outcrop/rock.bin'){
   localContext().then(background=>{
    if(dead||n!==token){background.geometry.dispose();background.material.map.dispose();background.material.dispose();return}
    region=background;root.add(region);draw()
   }).catch(()=>{/* The measured area is usable even without the regional overview. */})
  }
  generated=worldView({canvas,root,world,g,draw,release,
   onSurface(heights,shape,land){
    if(n!==token||dead)return
    if(g.site.scene.meshURL&&!g.site.manifest?.visual_key)closeSurveyGaps(land,world)
    profile=sectionRim(g,heights,shape,land)
    if(b.geology?.length)strata(b.geology,false)
   },
   onWorldMode(value,photo){
    if(n!==token||dead)return
    worldMode=value
    if(bands)bands.visible=!cut&&worldMode==='scene'&&(!photo||showBands)
   },
   near(point){
   if(cut||showBands||cam.isOrthographicCamera)mode('scene')
   follow=false;pivot=false;elev=.63
   const [cx,cy]=point||g.mid
   pan.set(cx-g.mid[0],cy-g.mid[1],0)
   // Approach from the downhill side, leaving the surface visible on steep sites.
   let best=Infinity
   for(let i=0;i<12;i++){
    const a=.72+i*Math.PI/6
    let score=0
    for(const d of [.08,.16,.26,.36]){
     const z=g.ground(cx+Math.sin(a)*d*g.dx,cy-Math.cos(a)*d*g.dy)
     score+=Number.isFinite(z)?z:g.max
    }
    if(score<best){angle=a;best=score}
   }
   if(generated?.photo){
    const span=Math.min(g.dx,g.dy)
    const base=g.bed(cx,cy)
    // Look across the slope from a real gap instead of aiming straight
    // up the steepest hill. Keep the camera above the measured envelope.
    for(let i=0;i<16;i++){
     const a=angle+1.54-i*.12
     const z=g.ground(cx+Math.sin(a)*.125*span,cy-Math.cos(a)*.125*span)
     if(Number.isFinite(z)&&z<base+18){angle=a;break}
    }
    elev=point?.38:.45
   }
   const r=fitTerrain().radius
   zoom=Math.max(2.6,r/clamp(.34*Math.min(g.dx,g.dy),22,point?68:90))
   draw()
  }})
  root.add(world,ores);gridFloor(g.mid[0],g.mid[1],g.min-.1*unit)
  root.getObjectByName('floorGrid').visible=false
  minerals(b.ore_bodies)
  plan(points,b)
  await generated?.ready
  if(n!==token||dead)return
  mode(showOre?'ore':'scene')
  if(asset){
   const model=await craft(asset)
   if(n!==token||dead){release(model);return}
   if(bench){
    portrait=null
    try{portrait=airframePortrait(renderer,model)}catch(error){console.warn('机型预览不可用',error)}
   }
   ship=new T.Group();ship.add(model);root.add(ship)
   alt=Math.max(.04,...new T.Box3().setFromObject(ship).getSize(v()).toArray())
   locate(launchPoint(b,g))
  }
 }
 // Keep planned routes and sampled tracks independent. While a layer is off
 // new telemetry updates only its source, without building any line meshes.
 function pathLayer(planned){
  let show=false,lines=[],group,heads=[]
  function head(i,index,position){
   const h=heads[i]??={index,position}
   const mesh=h.mesh
   if(mesh){
    const geometry=mesh.geometry,xyz=geometry.attributes.position
    if(h.index!=null&&h.index!==index){
     xyz.setXYZ(h.index,...lines[i][h.index])
     xyz.addUpdateRange(3*h.index,3)
    }
    xyz.setXYZ(index,position.x,position.y,position.z)
    xyz.addUpdateRange(3*index,3)
    // A hidden/cullable track may skip its GPU upload for many frames.
    if(xyz.updateRanges.length>8){xyz.clearUpdateRanges();xyz.addUpdateRange(0,xyz.array.length)}
    xyz.needsUpdate=true
    geometry.setDrawRange(0,index+1)
   }
   h.index=index;h.position=position
  }
  function refresh(){
   if(group){root.remove(group);release(group);group=null;heads.forEach(h=>h.mesh=null)}
   if(!show||!lines.length)return
   group=new T.Group()
   group.name=planned?'plannedRoutes':'flightTracks'
   root.add(group)
   lines.forEach((points,i)=>{
    if(!points?.length||points.some(p=>!p.every(Number.isFinite)))return
    const color=lines.length>1?fleetColors[i]:planned?0xffca65:0x5affd3
    if(!planned){
     if(points.length>1){
      const mesh=line(points,color)
      group.add(mesh)
      const h=heads[i]??={}
      h.mesh=mesh
      if(h.position)head(i,h.index,h.position)
     }
     return
    }
    const geometry=new T.BufferGeometry().setFromPoints(points.map(p=>v(...p)))
    const path=new T.Line(geometry,new T.LineDashedMaterial({color,dashSize:unit*.021,gapSize:unit*.009}))
    path.computeLineDistances()
    group.add(path)
    for(const point of [points[0],points.at(-1)]){
     const marker=new T.Mesh(new T.SphereGeometry(unit*.008),new T.MeshBasicMaterial({color}))
     marker.position.fromArray(point);group.add(marker)
    }
   })
  }
  return {
   head,
   set(data){lines=data;heads=[];refresh()},
   toggle(value){if(typeof value==='boolean'&&show!==value){show=value;refresh()}},
   clear(){lines=[];heads=[];group=null}
  }
 }
 const routes=pathLayer(true),trails=pathLayer(false)
 function paths({plan,track}){
  routes.toggle(plan);trails.toggle(track);draw()
 }
 function plan(points,b){
  fit=null
  if(canvas.id==='benchCanvas'){
   const level=Math.max(launchPoint(b,g)[2],g.max+b.drone.terrain_tracking_clearance_m)
   flightCeiling=Number.isFinite(level)?level:undefined
  }else if(points.length)flightCeiling=points.reduce((hi,p)=>Number.isFinite(p[2])?Math.max(hi,p[2]):hi,g.max)
  routes.set(points.length?[points]:[])
 }
 let members=[]
 let motionLines
 const tempPoint=v(),tempAttitude=new T.Quaternion()
 const motion=flightMotion(planes=>{
  motionLines=null
  fleet(planes)
 },(lines,t)=>{
  if(!ship)return
  if(motionLines!==lines){
   motionLines=lines
   // Immutable, completed part of each track plus a short dynamic tail.
   // Only move its last vertex between updates, never reveal future samples.
   trails.set(lines.map(p=>{
    const past=p.history?.slice(0,-1)||[]
    p.offset=past.length
    return past.concat(p.poses.map(row=>row.slice(1,4)))
   }))
  }
  lines.forEach(({poses,index,offset},i)=>{
   const model=i?members[i-1]:ship
   const a=poses[index-1],b=poses[index],u=clamp((t-a[0])/(b[0]-a[0]),0,1)
   model.position.fromArray(a,1).lerp(tempPoint.fromArray(b,1),u)
   if(a.length===8&&b.length===8){
    model.quaternion.fromArray(a,4).normalize().slerp(tempAttitude.fromArray(b,4).normalize(),u)
   }else if(a[1]!==b[1]||a[2]!==b[2])model.rotation.z=Math.atan2(b[2]-a[2],b[1]-a[1])
   if(flightCeiling!=null&&model.position.z>flightCeiling)flightCeiling=model.position.z+3
   trails.head(i,offset+index,model.position)
  })
  if(!cut&&!showBands&&!graph)draw()
 })
 function fleet(planes,planned=false){
  if(!ship||!planes?.length)return
  const lines=planes.map(p=>p.trajectory)
  if(planned)routes.set(lines)
  else trails.set(lines)
  planes.forEach((p,i)=>{
   if(!i)positionAircraft(p.position,planned?null:p.trajectory,p.orientation_xyzw)
   else{
    if(!members[i-1]){members[i-1]=ship.clone();root.add(members[i-1])}
    const member=members[i-1]
    member.position.fromArray(p.position)
    if(p.orientation_xyzw)member.quaternion.fromArray(p.orientation_xyzw)
   }
  })
  draw()
 }
 function locate(pos,trail,quaternion){
  trails.set(trail?.length?[trail]:[])
  positionAircraft(pos,trail,quaternion)
  draw()
 }
 function positionAircraft(pos,trail,quaternion){
  if(ship)ship.position.fromArray(pos)
  if(flightCeiling!=null&&pos[2]>flightCeiling)flightCeiling=pos[2]+3
  if(anchor){release(anchor);root.remove(anchor);anchor=null}
  const surface=g?.ground(...pos)
  if(canvas.id==='inspectCanvas'&&!trail&&ship&&Number.isFinite(surface)){
   anchor=new T.Group()
   const ring=new T.Mesh(new T.RingGeometry(unit*.023,unit*.028,56),new T.MeshBasicMaterial({color:0xffc065,side:T.DoubleSide,depthTest:false,depthWrite:false,transparent:true}))
   ring.position.set(pos[0],pos[1],surface+.04)
   ring.renderOrder=5
   anchor.add(ring,line([[pos[0],pos[1],surface],pos],0xffc065,.93));root.add(anchor)
  }
  if(trail?.length>1){
   const p=trail.at(-2)
   if(ship)ship.rotation.z=Math.atan2(pos[1]-p[1],pos[0]-p[0])
  }
  if(ship&&quaternion)ship.quaternion.fromArray(quaternion)
 }
 function pick(e){
  if(!g||!world||cut)return
  const rect=canvas.getBoundingClientRect()
  const ray=new T.Raycaster()
  ray.setFromCamera(new T.Vector2(2*(e.clientX-rect.left)/rect.width-1,1-2*(e.clientY-rect.top)/rect.height),cam)
  const surface=generated?.pick()||world
  let hit=ray.intersectObject(surface,surface.isGroup===true)[0]
  if(!hit&&g.site.scene.meshURL&&worldMode==='scene')hit=ray.intersectObject(world,false)[0]
  if(!hit)return
  const {x,y}=hit.point,h=g.ground(x,y)
  if(Number.isFinite(h))return [x,y,h]
 }
 function strata(rows,open=true){
  if(!g||!rows?.length||!profile)return
  const signature=JSON.stringify(rows.map(r=>[r.top_depth_m,r.bottom_depth_m,r.color]))
  if(bands?.userData.signature===signature){
   if(open&&(!showBands||worldMode!=='scene'))mode('layers')
   return
  }
  if(bands){release(bands);root.remove(bands)}
  bands=layerMesh(g,rows,profile)
  bands.userData.signature=signature
  root.add(bands);bands.visible=!cut&&worldMode==='scene'&&(!generated?.photo||showBands)
  if(open)mode('layers',showBands)
 }
 function top(){
  if(cut)reset(true)
  else mode('top')
 }
 function focusOre(index){
  const mesh=ores.children[index]
  if(!mesh)return
  pan.copy(mesh.position).sub(target)
  zoom=clamp(unit/(Math.max(...mesh.scale.toArray())*5),1,12)
  draw()
 }
 return {get portrait(){return portrait},trackPlane(i){tracked=i;if(follow)followAngle();draw()},plan,paths,focusOre,top,editOres(fn){editor=fn;oreMoveEnabled=true;selected=0},moveOres,highlight,slice,fleet,strata,pick,vehicle,landscape,mode,locate,minerals,reset,magnify,readings,contour(on){if(world)world.userData.contour.value=on?1:0;draw()},
  motion,
  destroy(){dead=true;window.removeEventListener('blur',blur);modes.destroy();wipe();obs.disconnect();renderer.dispose();renderer.forceContextLoss()}}
}

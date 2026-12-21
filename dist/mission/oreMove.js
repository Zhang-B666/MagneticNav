import {Vector3} from 'three'
import {bodyPositionIssue} from './resources.js'

export function paintOre(mesh,selected,g){
 const invalid=bodyPositionIssue(g,mesh.position.toArray())
 mesh.material.color.set(invalid?0xff5863:selected?0x50ffe2:0xff963b)
 mesh.material.emissive.set(invalid?0xb81925:selected?0x078a78:0xa73808)
}

// Directions are in screen pixels; convert a drag back to metres at the
// selected centre. Give a nearly end-on or overlapping axis its own handle.
export function axisGuides(cam,pos,height){
 const p=pos.clone().applyMatrix4(cam.matrixWorldInverse)
 const px=height*.5*cam.projectionMatrix.elements[5]/-p.z
 const used=[]
 for(let i=0;i<3;i++){
  const d=new Vector3().setComponent(i,1).transformDirection(cam.matrixWorldInverse)
  let x=d.x-d.z*p.x/p.z,y=-d.y+d.z*p.y/p.z,len=Math.hypot(x,y),depthChange=d.z/p.z
  const free=(x,y)=>used.every(a=>a.x*x+a.y*y<.8)
  if(len<.32||!free(x/len,y/len)){
   // Choose a free direction, preferring up for the elevation control.
   for(const angle of [-.5,-.25,-.75,0,.25,.75,1,.5]){
    x=Math.cos(angle*Math.PI);y=Math.sin(angle*Math.PI)
    if(free(x,y))break
   }
   len=1;depthChange=0
  }
  used.push({index:i,x:x/len,y:y/len,step:1/(px*len),depthChange})
 }
 return used
}

export function oreHandles(canvas,cam,begin){
 let box
 function create(){
  box=document.createElement('div')
  box.className='oreAxes'
  for(const name of ['东','北','上']){
   const button=document.createElement('button')
   button.type='button'
   button.textContent=name
   button.title='沿'+name+'向拖动，仅改变'+(name==='上'?'高程':name+'向坐标')
   button.dataset.axis=box.children.length
   button.onpointerdown=e=>begin(e,button.guide)
   box.append(button)
  }
  canvas.parentElement.append(box)
 }
 return {
  update(mesh){
   const p=mesh?.position.clone().project(cam)
   if(!p||p.z<-1||p.z>1){if(box)box.hidden=true;return}
   if(!box)create()
   box.hidden=false
   const w=canvas.clientWidth,h=canvas.clientHeight
   box.style.left=(1+p.x)*w/2+'px';box.style.top=(1-p.y)*h/2+'px'
   for(const guide of axisGuides(cam,mesh.position,h)){
    const btn=box.children[guide.index]
    btn.guide=guide
    const arm=Math.max(...mesh.scale.toArray())*.55/guide.step+28
    btn.style.setProperty('--rot',Math.atan2(guide.y,guide.x)+'rad')
    btn.style.setProperty('--arm',Math.max(57,Math.min(108,arm))+'px')
   }
  },
  clear(){box?.remove();box=null}
 }
}

// Invert the perspective divide so the handle stays under the cursor.
// At a vanishing point, continue along the tangent instead of crossing
// infinity and teleporting to the opposite side of the scene.
function perspective(ratio){
 return ratio<=.5?1/(1-ratio):4-1/ratio
}

// Horizontal translation stays on the initial altitude plane, including
// outside the grid. The editor keeps invalid positions for correction.
export function oreTranslation(cam,height,position,event,rayAt,axis){
 const start=position.clone(),{clientX:x,clientY:y}=event
 const focalPixels=cam.projectionMatrix.elements[5]*height/2
 const step=-start.clone().applyMatrix4(cam.matrixWorldInverse).z/focalPixels
 if(!axis&&event.shiftKey)axis={index:2,x:0,y:-1,step,depthChange:0}
 if(axis)return e=>{
  const metres=((e.clientX-x)*axis.x+(e.clientY-y)*axis.y)*axis.step
  const delta=metres*perspective(metres*axis.depthChange)
  return start.clone().setComponent(axis.index,start.getComponent(axis.index)+delta)
 }
 const right=new Vector3().setFromMatrixColumn(cam.matrixWorld,0)
 const up=new Vector3().setFromMatrixColumn(cam.matrixWorld,1)
 const ray=rayAt(event),dz=start.z-ray.origin.z
 if(Math.abs(ray.direction.z)>.16&&ray.direction.z*dz>0){
  const origin=ray.direction.clone().multiplyScalar(dz/ray.direction.z)
  const pixel=origin.dot(cam.getWorldDirection(new Vector3()))/focalPixels
  return e=>{
   const offset=right.clone().multiplyScalar((e.clientX-x)*pixel).addScaledVector(up,(y-e.clientY)*pixel)
   const ratio=-offset.z/dz
   return offset.addScaledVector(origin,ratio).multiplyScalar(perspective(ratio)).add(start).setZ(start.z)
  }
 }
 // From an edge-on view the horizontal plane becomes singular. Use compass
 // directions for both screen axes so that movement remains controllable.
 right.setZ(0).normalize()
 const forward=new Vector3(-right.y,right.x,0)
 return e=>start.clone().addScaledVector(right,(e.clientX-x)*step).addScaledVector(forward,(y-e.clientY)*step)
}

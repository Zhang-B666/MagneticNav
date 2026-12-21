import * as T from 'three'
import {V,C,group,solid,flat,mesh,tau,clamp,painted} from './scenery.js'
export const hues=['#ffcb54','#ff764c','#67ffbb','#69ccff']
export function beam(g,a,b,r,color,opts={}){
 const v=b.clone().sub(a),mid=b.clone().add(a).multiplyScalar(.5)
 let m=mesh(g,new T.CylinderGeometry(r,r,v.length(),12),color.isMaterial?color:flat(color,opts),...mid.toArray(),false)
 m.quaternion.setFromUnitVectors(V(0,1,0),v.normalize());return m
}
function rounded(x,y,z,bevel){
 const geo=new T.BoxGeometry(x,y,z,8,8,8),v=geo.attributes.position
 const h=V(x/2-bevel,y/2-bevel,z/2-bevel)
 for(let i=0;i<v.count;i++){
  const p=V().fromBufferAttribute(v,i),a=p.clone().clamp(h.clone().negate(),h)
  v.setXYZ(i,...a.add(p.sub(a).normalize().multiplyScalar(bevel)).toArray())
 }
 geo.computeVertexNormals();return geo
}
export function aircraft(parent,index,arms,studio=false){
 const g=group(parent),main=group(g),array=group(g),motors=[],pads=[]
 const charcoal=solid(0x19242d,{metalness:.42,roughness:.38}),rubber=solid(0x10161c),ivory=solid(0xf5f4eb,{metalness:.18,roughness:.25}),
 alloy=solid(0x778590,{metalness:.58,roughness:.25}),paint=solid(index?0xff6e21:0x038f99,{roughness:.38}),led=flat(index?0xffaa2e:0x52ffeb),glass=solid(0x143354,{metalness:.67,roughness:.13,emissive:0x0b263a})
 const carbon=painted(128,128,g=>{
  for(let i=0;i<16;i++)for(let j=0;j<16;j++){g.fillStyle=(i+j)%2?'#29323c':'#3e4c55';g.fillRect(i*8,j*8,8,8)}
 });carbon.repeat.set(5,1)
 let weave=solid(0xffffff,{map:carbon,metalness:.35,roughness:.43})
 function block(g,m,p,d,k=.003){return mesh(g,rounded(...d,Math.min(k,Math.min(...d)*.47)),m,...p,false)}
 function cyl(g,m,p,r,h,r2=r){return mesh(g,new T.CylinderGeometry(r,r2,h,28).rotateX(Math.PI/2),m,...p,false)}
 const decal=painted(512,192,(q,w,h)=>{q.clearRect(0,0,w,h);q.fillStyle='#193345';q.font='bold 70px Arial';q.textAlign='center';q.fillText('AERO   0'+(index+1),256,110);q.fillStyle='#ef6a29';q.fillRect(37,135,434,7)})
 let decalMesh=mesh(main,new T.PlaneGeometry(.102,.04),flat(0xffffff,{map:decal,transparent:true}),-.014,0,.048,false)
 block(main,charcoal,[-.018,0,.002],[.215,.112,.075],.029)
 block(main,ivory,[-.013,0,.025],[.22,.123,.044],.019)
 block(main,rubber,[-.023,0,-.023],[.13,.093,.03],.01)
 block(main,paint,[.065,0,.042],[.019,.117,.012],.004)
 block(main,led,[-.122,0,.016],[.006,.067,.009])
 for(let i=-4;i<=4;i++)block(main,charcoal,[-.091,.008*i,.047],[.022,.0035,.003],.001)
 for(let j of [-1,1]){
  block(main,alloy,[-.039,j*.049,.046],[.066,.009,.003])
  for(let k=0;k<7;k++)block(main,rubber,[-.075+.009*k,j*.055,.002],[.004,.006,.012])
  for(let i of [-1,1]){
    let x=i*.146-.012,y=j*.147
    let root=V(i*.052-.014,j*.043,0),end=V(x,y,.009),mid=root.clone().lerp(end,.5)
    let arm=block(main,weave,mid.toArray(),[root.distanceTo(end),.029,.022],.009)
    arm.rotation.z=Math.atan2(y-root.y,x-root.x)
    let collar=block(main,ivory,root.lerp(end,.72).toArray(),[.047,.033,.026],.008);collar.rotation.z=arm.rotation.z
    cyl(main,paint,[x,y,.009],.024,.034,.022)
    cyl(main,rubber,[x,y,.03],.022,.014)
    cyl(main,alloy,[x,y,.043],.018,.012)
    cyl(main,led,[x,y,-.007],.018,.006)
    beam(main,V(x,y,.005),V(x-.016,y+j*.012,-.084),.0064,charcoal)
    block(main,rubber,[x-.016,y+j*.012,-.084],[.036,.018,.009])
    let prop=group(main,x,y,.051),dir=i*j
    motors.push({prop,dir})
    cyl(prop,alloy,[0,0,.004],.01,.011)
    for(let k of [-1,1]){
     let blade=block(prop,charcoal,[k*.062,.005*k,0],[.109,.018,.004]);blade.rotation.x=.176*k;blade.rotation.z=.082
     block(prop,ivory,[k*.114,.009*k,0],[.009,.017,.004])
    }
    const disk=mesh(main,new T.CircleGeometry(.119,52),flat(0x94adbe,{opacity:studio?.04:.21,transparent:true,depthWrite:false,side:T.DoubleSide}),x,y,.052,false)
    mesh(main,new T.RingGeometry(.111,.116,60),flat(0xe5f4fc,{opacity:.27,transparent:true,depthWrite:false,side:T.DoubleSide}),x,y,.052,false)
  }
 }
 const cam=group(main,.075,0,-.044)
 block(cam,alloy,[0,0,0],[.061,.069,.058],.016)
 block(cam,rubber,[.02,0,0],[.029,.062,.054],.009)
 for(let [x,r,m] of [[.033,.025,charcoal],[.037,.022,alloy],[.041,.019,rubber],[.044,.014,glass],[.045,.008,rubber]])cyl(cam,m,[x,0,0],r,.005).rotation.y=Math.PI/2
 for(let i=0;i<2;i++){let lens=cyl(main,rubber,[.095,i?.036:-.036,.023],.009,.007);lens.rotation.y=Math.PI/2}
 const nodes=arms.map((coords,j)=>{
  let tip=V(...coords),hue=hues[j],node=group(array,...coords)
  if(j){
   const base=V().lerp(tip,.08)
   beam(array,base,tip,.007,alloy)
   beam(array,base,tip.clone().multiplyScalar(.906),.0076,weave)
   for(let u of [.185,.765,.901])beam(array,tip.clone().multiplyScalar(u),tip.clone().multiplyScalar(u+.025),.0093,solid(0xf4bc33))
  }
  let led=flat(hue)
  if(j){let capsule=group(node);capsule.quaternion.setFromUnitVectors(V(0,0,1),tip.clone().normalize())
   cyl(capsule,ivory,[0,0,0],.023,.071);cyl(capsule,charcoal,[0,0,-.028],.025,.013)
   cyl(capsule,led,[0,0,.022],.024,.009);cyl(capsule,alloy,[0,0,.038],.017,.009)
  }
  let marker=group(node)
  for(let k=0;k<2;k++){
   let o=mesh(marker,new T.TorusGeometry(.048+k*.02,.0014,5,48),flat(hue,{transparent:true,opacity:k?.43:.89,depthTest:false,depthWrite:false}),0,0,0,false)
   o.renderOrder=8
  }
  let dot=mesh(marker,new T.SphereGeometry(.009,16,10),flat(hue,{transparent:true,depthTest:false,depthWrite:false}),0,0,0,false);dot.renderOrder=9
  pads.push(marker)
  return node
 })
 function tick(t,camera,highlight=true){
   for(let {prop,dir} of motors)prop.rotation.z=dir*(t*(studio?2.8:46)+.77)
   for(let k=0;k<pads.length;k++){
    let p=pads[k];p.visible=highlight
    if(highlight){
     p.quaternion.copy(g.getWorldQuaternion(new T.Quaternion()).invert()).multiply(camera.quaternion)
     p.scale.setScalar(.87+.12*Math.sin(t*4+k))
    }
   }
 }
 return {g,main,nodes,pads,array,tick}
}


import * as T from 'three'
const V=(...a)=>new T.Vector3(...a),pi=Math.PI
export function assemble(info,explode=false,bodyModel=null){
 const a=info.assembly,plane=a.frame==='wing',heavy=['m350','m400'].includes(a.frame)
 const [l,w,h]=info.dimensions_m,r=info.rotor_span_m,k=plane?l:r
 const root=new T.Group()
 const mat=(color,metalness=.18,roughness=.49)=>new T.MeshStandardMaterial({color,metalness,roughness})
 const shell=mat(info.color),edge=mat(0x909da5,.52),dark=mat(0x232d35),carbon=mat(0x142027),signal=mat(0xefad43),mint=mat(0x5be3c6),ceramic=mat(0xe6ece7)
 function part(geo,m,pos,parent=root){
  const obj=new T.Mesh(geo,m);obj.position.fromArray(pos);parent.add(obj);return obj
 }
 function box(m,p,size,parent=root){
  const geo=new T.BoxGeometry(...size,5,5,5),xyz=geo.attributes.position
  const b=V(...size).multiplyScalar(.5),rad=.22*Math.min(...size)
  b.addScalar(-rad)
  for(let i=0;i<xyz.count;i++){
   const u=V().fromBufferAttribute(xyz,i),j=u.clone().clamp(b.clone().negate(),b)
   xyz.setXYZ(i,...j.add(u.sub(j).normalize().multiplyScalar(rad)).toArray())
  }
  geo.computeVertexNormals();return part(geo,m,p,parent)
 }
 function ell(m,p,d,parent=root){
  const o=part(new T.SphereGeometry(1,32,16),m,p,parent);o.scale.set(...d);return o
 }
 function rod(m,p,q,size,parent=root){
  const v=V(...p),u=V(...q),dir=u.clone().sub(v)
  if(dir.length()<.00001)return
  const o=part(new T.CylinderGeometry(size,size,dir.length(),18),m,v.lerp(u,.5).toArray(),parent)
  o.quaternion.setFromUnitVectors(V(0,1,0),dir.normalize());return o
 }
 function plate(m,path,z,d,parent=root){
  const s=new T.Shape(path.map(p=>new T.Vector2(...p)))
  s.closePath()
  return part(new T.ExtrudeGeometry(s,{depth:d,bevelSize:d*.2,bevelThickness:d*.2,bevelSegments:2}),m,[0,0,z],parent)
 }
 const e=explode?k*.34:0
 const bodyL=plane?l*.94:l*(heavy?.48:.55),bodyW=plane?w:w*(heavy?.34:.41),bodyH=h*(heavy?.28:.4)
 if(bodyModel)root.add(bodyModel)
 else if(plane){
  ell(shell,[0,0,0],[l*.5,w*.5,h*.47]);ell(dark,[l*.22,0,h*.32],[l*.16,w*.42,h*.27])
  for(const sign of [-1,1]){
   const end=sign*a.size/2,bias=a.prop==='delta'?-.29:a.prop==='dolphin'?.09:0
   plate(shell,[[.16*l,0],[(bias+.10)*l,end],[(bias-.04)*l,end],[-.21*l,0]],e,.025*l)
   plate(signal,[[(bias+.1)*l,end],[(bias+.104)*l,end*.94],[(bias-.052)*l,end*.94],[(bias-.04)*l,end]],e+.026*l,.003*l)
   box(shell,[-.38*l,sign*.09*l,.068*l],[.18*l,.018*l,.22*l]).rotation.x=-sign*.48
  }
  box(dark,[-.46*l,0,0],[.075*l,.12*l,.1*l]);ell(carbon,[-.51*l,0,0],[.018*l,.17*l,.012*l])
 }else{
  box(dark,[0,0,0],[bodyL,bodyW,bodyH])
  box(shell,[.035*bodyL,0,bodyH*.44],[bodyL*.96,bodyW*1.04,bodyH*.41])
  box(carbon,[.12*bodyL,0,bodyH*.64],[bodyL*.48,bodyW*.68,bodyH*.08])
  box(mint,[.26*bodyL,0,bodyH*.69],[bodyL*.09,bodyW*.57,bodyH*.04])
  for(const side of [-1,1]){
   for(const dir of [-1,1]){
    const p=[bodyL*.28*dir,bodyW*.3*side,0],q=info.dynamics?[r*dir/Math.sqrt(8),r*side/Math.sqrt(8),0]:[r*.38*dir,r*.325*side,.024*k*dir]
    rod(carbon,p,q,k*.019);rod(edge,p,p.map((t,i)=>t+(q[i]-t)*.36),k*.024)
    rod(dark,q,[q[0],q[1],q[2]+.072*k],k*.044)
    rod(dir===1?mint:signal,[q[0],q[1],q[2]+k*.014],[q[0],q[1],q[2]+k*.028],.045*k)
    const rotor=new T.Group();rotor.position.set(q[0],q[1],q[2]+k*.085+e)
    rotor.rotation.z=(side*dir)*.61+dir*.34;root.add(rotor)
    const n=a.prop==='triple'?3:2,t=a.size/2
    for(let j=0;j<n;j++){
     const blade=new T.Group();blade.rotation.z=j*2*pi/n;rotor.add(blade)
     const sweep=a.prop==='2112'?.20:.075
     plate(carbon,[[0,0],[.22*t,.076*t],[.89*t,(sweep+.015)*t],[t,sweep*t],[.92*t,(sweep-.065)*t],[.32*t,-.064*t],[0,-.025*t]],0,k*.005,blade)
     plate(a.prop==='2112'||a.prop==='apc'?signal:ceramic,[[.91*t,(sweep+.008)*t],[.95*t,(sweep+.003)*t],[.96*t,(sweep-.03)*t],[.91*t,(sweep-.045)*t]],k*.006,k*.001,blade)
    }
    rod(edge,[0,0,-.018*k],[0,0,.021*k],.023*k,rotor)
   }
   const foot=[0,side*w*.25,-h*.7]
   for(const dir of [-1,1])rod(dark,[dir*.22*bodyL,side*bodyW*.36,-.02*k],[dir*.1*bodyL,foot[1],foot[2]],k*.011)
   rod(carbon,[-bodyL*.53,foot[1],foot[2]],[bodyL*.53,foot[1],foot[2]],.014*k)
   const by=side*bodyW*.252
   box(edge,[-bodyL*.41-e,by,.03*bodyH],[bodyL*.36,bodyW*.45,bodyH*.84])
   box(dark,[-bodyL*.53-e,by,bodyH*.36],[bodyL*.12,bodyW*.32,bodyH*.16])
   if(heavy){
    rod(carbon,[.05*k,by,.05*k],[.05*k,by,h*.29],.009*k)
    rod(ceramic,[.05*k,by,h*.26],[.05*k,by,h*.30],.033*k)
    for(let i=0;i<6;i++)box(carbon,[(i-2.5)*.027*k,side*bodyW*.511,.01*k],[.014*k,.005*k,.04*k])
   }
  }
  box(dark,[bodyL*.4,0,-bodyH*.79],[.085*k,.116*k,.083*k])
  for(const y of [-.025,.025])rod(edge,[bodyL*.4,y*k,-bodyH*.79],[bodyL*.4+k*.055,y*k,-bodyH*.79],.019*k)
 }
 const payload=new T.Group();root.add(payload);payload.position.z=-e
 const [x,y,z]=a.offset
 if(a.mount==='sling'){
  for(const dir of [-1,1])rod(edge,[dir*bodyL*.21,0,-.3*bodyH],[x+dir*.06*k,y,z],k*.0028,payload)
 }else rod(dark,[0,0,0],[x,y,z],.011*k,payload)
 if(a.instrument==='array'){
  for(const axis of [[1,0,0],[0,1,0],[0,0,1]]){
   const p=[x,y,z].map((v,i)=>v+a.spacing*axis[i])
   rod(dark,[x,y,z],p,.009*k,payload)
   rod(ceramic,p,p.map((t,i)=>t+.075*k*axis[i]),.021*k,payload)
   rod(signal,p,p.map((t,i)=>t+.012*k*axis[i]),.022*k,payload)
  }
 }else if(a.instrument==='magarrow'){
  ell(ceramic,[x,y,z],[.49,.048,.06],payload)
  for(const f of [-1,1])rod(signal,[x+f*.26,y,z],[x+f*.30,y,z],.052,payload)
  box(signal,[x-.37,y,z+.043],[.13,.012,.12],payload)
 }else{
  box(dark,[0,0,-.58*bodyH],[bodyL*.56,bodyW*.43,bodyH*.29],payload)
  const len=a.instrument==='gem'?.161:.11,rad=a.instrument==='gem'?.032:.022
  rod(ceramic,[x-len/2,y,z],[x+len/2,y,z],rad,payload)
  rod(signal,[x+.24*len,y,z],[x+.31*len,y,z],rad*1.04,payload)
 }
 return root
}

// Flight hardware and materials from the Wavefront production scene.
import * as T from 'three'
import {mergeGeometries} from '../vendor/utils/BufferGeometryUtils.js'
const pi=Math.PI,V=(...a)=>new T.Vector3(...a)
const G=g=>{let o=new T.Group();g.add(o);return o}
const paint=(color,opts={})=>new T.MeshBasicMaterial({color,...opts})
const mesh=(geo,mat,p)=>{let o=new T.Mesh(geo,mat);p.add(o);return o}
function batch(deck){
 const batches=new Map()
 for(const part of deck.children.slice()){
   if(!part.isMesh||part.material.transparent||!part.geometry.index)continue
   part.updateMatrix()
   if(!batches.has(part.material))batches.set(part.material,[])
   batches.get(part.material).push(part)
 }
 for(const [material,parts] of batches){
   if(parts.length<2)continue
   const geometry=mergeGeometries(parts.map(p=>p.geometry.clone().applyMatrix4(p.matrix)))
   if(geometry){deck.remove(...parts);mesh(geometry,material,deck)}
 }
}
export function createFleet(scene){
const main=new T.Group(),hi=G(main)
hi.name='deck'
function surface(c,r=.56,k=.15){return new T.MeshStandardMaterial({color:c,roughness:r,metalness:k})}
const shell=surface(0x505152,.5,.32),grip=surface(0x232428,.77,.12),al=surface(0x99948e,.34,.81),joint=surface(0x37373b,.32,.42),dark=surface(0x111214,.61,.16),black=surface(0x050609,.45,.22),rim=surface(0xb69868,.32,.78),bronze=surface(0xd38536,.39,.5),white=surface(0xbcbaba,.48,.27),lens=surface(0x091922,.116,.8),chip=surface(0x334555,.12,.42)
shell.name='paint';white.name='paint';bronze.name='paint';joint.name='accent';rim.name='trim'
const green=paint(0x8fffb8),red=paint(0xff5c3f),led=paint(0xffe6ab)
function tex(w,h,fn){let c=document.createElement('canvas');c.width=w;c.height=h;fn(c.getContext('2d'),w,h);let a=new T.CanvasTexture(c);a.colorSpace=T.SRGBColorSpace;a.wrapS=a.wrapT=T.RepeatWrapping;a.anisotropy=8;return a}
const weave=tex(128,128,g=>{for(let i=0;i<32;i++)for(let j=0;j<32;j++){g.fillStyle=(i+j)%4<2?'#323230':'#1e1e1f';g.fillRect(4*i,4*j,4,4);g.fillStyle='#414142';g.fillRect(4*i,4*j,3,1)}});weave.repeat.set(4,11)
let carbon=surface(0xffffff,.36,.34);carbon.map=weave;carbon.bumpMap=weave;carbon.bumpScale=.00015
const env=tex(512,256,(c,w,h)=>{let g=c.createLinearGradient(0,0,0,h);for(let [u,m] of [[0,'#80a6d5'],[.34,'#e2ebfb'],[.49,'#fff0d3'],[.52,'#4f4333'],[.76,'#827467'],[1,'#39312f']])g.addColorStop(u,m);c.fillStyle=g;c.fillRect(0,0,w,h);c.fillStyle='#fff';c.fillRect(55,26,72,76);c.fillRect(301,67,20,44)})
env.mapping=T.EquirectangularReflectionMapping
for(let m of [shell,grip,al,joint,dark,black,rim,bronze,white,lens,chip,carbon]){m.envMap=env;m.envMapIntensity=.69}
function part(a,m,g,p){let o=mesh(g,m,a);o.position.set(...p);return o}
function b(m,p,d,k=.002,a=hi){
 let g=new T.BoxGeometry(...d,6,6,6),v=g.attributes.position
 k=Math.min(...d.map(x=>x*.48),k)
 let h=V(...d).multiplyScalar(.5).subScalar(k)
 for(let i=0;i<v.count;i++){let P=V().fromBufferAttribute(v,i),r=P.clone().clamp(h.clone().negate(),h);v.setXYZ(i,...r.add(P.sub(r).normalize().multiplyScalar(k)).toArray())}
 g.computeVertexNormals();return part(a,m,g,p)
}
function c(m,p,r,h,ax='z',a=hi,r2=r,n=32){let o=part(a,m,new T.CylinderGeometry(r,r2,h,n),p);if(ax=='z')o.rotation.x=pi/2;if(ax=='x')o.rotation.z=-pi/2;return o}
function beam(m,A,B,r,r2=r,a=hi){let x=V(...A),y=V(...B),o=c(m,x.clone().lerp(y,.5).toArray(),r,x.distanceTo(y),'y',a,r2);o.quaternion.setFromUnitVectors(V(0,1,0),y.sub(x).normalize());return o}
function cable(m,pts,r){mesh(new T.TubeGeometry(new T.CatmullRomCurve3(pts.map(p=>V(...p))),25,r,6),m,hi)}
function mirror(m,x,y,z,r){c(dark,[x,y,z],r*1.19,.008,'x');c(al,[x+.004,y,z],r*1.02,.002,'x');c(lens,[x+.006,y,z],r,.003,'x');c(chip,[x+.0077,y,z],r*.63,.0006,'x');c(black,[x+.008,y,z],r*.35,.0006,'x');c(led,[x+.0086,y-r*.4,z+r*.4],r*.078,.0006,'x')}
function decal(a,s,w,h,p,rot,col='#d5d0c5'){
 let image=tex(512,100,(g)=>{g.fillStyle=col;g.textAlign='center';g.font='bold 78px Arial';g.fillText(s,256,79,501)})
 let o=part(a,paint(0xffffff,{map:image,transparent:true,depthWrite:false,side:T.DoubleSide}),new T.PlaneGeometry(w,h),p);o.rotation.set(...rot)
}
b(grip,[-.015,0,-.019],[.284,.148,.103],.033)
b(joint,[0,0,.01],[.286,.164,.069],.024)
b(shell,[.015,0,.041],[.259,.157,.047],.021)
b(dark,[.049,0,.065],[.139,.106,.007],.014)
b(joint,[.052,0,.068],[.133,.1,.007],.015)
b(grip,[.075,0,.072],[.061,.066,.007],.01)
for(let y of [-1,1]){
 let Y=y*.037
 b(dark,[-.11,Y,.049],[.147,.071,.066],.012)
 b(shell,[-.11,Y,.055],[.14,.066,.059],.009)
 b(grip,[-.138,Y,.084],[.044,.043,.004],.004)
 for(let i=0;i<4;i++)b(green,[-.137,Y+(i-1.5)*.007,.086],[.009,.003,.001],.001)
 for(let i=0;i<11;i++)b(dark,[.038-i*.006,y*.081,.006],[.0034,.006,.038],.001).rotation.y=-.28
 b(dark,[.029,.074*y,-.031],[.17,.004,.011],.002)
 for(let i=0;i<7;i++)b(grip,[-.077+i*.004,y*.036,.084],[.002,.045,.002])
 b(joint,[.128,y*.064,.025],[.06,.042,.047],.012)
 mirror(black,.156,.062*y,.027,.012)
 b(grip,[.072,y*.079,.027],[.066,.009,.023],.006)
 decal(hi,'AERO MAG',.051,.009,[.073,y*.0841,.028],[pi/2,0,y>0?pi:0])
 for(let i of [-1,1]){c(al,[.045+.051*i,y*.06,.063],.0025,.002,'z',hi,.0025,8);c(dark,[.045+.051*i,y*.06,.064],.00135,.002,'z',hi,.00135,6)}
}
b(black,[.14,0,.018],[.021,.088,.043],.009)
for(let j=-4;j<=4;j++)b(shell,[.151,j*.008,.018],[.004,.002,.031],.001)
c(joint,[.071,0,-.071],.046,.025);c(al,[.071,0,-.085],.037,.006);c(black,[.071,0,-.091],.04,.012)
b(grip,[.078,0,-.112],[.068,.121,.025],.013)
for(let j of [-1,1]){
 b(shell,[.073,.055*j,-.134],[.04,.014,.069],.01)
 c(joint,[.077,j*.056,-.146],.023,.016,'y')
 c(al,[.077,j*.065,-.146],.014,.002,'y')
 c(dark,[.077,j*.067,-.146],.011,.003,'y')
}
b(joint,[.085,0,-.149],[.085,.093,.068],.016)
b(dark,[.122,0,-.149],[.033,.091,.063],.012)
mirror(dark,.143,-.016,-.149,.023);mirror(dark,.14,.023,-.136,.009);mirror(dark,.14,.023,-.161,.011)
cable(black,[[.038,.028,-.068],[.009,.037,-.108],[.023,.04,-.142],[.055,.031,-.15]],.0037)
const optics=new T.ShaderMaterial({vertexShader:`varying vec2 pt;void main(){pt=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,fragmentShader:`
 varying vec2 pt;
 void main(){
 vec2 p=(pt-.5)*2.;float r=length(p);
 vec3 c=vec3(.014,.023,.027)+vec3(.04,.07,.11)*smoothstep(.0,.5,r);
 c*=.18+.82*smoothstep(.33,.36,r);
 c=mix(c,vec3(.011),smoothstep(.65,.68,r));
 c+=vec3(.17,.18,.19)*pow(.5+.5*cos(r*151.),4.)*smoothstep(.68,.8,r);
 c+=vec3(.2,.44,.38)*exp(-pow(8.*(r-.51),2.))*max(.0,-p.y);
 c+=vec3(.83,.9,1.)*exp(-40.*length((p-vec2(-.28,.33))*vec2(.44,1.)));
 c+=vec3(.8,.62,.49)*exp(-pow(13.*(p.y-.4+.14*p.x),2.))*(1.-smoothstep(.38,.68,r));
 c+=vec3(.06,.07,.1)*(1.-smoothstep(.36,.64,r))*smoothstep(.1,.23,p.y);
 gl_FragColor=vec4(c,1.);
 }`})
for(let [x,y,z,r] of [[.152,-.016,-.149,.0229],[.149,.023,-.136,.009],[.149,.023,-.161,.011]]){
 let o=part(hi,optics,new T.CircleGeometry(r,64),[x,y,z]);o.rotation.y=pi/2
}
for(let i=0;i<8;i++){
 c(joint,[.131,-.016+.027*Math.sin(i*pi/4),-.149+.027*Math.cos(i*pi/4)],.0016,.022,'x',hi,.0016,6)
}



let arc=tex(512,512,g=>{for(let i=0;i<2;i++)for(let j=0;j<200;j++){g.beginPath();g.strokeStyle='rgba(23,20,16,'+(.065*(1-j/200))+')';g.lineWidth=2;g.arc(256,256,249-j,i*pi-.96,i*pi+.82);g.stroke()}})
for(let y of [-1,1]){
 for(let x of [-1,1]){
 let A=[x*.09,.068*y,.007],X=x*.224,Y=y*.212,Z=x>0?.047:.004,B=[X,Y,Z]
 let a=V(...A),p=V(...B),at=t=>a.clone().lerp(p,t).toArray()
 beam(carbon,A,B,.013);beam(joint,A,at(.29),.021,.025);beam(grip,at(.32),at(.41),.016);beam(al,at(.39),at(.415),.0155);beam(bronze,at(.71),at(.78),.014);beam(joint,at(.82),B,.018,.016)
 c(joint,A,.028,.062);c(dark,[A[0],A[1],.04],.023,.005);c(al,[A[0],A[1],.044],.01,.004)
 c(shell,B,.034,.063,'z',hi,.027);c(grip,[X,Y,Z+.028],.035,.017)
 for(let k=0;k<12;k++){let d=k*pi/6;c(black,[X+.030*Math.sin(d),Y+.030*Math.cos(d),Z+.041],.0045,.009)}
 c(dark,[X,Y,Z+.046],.032,.012);c(al,[X,Y,Z+.053],.025,.003);c(black,[X,Y,Z+.056],.018,.007)
 c(x>0?red:green,[X,Y,Z-.032],.027,.005)
 c(grip,[X,Y,Z-.038],.025,.007,'z',hi,.019)
 let rotor=G(hi);rotor.position.set(X,Y,Z+.061);rotor.name="prop"
 c(joint,[0,0,.004],.014,.014,'z',rotor);c(al,[0,0,.012],.006,.004,'z',rotor,.006,6)
 for(let w of [-1,1]){
  let blades=new T.Shape();blades.moveTo(.009,0);blades.bezierCurveTo(.072,-.022,.13,-.018,.176,.001);blades.lineTo(.176,.009);blades.bezierCurveTo(.09,.003,.08,.017,.009,.006)
  let blade=part(rotor,paint(0x201f1b,{transparent:true,opacity:.48,depthWrite:false,side:T.DoubleSide}),new T.ShapeGeometry(blades),[0,0,.003]);blade.rotation.z=w>0?0:pi
 }
 part(rotor,paint(0xffffff,{map:arc,transparent:true,depthWrite:false,side:T.DoubleSide}),new T.PlaneGeometry(.363,.363),[0,0,.004])
 part(rotor,paint(0xdcccb8,{transparent:true,opacity:.34,side:T.DoubleSide,depthWrite:false}),new T.RingGeometry(.17,.176,88),[0,0,.0043])
 }
 let Z=-.212
 for(let j of [-1,1]){
  let e=[.078*j,y*.146,Z]
  beam(carbon,[j*.06,y*.06,-.043],e,.0085)
  beam(joint,[j*.06,y*.06,-.043],[j*.066,y*.085,-.095],.012)
  b(grip,e,[.048,.026,.027],.008)
  c(al,[.078*j,y*.146,Z+.013],.005,.006)
  b(black,[.097*j,y*.146,Z-.008],[.054,.026,.017],.006)
 }
 beam(carbon,[-.157,.146*y,Z],[.158,.146*y,Z],.009)
}
for(let i=1;i<4;i++){
 let v=[null,V(1,0,0),V(0,1,0),V(0,0,1)][i],at=t=>v.clone().multiplyScalar(t).toArray()
 let axis=(a,b,r,m)=>beam(m,at(a),at(b),r)
 axis(.045,.51,.008,carbon);axis(.058,.17,.011,joint)
 axis(.18,.194,.009,rim);axis(.38,.391,.009,bronze)
 axis(.433,.458,.014,al);axis(.449,.477,.019,grip);axis(.471,.536,.02,white)
 for(let z of [.474,.478,.482,.486])axis(z,z+.0015,.0206,grip)
 axis(.522,.528,.0205,bronze);axis(.534,.546,.019,grip);axis(.545,.547,.016,al);axis(.547,.548,.012,dark)
 let gl=part(hi,paint(0xffbc67,{transparent:true,opacity:.87}),new T.CylinderGeometry(.0204,.0204,.002,32),at(.53));gl.quaternion.setFromUnitVectors(V(0,1,0),v)
 if(i===1)decal(hi,'MAG',.03,.009,[.503,-.0201,0],[pi/2,0,0],'#181818')
}
let key=new T.DirectionalLight(0xffc389,2.85);key.position.set(20,62,24);scene.add(key)
batch(hi)
scene.add(main)
const rigs=[main.clone(true),main,main.clone(true)]
const hues=[0x13e1bb,0xffa614,0xb795ff]
rigs.forEach((g,j)=>{
 const body=g.getObjectByName('deck')
 body.traverse(o=>{
  if(!o.isMesh||!['paint','accent','trim'].includes(o.material.name))return
  const a=o.material.clone()
  const primary=a.name==='paint'
  a.color.set(primary?hues[j]:0x26303a)
  a.metalness=.18;a.roughness=.33
  a.emissive.set(primary?hues[j]:0x222733);a.emissiveIntensity=primary?.42:.1
  a.envMapIntensity=.4;o.material=a
 })
 for(let sign of [-1,1]){
  const stripe=mesh(new T.BoxGeometry(.116,.029,.004),paint(hues[j]),body);stripe.position.set(.04,.032*sign,.071)
  for(let dir of [-1,1]){
   const rise=dir>0?.047:.004
   const armband=mesh(new T.CylinderGeometry(.038,.038,.030,28),paint(hues[j]),body)
   armband.rotation.x=pi/2;armband.position.set(.224*dir,.212*sign,rise+.005)
   const lamp=mesh(new T.SphereGeometry(.009),paint(0xfff3d9),body)
   lamp.position.set(.244*dir,.236*sign,rise+.012)
  }
 }
})
const fans=rigs.map((g,j)=>{
 if(j!==1)scene.add(g)
 const rot=[];g.traverse(o=>{if(o.name==="prop")rot.push(o)})
 return rot
})

return {rigs,fans}
}

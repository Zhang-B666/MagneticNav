import * as T from 'three'
export const V=(x=0,y=0,z=0)=>new T.Vector3(x,y,z), C=c=>new T.Color(c)
export const tau=Math.PI*2, clamp=(x,l=0,h=1)=>Math.max(l,Math.min(h,x)),mix=(a,b,t)=>a+(b-a)*t
export function random(seed=10){let s=seed;return ()=>((s=Math.imul(1664525,s)+1013904223>>>0)/4294967296)}
export function group(parent,x=0,y=0,z=0){let g=new T.Group();parent.add(g);g.position.set(x,y,z);return g}
export const solid=(color,opts={})=>new T.MeshStandardMaterial({color,roughness:.77,...opts})
export const flat=(color,opts={})=>new T.MeshBasicMaterial({color,...opts})
export function mesh(g,geo,mat,x=0,y=0,z=0,cast=true){let o=new T.Mesh(geo,mat.isMaterial?mat:solid(mat));o.position.set(x,y,z);g.add(o);o.castShadow=cast;o.receiveShadow=true;return o}
export function painted(w,h,fn){let c=document.createElement('canvas');c.width=w;c.height=h;fn(c.getContext('2d'),w,h);let t=new T.CanvasTexture(c);t.colorSpace=T.SRGBColorSpace;t.wrapS=t.wrapT=T.RepeatWrapping;t.anisotropy=4;return t}
export function batch(g){
 const sets=new Map(),temp=new T.Object3D(),box=new T.BoxGeometry(),cyl=new T.CylinderGeometry(.5,.5,1,14).rotateX(Math.PI/2),cap=new T.SphereGeometry(.5,12,8),rubble=new T.DodecahedronGeometry(.5,0)
 const mats={base:solid('#ffffff'),metal:solid('#ffffff',{metalness:.36,roughness:.41}),glow:flat('#ffffff'),rock:solid('#ffffff',{flatShading:true})}
 function one(geom,p,s,color,rot=0,key='base'){
  const id=geom.uuid+key
  if(!sets.has(id))sets.set(id,{geom,mat:mats[key],instances:[]})
  temp.position.set(...p);temp.scale.set(...s);temp.rotation.set(...(Array.isArray(rot)?rot:[0,0,rot]));temp.updateMatrix()
  sets.get(id).instances.push([temp.matrix.clone(),C(color)])
 }
 function finish(){
  for(let {geom,mat,instances} of sets.values()){
   let o=new T.InstancedMesh(geom,mat,instances.length)
   instances.forEach(([m,c],i)=>{o.setMatrixAt(i,m);o.setColorAt(i,c)})
   o.castShadow=mat!==mats.glow;o.receiveShadow=true;g.add(o)
  }
 }
 return {box:(...q)=>one(box,...q),cyl:(...q)=>one(cyl,...q),ball:(...q)=>one(cap,...q),rock:(...q)=>one(rubble,...q),finish,mats}
}
function hash(x,y){let i=Math.imul(x,1597334677)^Math.imul(y,3812015801);i=Math.imul(i^(i>>>15),2246822519);return ((i^(i>>>13))>>>0)/4294967296}
function noise(u,v){
 let a=Math.floor(u),b=Math.floor(v),s=u-a,t=v-b;s*=s*(3-2*s);t*=t*(3-2*t)
 return mix(mix(hash(a,b),hash(a+1,b),s),mix(hash(a,b+1),hash(a+1,b+1),s),t)
}
const road=y=>-6+6*Math.sin(y*.036)
function ridge(x,y){
 let d=Math.hypot(x,y)
 let h=0,amp=1
 for(let j=0;j<7;j++){
  let a=(1-Math.abs(noise(x/490+12,y/490+24)-.5)*2)
  h+=amp*(a*a-.26)
  let k=x*1.72+.96*y;y=y*1.72-.96*x;x=k;amp*=.54
 }
 return (.093+.17*h)*Math.min(d,1900)
}
export function scenery(scene,v,data){
 const rand=random(37885),world=group(scene),forest=group(world),houses=group(world),works=group(world),greens=group(world),far=group(world)
 let n=v.x.length,m=v.y.length,z=v.z
 function ground(x,y){
  let a=clamp((x+126)/252)*(n-1),b=clamp((y+126)/252)*(m-1),i=Math.min(Math.floor(a),n-2),j=Math.min(Math.floor(b),m-2)
  return mix(mix(z[j][i],z[j][i+1],a-i),mix(z[j+1][i],z[j+1][i+1],a-i),b-j)
 }
 function terrain(x,y){
  let d=Math.max(Math.abs(x),Math.abs(y));if(d<=126)return ground(x,y)
  let s=clamp((d-126)/435);return mix(ground(x,y),ridge(x,y),s*s*(3-2*s))+(noise(x*.015,y*.015)-.48)*Math.min(1,(d-126)*.02)*25
 }
 const key=new T.DirectionalLight(0xffefd7,2.62)
 key.position.set(-120,-88,149);key.castShadow=true;key.shadow.mapSize.set(4096,4096);Object.assign(key.shadow.camera,{left:-152,right:152,top:153,bottom:-153,near:.1,far:460});key.shadow.bias=-.00009;key.shadow.normalBias=.042
 world.add(key,new T.HemisphereLight(0xcbe5ff,0xd1ba91,1.48))
 const sky=mesh(world,new T.SphereGeometry(6700,48,32),new T.ShaderMaterial({side:T.BackSide,depthWrite:false,
 vertexShader:'varying vec3 dir; void main(){dir=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
 fragmentShader:`varying vec3 dir;
 float hash(vec2 p){return fract(sin(dot(p,vec2(41.3,289.1)))*43758.54);}
 float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y);}
 void main(){
  vec3 v=normalize(dir);float z=clamp(v.z,0.,1.);
  vec3 c=mix(vec3(.91,.92,.84),vec3(.067,.30,.61),pow(z,.5));
  vec2 p=v.xy/(.08+z)*2.;
  float cloud=.54*n(p)+.26*n(2.1*p)+.14*n(4.2*p)+.08*n(8.4*p)+.04*n(17.*p);
  c=mix(c,vec3(1.,.984,.94),smoothstep(.49,.75,cloud)*smoothstep(.03,.24,z)*.89);
  float glow=pow(max(0.,dot(v,normalize(vec3(-.85,-.68,.63)))),16.);
  gl_FragColor=vec4(c+glow*vec3(.96,.76,.47),1.);
  #include <colorspace_fragment>
 }`}),0,0,0,false)
 sky.renderOrder=-10
 scene.background=C(0xc6d9dd);scene.fog=new T.FogExp2(0xc7dce2,.00154)
 function elevation(){
  const axis=[];for(let i=-250;i<=250;i++){let j=Math.abs(i);axis.push(Math.sign(i)*(j<=150?j*1.05:157.5+(j-150)*1.07+.255*(j-150)**2))}
  const width=axis.length,geo=new T.BufferGeometry(),pt=[],co=[],uv=[],idx=[]
  let moss=C(0x889653),ochre=C(0xc5b87d),grn=C(0x46673c),cliff=C(0x77786a),slate=C(0x526059),snow=C(0xf0f6f7)
  for(let j=0;j<width;j++)for(let i=0;i<width;i++){
   let x=axis[i],y=axis[j],h=terrain(x,y),d=Math.hypot(x,y),u=j*width+i
   pt.push(x,y,h);uv.push(x/17,y/17)
   let slope=Math.hypot(terrain(x+2,y)-h,terrain(x,y+2)-h)*.5
   const f=noise(x/21,y/21)*.6+noise(x/5,y/5)*.4
   let c=grn.clone().lerp(moss,clamp(f*1.8)).lerp(ochre,clamp((f-.53)*1.85))
   if(d>140)c.lerp(slate,clamp((d-140)/400)*.83)
   c.lerp(cliff,clamp((slope-.36)*1.9)).lerp(snow,clamp((h-365+53*noise(x/81,y/81)-slope*100)/64))
   let strip=Math.min(Math.abs(x-road(y)),Math.abs(y+63-7*Math.cos(.04*x)))
   c.lerp(C(0xd4c4a5),clamp((3.3-strip)*1.2)*clamp((147-d)/21))
   co.push(...c.multiplyScalar(.85+rand()*.2).toArray())
   if(i&&j)idx.push(u-width-1,u-width,u,u-width-1,u,u-1)
  }
  geo.setAttribute('position',new T.Float32BufferAttribute(pt,3));geo.setAttribute('color',new T.Float32BufferAttribute(co,3));geo.setAttribute('uv',new T.Float32BufferAttribute(uv,2));geo.setIndex(idx);geo.computeVertexNormals()
  const meadow=painted(768,768,(g,w,h)=>{
   let img=g.createImageData(w,h)
   for(let k=0;k<w*h;k++){
    let u=k%w,b=Math.floor(k/w),s=176+rand()*65+noise(u/21,b/21)*33+noise(u/4,b/4)*22
    img.data.set([s,s,s,255],k*4)
   }g.putImageData(img,0,0)
   for(let j=0;j<30000;j++){let u=rand()*w,v=rand()*h;g.strokeStyle=rand()<.55?'#3760284d':'#fff6ab7d';g.beginPath();g.moveTo(u,v);g.lineTo(u+rand()*5-2,v+rand()*6);g.stroke()}
  })
  const mat=new T.MeshLambertMaterial({map:meadow,vertexColors:true,side:T.DoubleSide})
  return mesh(world,geo,mat,0,0,0,false)
 }
 const groundMesh=elevation()
 const b=batch(houses),{box,cyl}=b
 const plank=painted(512,512,(g,w,h)=>{
   g.fillStyle='#f9f3ee';g.fillRect(0,0,w,h)
   for(let j=0;j<7500;j++){
    let x=hash(j,4)*w,y=hash(j,23)*h
    g.fillStyle=j%2?'#63362723':'#fffefa68';g.fillRect(x,y,hash(j,1)*61,.5+hash(j,31))
   }
 })
 const plaster=painted(512,512,(g,w,h)=>{
  for(let j=0;j<512;j++)for(let i=0;i<512;i++){
   const q=207+Math.round(31*hash(i,j)+16*noise(i/15,j/15))
   g.fillStyle='rgb('+q+','+q+','+q+')';g.fillRect(i,j,1,1)}
  })
 const reflection=painted(128,128,(g,w,h)=>{
 let a=g.createLinearGradient(0,0,0,h);a.addColorStop(0,'#e8f5f8');a.addColorStop(.47,'#849ead');a.addColorStop(1,'#264345');g.fillStyle=a;g.fillRect(0,0,w,h)
 for(let j=0;j<25;j++){let x=hash(j,19)*w,y=27+hash(j,3)*67;g.fillStyle='#13262188';g.beginPath();g.moveTo(x,y);g.lineTo(x-12,h);g.lineTo(x+12,h);g.fill()}
 })
 b.mats.plaster=solid(0xffffff,{map:plaster});b.mats.plank=solid(0xffffff,{map:plank});b.mats.glass=solid(0xffffff,{map:reflection,roughness:.19,emissive:0x0d2125})

 // Modular homes. Facade details are independent surfaces and volumes.
 data.houses.forEach(([a,f,w,d,r,h],index)=>{
  let ca=Math.cos(r),sa=Math.sin(r),base=ground(a,f)+1.35
  function piece(x,y,z,sx,sy,sz,c,ang=0,mat){box([a+x*ca-y*sa,f+x*sa+y*ca,base+z],[sx,sy,sz],c,[ang,0,r,'ZXY'],mat||(c===glass?'glass':c===wall||sz>4?'plaster':'plank'))}
  let roof=[0x90472e,0x566169,0xae5635,0x5a5951,0x734932][index%5],wood=[0x7b442a,0x5d3d2c,0x975a38][index%3],wall=index%2?0xefdfbf:0xe1d5b4,glass=0xb2d3df
  piece(0,0,-2.45,w+.03,d+.06,5,0x81776a)
  piece(0,0,h*.5,w,d,h,wall)
  for(let j=0;j<11;j++)piece(0,0,h-.18-j*.23,w+.13,d+.14,.226,C(wood).multiplyScalar(.78+rand()*.4))
  for(let i=0;i<10;i++)piece(0,0,h+.13+i*.214,w,d*(1-i/10),.235,wood)
  for(let sign of [-1,1]){
   let m=d/2+.92,angle=-sign*Math.atan(2.32/m)
   piece(0,sign*m/2,h+1.11,w+1.7,Math.hypot(m,2.32),.31,roof,angle)
   for(let l=0;l<17;l++)piece(0,sign*m*(l+.5)/17,h+2.43-2.32*(l+.5)/17,w+1.73,.076,.08,C(roof).multiplyScalar(1.32),angle)
   for(let l=-w/2-.6;l<=w/2+.8;l+=.56)piece(l,sign*m/2,h+1.256,.045,Math.hypot(m,2.32),.055,C(roof).multiplyScalar(.7),angle)
   piece(0,sign*m,h+.02,w+1.8,.13,.19,0x382f2a)
   for(let j of [-w/2,w/2])piece(j,sign*d/2,h/2,.24,.23,h,wood)
   for(let x of [-w*.33,0,w*.33]){
    for(let k of [1.82,h-1.35]){
     let y=sign*(d/2+.12),door=k===1.82&&x===0
     if(door){piece(x,y,1.48,1.52,.17,2.95,wood);piece(x,y+sign*.1,1.94,1.03,.09,1.23,glass);continue}
     piece(x,y,k,1.92,.17,1.92,0x402e21)
     piece(x,y+sign*.103,k,1.65,.09,1.67,glass)
     for(let t of [-1,1]){piece(x+t*1.2,y,k,.52,.11,1.85,0x36534b);piece(x+t*.8,y+sign*.18,k,.09,.12,1.76,0xe9e5cd)}
     piece(x,y+sign*.2,k,1.72,.12,.084,0xe3dcbd);piece(x,y+sign*.2,k,.084,.12,1.74,0xe9e5cd)
     piece(x,y+sign*.21,k-1,2.18,.43,.13,0xf4e3bf)
    }
   }
   for(let yi of [-.24*d,.24*d])for(let level of [1.9,h-1.4]){
    piece(sign*(w*.5+.1),yi,level,.18,1.83,1.83,wood);piece(sign*(w*.5+.22),yi,level,.1,1.56,1.53,glass)
    piece(sign*(w*.5+.29),yi,level,.08,.065,1.57,wall)
   }
   if(sign===-1){
    piece(0,-d/2-.87,h-2.39,w+.15,1.9,.18,wood)
    for(let k=-w/2;k<=w/2;k+=.26)piece(k,-d/2-1.72,h-1.81,.116,.122,1.08,wood)
    piece(0,-d/2-1.72,h-1.24,w+.2,.18,.14,wood)
    for(let j of [-w*.49,-w*.174,w*.174,w*.49])piece(j,-d/2-1.56,(h-2.4)*.5-1.86,.22,.22,h+1.32,wood)
    for(let i=0;i<15;i++)piece(0,-d/2-.5-i*.29,-i*.18-1.5,2.85,.34,3,0x948976)
   }
  }
  piece(w*.28,.89,h+2.2,.88,.87,2.7,0x8f6457);piece(w*.28,.89,h+3.61,1.1,1.1,.17,0x413932)
  piece(0,0,h+2.44,w+1.8,.31,.18,roof)
 })
 b.finish()


 // Survey plant: paired silos, heat exchangers, roof vents and an enclosed machine bay.
 const factory=batch(works),B=factory.box,Y=factory.cyl
 const floor=ground(-14,61)+1.3,iron=0x475458,foil=0xb9c7c8,paint=0xda652c,black=0x182b30
 const floorAt=(x,y)=>ground(x,y)
 B([-14,61,floor-2],[34,21,4.3],0x897f71)
 B([-14,61,floor+4.6],[32,18,9],0xcac9ba)
 B([-14,61,floor+8.87],[32.3,18.3,.83],iron)
 for(let i=0;i<105;i++){
  let a=-29.9+i*.305
  B([a,51.97,floor+4.6],[.067,.09,8.8],0xa8adac)
  B([a,61,floor+9.33],[.086,18.28,.17],0x758585)
 }
 for(let i=0;i<12;i++){
  let x=-28.7+i*2.65
  B([x,51.82,floor+6.93],[2.28,.18,2.18],iron)
  B([x,51.68,floor+6.93],[2.05,.15,1.94],i%5===0?0xffc067:0x49747e,0,'glow')
  B([x,51.54,floor+6.95],[.09,.13,2],iron)
  B([x,51.54,floor+6.9],[2,.13,.08],iron)
  B([x-1.32,51.7,floor+4.57],[.16,.26,8.68],0x616b6b)
 }
 for(let i=0;i<3;i++){
  B([-23+8*i,51.68,floor+2.5],[5.62,.31,5.1],black)
  for(let j=0;j<15;j++)B([-23+8*i,51.45,floor+4.9-j*.295],[5.23,.18,.274],0x7a8588)
  B([-23+8*i,51.06,floor+5.12],[6,1.7,.18],paint)
  for(let s of [-1,1])Y([-23+8*i+s*2.9,50.24,floor+.67],[.21,.21,1.3],0xffad23)
 }
 const fans=[]
 for(let x of [-25,-18,-11,-4]){
  for(let y of [57,65]){
   B([x,y,floor+10],[5,5,1.4],0x737f80)
   Y([x,y,floor+10.63],[4.32,4.32,.58],foil)
   Y([x,y,floor+10.92],[3.93,3.93,.05],black)
   let fan=group(works,x,y,floor+10.99);fans.push(fan)
   for(let k=0;k<6;k++){let a=k*tau/6;let blade=mesh(fan,new T.BoxGeometry(1.6,.36,.085),0x879697,1.05*Math.cos(a),1.05*Math.sin(a),0);blade.rotation.set(.27,0,a,'ZXY')}
   Y([x,y,floor+11.09],[.67,.67,.32],paint)
   for(let k=-5;k<=5;k++)B([x+k*.35,y,floor+11.3],[.045,Math.sqrt(4-(k*.35)**2)*2,.065],iron)
  }
 }
 const plumes=[]
 for(let [x,y,r,h] of [[-38,54,2.6,12],[-38,61,2.6,12],[-33,75,1.25,21],[-29,77,1.04,18],[-11,78,3,9],[-2,78,3,9]]){
  let u=ground(x,y)
  Y([x,y,u+h*.5-1],[r*2,r*2,h+2],foil,0,'metal')
  for(let k=0;k<8;k++)Y([x,y,u+h*(k+1)/8],[r*2+.12,r*2+.12,.113],iron)
  if(h>=17){for(let k=0;k<3;k++)Y([x,y,u+h-1-k*3.2],[2*r+.05,2*r+.05,1.48],paint)
   Y([x,y,u+h+.1],[r*1.95,r*1.95,.09],black);plumes.push(V(x,y,u+h))
  }else{factory.ball([x,y,u+h],[2*r,2*r,r*.53],foil,0,'metal')}
  for(let k=0;k<12;k++)Y([x+(r+.25)*Math.cos(k*tau/12),y+(r+.25)*Math.sin(k*tau/12),u+h+.56],[.065,.065,1.22],0xf8b42a)
  mesh(works,new T.TorusGeometry(r+.25,.043,5,32),0xf8b42a,x,y,u+h+1.12)
  for(let i=0;i<2;i++)Y([x+.26*(i?1:-1),y-r-.27,u+h/2],[.082,.082,h],paint)
  for(let j=0;j<h;j+=.4)B([x,y-r-.27,u+j],[.57,.06,.06],iron)
 }
 for(let j=0;j<4;j++){
   Y([-15,48.4-j*.44,floor+3.6],[.34,.34,36],j===1?paint:foil,[0,Math.PI/2,0],'metal')
   for(let i=-32;i<=2;i+=3)Y([i,48.4-j*.44,floor+3.6],[.43,.43,.13],iron,[0,Math.PI/2,0])
 }
 for(let i=-32;i<=2;i+=5){B([i,47.7,floor-.3],[.27,.3,7.6],iron);B([i,47.7,floor+3.27],[.24,2.4,.28],iron)}
 for(let i=0;i<4;i++){
  const y=48+6.5*i,v=ground(8,y)
  B([8,y,v+2],[7,5.2,5.6],0x5a6b70);B([8,y,v+4.8],[7.3,5.3,.2],0xc7d0c5)
  for(let k=0;k<7;k++)B([8,y-2.64,v+k*.55+.4],[6,.12,.26],0x28383a)
 }
 factory.finish()
 const puff=painted(128,128,g=>{let a=g.createRadialGradient(64,64,0,64,64,63);a.addColorStop(0,'#fff');a.addColorStop(.45,'#ffffff83');a.addColorStop(1,'#ffffff00');g.fillStyle=a;g.fillRect(0,0,128,128)})
 let smoke=[]
 for(let p of plumes)for(let k=0;k<18;k++){
  let s=new T.Sprite(new T.SpriteMaterial({map:puff,color:0xfff8e8,opacity:.27,depthWrite:false}));works.add(s);smoke.push({p,s,k})
 }
 // Geometry for an entire tree species is built once, then instanced with different scales and bearings.
 const needles=painted(256,256,g=>{
  function twig(x,y,ang,l,w,depth){
    let ex=x+Math.cos(ang)*l,ey=y+Math.sin(ang)*l
    g.strokeStyle=depth>0?'#e2e6d2':'#fff';g.lineWidth=w;g.beginPath();g.moveTo(x,y);g.lineTo(ex,ey);g.stroke()
    if(!depth)return
    for(let i=0;i<15;i++){
     const f=i/15
     twig(mix(x,ex,f),mix(y,ey,f),ang+(i%2?1:-1)*(.61+rand()*.52),l*(.27+rand()*.2)*(1-.76*f),w*.49,depth-1)
    }
  }
  twig(130,254,-1.58,238,10,3)
  twig(94,249,-1.77,157,7,3);twig(161,249,-1.38,154,7,3)
 })
 const leaves=painted(128,128,g=>{for(let i=0;i<180;i++){
   let a=rand()*tau,r=rand()**.62*61,x=64+Math.cos(a)*r,y=64+Math.sin(a)*r
   g.fillStyle=['#b3bda2','#eef4dd','#fff'][i%3];g.beginPath();g.ellipse(x,y,3+rand()*5,3+rand()*10,a,0,tau);g.fill()
 }})
 const stalk=batch(forest)
 function treeType(oak,detail){
   let pos=[],uv=[],co=[],idx=[]
   function card(x,y,z,r,w,h,angle,c){
    let o=pos.length/3,u=Math.cos(angle),q=Math.sin(angle)
    for(let k=0;k<4;k++){
     let f=k>1?1:0,t=(k===0||k===3?-1:1)*w*(1-.37*f)
     pos.push(x+u*f*r-t*q,y+q*f*r+t*u,z+f*h);uv.push(k===0||k===3?0:1,f)
     co.push(...c.clone().multiplyScalar(f?1.16:.72).toArray())
    }
    idx.push(o,o+1,o+2,o,o+2,o+3)
   }
   if(!oak){
    const cnt=detail?134:48
    for(let k=0;k<cnt;k++){
     let f=k/cnt,a=k*2.4+rand()*.45,l=(.193+rand()*.073)*(1-f*.89),z=.165+f*.815
     card(0,0,z,l,l*(detail?.49:.86),-.075+f*.14+rand()*.036,a,C(0xffffff).multiplyScalar(.51+f*.64+rand()*.45))
     if(detail||k%2===0)card(0,0,z-.027,l*.95,l*.27,.032+f*.05,a-.12,C(0xe6ffcb))
    }
   }else{
    for(let i=0;i<(detail?190:46);i++){
     let a=i*2.4,r=Math.sqrt(rand())*.237,f=rand(),q=(f-.5)*2
     let l=r*Math.sqrt(1-q*q),z=.635+q*.233
     card(l*Math.sin(a),l*Math.cos(a),z,.055,detail?.084:.138,.116+rand()*.07,rand()*tau,C(0xfffffa).multiplyScalar(.48+f*.72+rand()*.24))
    }
   }
   const g=new T.BufferGeometry()
   g.setAttribute('position',new T.Float32BufferAttribute(pos,3));g.setAttribute('uv',new T.Float32BufferAttribute(uv,2));g.setAttribute('color',new T.Float32BufferAttribute(co,3));g.setIndex(idx);g.computeVertexNormals()
   return g
 }
 const treeList=[...data.trees]
 for(let i=0;i<3600;i++){
  let x=rand()*870-435,y=rand()*870-435
  if(Math.max(Math.abs(x),Math.abs(y))<127||noise(x*.009,y*.009)<.27)continue
  treeList.push([x,y,6+rand()*19,0])
 }
 for(let broad of [0,1])for(let detail of [true,false]){
  let trees=treeList.filter(([x,y,h,k])=>k===broad&&detail===(Math.max(Math.abs(x),Math.abs(y))<=126))
  if(!trees.length)continue
  let obj=new T.InstancedMesh(treeType(broad,detail),new T.MeshLambertMaterial({side:T.DoubleSide,vertexColors:true,map:broad?leaves:needles,alphaTest:.35}),trees.length)
  let dummy=new T.Object3D()
  obj.castShadow=detail;obj.receiveShadow=true;(detail?forest:far).add(obj)
  trees.forEach(([x,y,h],i)=>{
   const elev=terrain(x,y);dummy.position.set(x,y,elev);dummy.scale.setScalar(h);dummy.rotation.z=rand()*tau;dummy.updateMatrix();obj.setMatrixAt(i,dummy.matrix)
   obj.setColorAt(i,C((broad?[0x96a63a,0xb5ae42,0xc8902e,0x94ad35,0x789638]:[0x24563e,0x2c5e4a,0x315338,0x295844,0x366848,0x4b6a3c])[Math.floor(rand()*(broad?5:6))]))
   if(detail){
    let m=broad?.67:.88
    stalk.cyl([x,y,elev+h*m*.5-.2],[.032*h,.032*h,h*m+.5],broad?0x6d5945:0x4c3625)
    if(broad)for(let i=0;i<4;i++){
     let r=i*tau/4
     stalk.cyl([x+.065*h*Math.cos(r),y+.065*h*Math.sin(r),elev+h*.421],[.016*h,.016*h,h*.31],0x573e31,[0,.58,r,'ZXY'])
    }
   }
  })
 }
 stalk.finish()
 const dressing=batch(greens)
 for(let i=0;i<2100;i++){
   let x=rand()*244-122,y=rand()*244-122
   if(Math.abs(x-road(y))<3.2||Math.abs(y+63-7*Math.cos(.04*x))<3.3||(-50<x&&x<20&&40<y&&y<89))continue
   let h=ground(x,y),r=rand()**3*1.63+.2
   if(rand()<.37)dressing.rock([x,y,h+r*.14],[r*1.7,r,r*.95],C(0x747362).multiplyScalar(rand()*.73+.66),[rand(),rand(),rand()*6],'rock')
   else for(let q=0;q<3;q++)dressing.rock([x+rand()*.64,y+rand()*.72,h+.15+r*.18],[r,r*.85,r*.84],C(q===1?0x68843e:0x56703b).multiplyScalar(.74+rand()*.56),[rand(),rand(),rand()*6],'rock')
 }
 for(let s of [-1,1])for(let j=0;j<50;j++){
   let y=-47+j*1.55,x=road(y)+4*s
   if((j%12)<3||data.houses.some(([u,v,w,d])=>Math.abs(u-x)<w*.5+1&&Math.abs(v-y)<d*.5+6))continue
   let z=ground(x,y)
   dressing.box([x,y,z+.54],[.145,.145,1.35],0x7d5d3d)
   let x1=road(y+1.55)+4*s,dz=ground(x1,y+1.55)-z
   if((j%12)!==11)for(let h of [.43,.94])dressing.box([(x+x1)/2,y+.775,z+h+dz/2],[.092,1.64,.117],0x95734a,[Math.atan2(dz,1.55),0,-Math.atan2(x1-x,1.55),'ZXY'])
 }
 dressing.finish()
 // Individual meadow blades and wildflowers projected into the terrain.
 let p=[],colors=[]
 for(let j=0;j<57000;j++){
  let x=rand()*121-63,y=rand()*120-90
  if(Math.abs(x-road(y))<3.1||Math.abs(y+63-7*Math.cos(.04*x))<3.2)continue
  let h=ground(x,y)-.035,l=.13+rand()*.39,k=rand(),c=C(k>.982?0xffcf4e:k>.97?0xfbf9ec:k>.68?0xbabd5c:0x849741)
  for(let i=0;i<3;i++){
    let d=rand()-.5,w=.034+rand()*.022
    p.push(x+d*.22,y,h,x+d*.22+w,y+w,h,x+d*.4,y+.04+d*.14,h+l)
    colors.push(...c.clone().multiplyScalar(.38).toArray(),...c.clone().multiplyScalar(.55).toArray(),...c.toArray())
  }
 }
 const grass=new T.BufferGeometry();grass.setAttribute('position',new T.Float32BufferAttribute(p,3));grass.setAttribute('color',new T.Float32BufferAttribute(colors,3))
 mesh(greens,grass,flat(0xffffff,{vertexColors:true,side:T.DoubleSide}),0,0,0,false)
 function tick(t){
  for(let f of fans)f.rotation.z=t*4
  for(let {p,s,k} of smoke){let a=(k/18+t*.135)%1;s.position.copy(p).add(V(a*a*13,Math.sin(a*5+k)*.8,a*21));s.scale.setScalar(2.8+a*11);s.material.opacity=.245*(1-a)**1.6}
 }
 return {world,groundMesh,key,sky,works,houses,forest,greens,far,ground,terrain,tick,floor}
}


import * as T from 'three'

// Reproducible visual assets from the shared scene in local ENU.
function random(seed){
 return ()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296)
}
function geometry(points,colors,uv){
 const geo=new T.BufferGeometry()
 geo.setAttribute('position',new T.Float32BufferAttribute(points,3))
 geo.setAttribute('color',new T.Float32BufferAttribute(colors,3))
 if(uv)geo.setAttribute('uv',new T.Float32BufferAttribute(uv,2))
 geo.computeVertexNormals()
 return geo
}
// One deterministic branch skeleton per variant for both distances. Detail only
// changes the way each branch is filled, never its location or the tree envelope.
function treeGeometry(detail,variant=0,deciduous=false){
 const points=[],colors=[],plan=random(618+variant*8693),rand=random(59+variant*9137)
 const tau=Math.PI*2,phase=tau*plan()
 function face(a,b,c,col,k=1){
  for(const [x,y,z] of [a,b,c]){
   points.push(x,y,z)
   const light=k*(.53+.51*z+.13*Math.hypot(x,y))
   colors.push(col[0]*light,col[1]*light,col[2]*light)
  }
 }
 // A tapered woody axis. Work in a typical 5:1 height/radius aspect for
 // oblique cross sections, then scale the whole tree by its measured size.
 function wood(a,b,r,s=0,n=3){
  const dx=b[0]-a[0],dy=b[1]-a[1],dz=(b[2]-a[2])*5
  const d=Math.hypot(dx,dy),len=Math.hypot(d,dz)
  const u=d?dx/d:1,v=d?dy/d:0
  function ring(p,w,i){
   const t=tau*i/n,h=w*Math.cos(t),k=w*Math.sin(t)/len
   return [p[0]-v*h-u*k*dz,p[1]+u*h-v*k*dz,p[2]+k*d/5]
  }
  const bark=[.149,.091,.053]
  for(let i=0;i<n;i++){
   const l=ring(a,r,i),m=ring(a,r,i+1),tip=s?ring(b,s,i):b
   const tint=.77+.39*rand()
   face(l,m,tip,bark,tint)
   if(s)face(tip,m,ring(b,s,i+1),bark,tint)
  }
 }
 const foot=[0,0,-.025],fork=[0,0,.21]
 if(detail){
  wood(foot,fork,.049,.038,6)
  wood(fork,[0,0,deciduous?.8:.99],.038,0,6)
 }else wood(foot,[0,0,deciduous?.8:.99],.049,0,5)
 if(deciduous)broadleaf({detail,variant,phase,plan,rand,wood,face})
 else {
  const needles=[.085,.169,.078],newGrowth=[.129,.222,.084]
  const skirt=.24+.032*variant,exponent=.62+.15*(variant%3)
  const sag=.032+.014*(variant%4)
  // A folded spray has a sunlit ridge, shadowed underside and asymmetric
  // lateral tips. The entire crown is opaque, with actual openings between limbs.
  function spray(a,l,m,r,b,col,k){
   face(a,l,m,col,k*.86);face(a,m,r,col,k*.96)
   face(l,b,m,col,k*1.13);face(m,b,r,col,k*1.05)
   face(a,b,l,col,k*.62);face(a,r,b,col,k*.65)
  }
  for(let i=0;i<47;i++){
   const t=(i+plan()*.72)/47,z=skirt+(.963-skirt)*t
   const u=phase+i*2.39996+(plan()-.5)*.42
   const x=Math.cos(u),y=Math.sin(u),sweep=(plan()-.5)*.29
   const reach=i===2?1:(1-t)**exponent*(.78+.31*plan())*(i<2?.84:1)
   const drop=sag*(.55+plan()),rise=t*.10+.018*plan()
   const wide=.30+.20*plan(),tone=.77+.32*plan()
   function limb(f,side=0,up=0){
    const d=reach*f,o=reach*(side+sweep*f*f)
    const h=z+reach*(up+rise*f*f-drop*(1.6*f-.6*f*f))
    return [d*x-o*y,d*y+o*x,h]
   }
   const a=limb(0),end=limb(1,0,.008)
   if(!detail){
    const cap=[0,0,Math.min(1,z+.091)]
    face(cap,limb(.56,-wide,.004),end,needles,tone)
    face(cap,end,limb(.57,wide,.009),needles,tone*1.07)
    continue
   }
   wood(a,limb(.79),reach*.026)
   const faceUp=limb(.47,0,.067)
   spray(a,limb(.45,-wide*.65,-.024),faceUp,limb(.56,wide*.6,-.017),end,needles,tone)
   for(const sign of [-1,1])for(let j=0;j<3;j++){
    const f=.054+.21*j+rand()*.09
    const l=.26+rand()*.13,w=sign*wide*(.66+rand()*.58)*(1-f*.65)
    const p=limb(f,0,.006),tip=limb(f+l,w,.015-rand()*.049)
    const mid=limb(f+.19,w*.54,.033+.05*rand())
    spray(p,limb(f+.1,w*.72,-.019),mid,limb(f+l,w*.43,-.02),tip,
          rand()<.26?newGrowth:needles,tone*(.82+.32*rand()))
   }
  }
  for(let j=0;j<4;j++){
   const p=phase+j*tau/4,q=p+tau/4
   face([.091*Math.cos(p),.091*Math.sin(p),.925],
        [.091*Math.cos(q),.091*Math.sin(q),.925],[0,0,1],newGrowth)
  }
 }
 // Keep both LODs within the measured radius and height, also on sparse maps.
 for(let i=0;i<points.length;i+=3){
  const radius=Math.hypot(points[i],points[i+1])
  if(radius>1){points[i]/=radius;points[i+1]/=radius}
  points[i+2]=Math.min(1,points[i+2])
 }
 return geometry(points,colors)
}

function broadleaf({detail,variant,phase,plan,rand,wood,face}){
 const leaf=[.121,.199,.060],flush=[.175,.249,.074]
 // Eccentric lobes follow the fork, with recessed edges and lighter outer shoots.
 function lobe(x,y,z,u,w,h,brightness,apex){
  const n=detail?6:5,levels=detail?3:1
  const c=Math.cos(u),s=Math.sin(u)
  function local(a,b,t){
   return [x+w*(c*a-s*b),y+w*(s*a+c*b),z+h*t]
  }
  const bottom=local(-.23,.07,-.93),top=local(.17,.1,.93)
  if(apex)top[2]=1
  let previous
  for(let i=0;i<levels;i++){
   const ring=[]
   for(let j=0;j<n;j++){
    const a=u+Math.PI*2*(j+.31*i+rand()*.28)/n
    const r=(.73+.51*rand())*(i===1||!detail?1:.78)
    const dz=(detail?(i-1)*.56:0)+(rand()-.5)*.49
    ring.push(local(Math.cos(a)*r+.26*dz,.9*Math.sin(a)*r,dz))
   }
   for(let j=0;j<n;j++){
    const k=(j+1)%n
    const a=ring[j],b=ring[k],t=brightness*(.85+.28*rand())
    if(!previous)face(bottom,b,a,leaf,t*.58)
    else{
     face(previous[j],previous[k],a,leaf,t*(i===1?.77:1))
     face(a,previous[k],b,leaf,t*(i===1?.89:1.1))
    }
    if(i===levels-1)face(a,b,top,rand()<.28?flush:leaf,t*1.13)
   }
   previous=ring
  }
  if(detail){
   for(const sign of [-1,1]){
    const tip=local(.76+.55*rand(),sign*(.33+.5*rand()),rand()*.83-.34)
    const flank=local(.7,sign*.91,.26)
    face(local(.07,.1,.3),tip,flank,leaf,brightness*.82)
    face(local(.32,0,.61),flank,tip,flush,brightness*.95)
   }
  }
 }
 const crownBase=.46+variant*.047
 for(let i=0;i<9;i++){
  const t=i/8,central=i===8
  const u=phase+i*2.39996+plan()*.58,c=Math.cos(u),s=Math.sin(u)
  const d=central?.09:.49+.18*plan()-.09*t
  const z=central?.846:crownBase+(.804-crownBase)*t+(plan()-.5)*.078
  const w=central?.52:.42+.12*plan(),h=central?.154:.117+.063*plan()
  const k=.78+.33*plan()
  if(!detail){
   lobe(c*d,s*d,z,u,w,h,k,central)
   continue
  }
  const angle=u+(rand()-.5)*.74
  const elbow=[d*.53*Math.cos(angle),d*.53*Math.sin(angle),z-h*1.18]
  wood([0,0,.219+t*.19],elbow,.026,.018)
  for(let j=0;j<4;j++){
   const upper=j===0,a=u+j*2.0944+.62*(rand()-.5)
   const spread=upper?0:w*(.4+.34*rand())
   const x=d*c+spread*Math.cos(a),y=d*s+spread*Math.sin(a)
   const b=z+h*(upper?.38:rand()*.61-.44)
   wood(elbow,[x,y,b],.014)
   lobe(x,y,b,a,w*(.53+.23*rand()),h*(.49+.32*rand()),k*(.86+rand()*.24),central&&upper)
  }
 }
}

// Land-cover cells give estimated crowns. Clip those silhouettes to vector
// building footprints while leaving the larger flight safety envelope intact.
export function visibleCrowns(data){
 const {trees,buildings,quality}=data
 if(!trees.length||!buildings.length||quality?.geometry!=='landcover')return trees
 const cell=16,buckets=new Map(),key=(i,j)=>i+','+j
 for(const [ring,base,top] of buildings){
  for(let i=0,j=ring.length-1;i<ring.length;j=i++){
   const [x,y]=ring[j],[u,v]=ring[i]
   const dx=u-x,dy=v-y,ss=dx*dx+dy*dy
   if(!ss)continue
   const edge={x,y,dx,dy,ss,base,top}
   for(let a=Math.floor(Math.min(x,u)/cell);a<=Math.floor(Math.max(x,u)/cell);a++){
    for(let b=Math.floor(Math.min(y,v)/cell);b<=Math.floor(Math.max(y,v)/cell);b++){
     const id=key(a,b)
     if(!buckets.has(id))buckets.set(id,[])
     buckets.get(id).push(edge)
    }
   }
  }
 }
 return trees.map(item=>{
  const [x,y,z,h,r]=item
  let gap=r
  for(let i=Math.floor((x-r)/cell);i<=Math.floor((x+r)/cell);i++){
   for(let j=Math.floor((y-r)/cell);j<=Math.floor((y+r)/cell);j++){
    for(const wall of buckets.get(key(i,j))||[]){
     if(z>=wall.top||z+h<=wall.base)continue
     const a=x-wall.x,b=y-wall.y
     const t=T.MathUtils.clamp((a*wall.dx+b*wall.dy)/wall.ss,0,1)
     gap=Math.min(gap,Math.hypot(a-t*wall.dx,b-t*wall.dy))
    }
   }
  }
  return gap<r?[x,y,z,h,Math.max(.01,gap*.98)]:item
 })
}

export function forest(group,trees,round=false){
 if(!trees.length)return ()=>{}
 const material=new T.MeshStandardMaterial({vertexColors:true,roughness:.98,side:T.DoubleSide,flatShading:true})
 const limit=round?640:420,variants=Array.from({length:5},()=>({size:0}))
 const tmp=new T.Object3D()
 const items=trees.map(([x,y,z,h,r])=>{
  // Seed by the stem position, not the item order, so switching regions or
  // adding new detections cannot recolor every subsequent tree.
  const seed=Math.imul(Math.round(x*100),73856093)^Math.imul(Math.round(y*100),19349663)
  const rand=random(seed),v=variants[Math.floor(rand()*variants.length)]
  v.size++
  tmp.position.set(x,y,z)
  tmp.scale.set(r,r,h)
  tmp.rotation.z=rand()*Math.PI*2
  tmp.updateMatrix()
  const warm=rand(),lum=.78+.32*rand()
  const color=new T.Color().setRGB(lum*(.76+.43*warm),lum*(.95+.09*warm),lum*(1.1-.38*warm))
  return {v,m:tmp.matrix.clone(),color,sphere:new T.Sphere(new T.Vector3(x,y,z+.5*h),.55*h+r)}
 })
 const meshes=[]
 function batch(detail,id,size){
  const mesh=new T.InstancedMesh(treeGeometry(detail,id,round),material,size)
  mesh.frustumCulled=false
  mesh.count=0
  mesh.setColorAt(0,new T.Color())
  mesh.instanceMatrix.setUsage(T.DynamicDrawUsage)
  mesh.instanceColor.setUsage(T.DynamicDrawUsage)
  meshes.push(mesh)
  group.add(mesh)
  return mesh
 }
 variants.forEach((v,id)=>{
  if(!v.size)return
  v.far=batch(false,id,v.size)
  v.close=batch(true,id,Math.min(v.size,limit))
 })
 const frustum=new T.Frustum(),projection=new T.Matrix4(),last=new T.Matrix4(),near=[]
 let lastPixels=-1
 function write(mesh,item){
  mesh.setMatrixAt(mesh.count,item.m)
  mesh.setColorAt(mesh.count++,item.color)
 }
 return (cam,pixels)=>{
  cam.updateMatrixWorld()
  projection.multiplyMatrices(cam.projectionMatrix,cam.matrixWorldInverse)
  if(pixels===lastPixels&&last.equals(projection))return
  last.copy(projection);lastPixels=pixels
  frustum.setFromProjectionMatrix(projection)
  near.length=0
  for(const mesh of meshes)mesh.count=0
  const scale=pixels*cam.projectionMatrix.elements[5]
  for(const item of items){
   if(!frustum.intersectsSphere(item.sphere))continue
   const projected=item.sphere.radius*scale/(cam.isOrthographicCamera?1:cam.position.distanceTo(item.sphere.center))
   if(projected>(round?82:135)){item.score=projected;near.push(item)}
   else write(item.v.far,item)
  }
  // One global near budget across every variant.
  near.sort((a,b)=>b.score-a.score)
  near.forEach((t,i)=>write(i<limit?t.v.close:t.v.far,t))
  for(const mesh of meshes){
   mesh.visible=mesh.count>0
   if(!mesh.visible)continue
   for(const attr of [mesh.instanceMatrix,mesh.instanceColor]){
    attr.clearUpdateRanges()
    attr.addUpdateRange(0,mesh.count*attr.itemSize)
    attr.needsUpdate=true
   }
  }
 }
}

// Batched geometry in local metres. Holes stay open, and bridge decks have a soffit.
// Same southwest-to-northeast diagonal as Three's PlaneGeometry. Interpolate
// on the actual face, not a bilinear patch through it or the road centerline.
function roadVertex(g,shape,z,x,y,alt){
 if(!z)return [x,y,alt]
 const [h,w]=shape
 x=T.MathUtils.clamp(x,g.x[0],g.x.at(-1));y=T.MathUtils.clamp(y,g.y[0],g.y.at(-1))
 const u=(x-g.x[0])*(w-1)/g.dx,v=(y-g.y[0])*(h-1)/g.dy
 const j=Math.min(h-2,Math.floor(v)),i=Math.min(w-2,Math.floor(u))
 const off=w*j+i,s=u-i,t=v-j
 const height=s>=t?(1-s)*z[off]+(s-t)*z[off+1]+t*z[off+w+1]:(1-t)*z[off]+(t-s)*z[off+w]+s*z[off+w+1]
 return [x,y,height+.035]
}
export function transport(group,data,g,bed){
 const points=[],colors=[]
 const asphalt=new T.Color('#686762'),concrete=new T.Color('#a39885'),water=new T.Color('#257981')
 function emit(p,tint){points.push(...p);colors.push(tint.r,tint.g,tint.b)}
 function quad(a,b,c,d,tint){for(const v of [a,b,c,a,c,d])emit(v,tint)}
 function face(ring,holes,tint,flip=false){
  const xy=path=>path.map(([x,y])=>new T.Vector2(x,y))
  const paths=[ring,...holes].map(path=>path.length>1&&path[0][0]===path.at(-1)[0]&&path[0][1]===path.at(-1)[1]?path.slice(0,-1):path)
  const verts=paths.flat()
  for(const tri of T.ShapeUtils.triangulateShape(xy(paths[0]),paths.slice(1).map(xy))){
   for(const i of flip?tri.reverse():tri)emit(verts[i],tint)
  }
 }
 for(const [path,width] of data.roadPaths||[]){
  const lanes=Math.max(2,Math.min(8,Math.ceil(width/Math.max(1.2,data.spacing))))
  let last
  for(let i=0;i<path.length;i++){
   const [x,y,z]=path[i],a=path[Math.max(0,i-1)],b=path[Math.min(i+1,path.length-1)]
   const dx=b[0]-a[0],dy=b[1]-a[1],r=width/(2*Math.max(.001,Math.hypot(dx,dy)))
   const strip=Array.from({length:lanes+1},(_,k)=>{
    const delta=(1-2*k/lanes)*r
    return roadVertex(g,data.shape,bed,x-dy*delta,y+dx*delta,z)
   })
   if(last)for(let k=0;k<lanes;k++)quad(last[k],last[k+1],strip[k+1],strip[k],asphalt)
   last=strip
  }
 }
 for(const [ring,base,top] of data.bridgeDecks||[]){
  const roof=ring.map(p=>[...p,top]),floor=ring.map(p=>[...p,base])
  face(roof,[],asphalt);face(floor,[],concrete,true)
  for(let i=0,j=ring.length-1;i<ring.length;j=i++)quad(floor[j],floor[i],roof[i],roof[j],concrete)
 }
 for(const [ring,holes] of data.waterPolygons||[])face(ring,holes,water)
 if(points.length)group.add(new T.Mesh(geometry(points,colors),new T.MeshStandardMaterial({vertexColors:true,side:T.DoubleSide,roughness:.76})))
}

export function buildings(group,items){
 if(!items.length)return
 const rand=random(175),points=[],colors=[],uv=[]
 const walls=['#c8bda9','#decbaa','#bbbcaf','#a59f93','#b6b3ad','#b8b4a2']
 const roofs=['#875444','#71726c','#895546','#7a7067','#625b53']
 for(const [ring,start,top] of items){
  const poly=ring.map(p=>new T.Vector2(...p))
  const triangles=T.ShapeUtils.triangulateShape(poly,[])
  const wall=new T.Color(walls[Math.floor(rand()*walls.length)])
  const roof=new T.Color(top-start>25?'#898c87':roofs[Math.floor(rand()*roofs.length)])
  for(const tri of triangles){
   for(const i of tri){
    points.push(...ring[i],top);colors.push(...roof.toArray());uv.push(0,-1)
   }
  }
  const levels=Math.max(1,Math.round((top-start)/3.3))
  for(let i=0;i<poly.length;i++){
   const a=poly[i],b=poly[(i+1)%poly.length]
   const width=Math.max(1,Math.round(a.distanceTo(b)/3.1))
   for(const [k,j] of [[0,0],[1,0],[1,1],[0,0],[1,1],[0,1]]){
    const p=k?b:a
    points.push(p.x,p.y,j?top:start)
    colors.push(...wall.toArray());uv.push(width*k,levels*j)
   }
  }
 }
 const mat=new T.MeshStandardMaterial({side:T.DoubleSide,vertexColors:true,roughness:.86})
 mat.onBeforeCompile=s=>{
  s.vertexShader='varying vec2 facade,plan;\n'+s.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nfacade=uv;plan=position.xy;')
  s.fragmentShader='varying vec2 facade,plan;\n'+s.fragmentShader.replace('#include <color_fragment>',`#include <color_fragment>
    if(facade.y>=0.){
     vec2 q=abs(fract(facade)-.5);
     float d=max(q.x*1.24,q.y);
     float aa=clamp(fwidth(d),.015,.28);
     float windowMask=1.-smoothstep(.235-aa,.235+aa,d);
     float glass=fract(sin(dot(floor(facade),vec2(17.27,78.1)))*716.397);
     vec3 reflection=mix(vec3(.029,.048,.056),vec3(.13,.187,.211),glass*glass);
     diffuseColor.rgb*=1.-.16*smoothstep(.45,.48,q.x);
     float frame=1.-smoothstep(.012,.035,min(q.x,q.y));
     float sill=smoothstep(.38,.41,q.y);
     diffuseColor.rgb*=1.-.21*sill;
     diffuseColor.rgb=mix(diffuseColor.rgb,reflection,windowMask*(.9-.33*frame));
    }else {
     diffuseColor.rgb*=.97+.03*cos(plan.x*3.14);
    }`)
 }
 group.add(new T.Mesh(geometry(points,colors,uv),mat))
}

// A map-aligned land cover and a projected contact-shadow layer, sampled by the terrain shader.
export function groundMaterial(data,g,mask,contour){
 const [h,w]=data.maskShape
 const map=new T.DataTexture(mask,w,h,T.RedFormat)
 map.needsUpdate=true
 const canvas=document.createElement('canvas')
 canvas.width=w;canvas.height=h
 const ctx=canvas.getContext('2d')
 ctx.scale((w-1)/g.dx,(h-1)/g.dy);ctx.translate(-g.x[0],-g.y[0])
 ctx.fillStyle='rgba(0,0,0,.52)'
 for(const [ring,base,top] of data.buildings){
  const dz=top-base
  for(let i=0;i<ring.length;i++){
   const [x,y]=ring[i],[u,v]=ring[(i+1)%ring.length]
   ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(u,v);ctx.lineTo(u+dz*.44,v+dz*.66);ctx.lineTo(x+dz*.44,y+dz*.66);ctx.fill()
  }
 }
 ctx.fillStyle='rgba(0,0,0,.50)'
 for(const [x,y,z,ht,r] of data.trees){
  ctx.beginPath();ctx.ellipse(x+ht*.21,y+ht*.31,r+ht*.35,r*.92,.983,0,2*Math.PI);ctx.fill()
 }
 const shadow=new T.CanvasTexture(canvas)
 shadow.flipY=false
 const mat=new T.MeshStandardMaterial({roughness:1,side:T.DoubleSide})
 mat.userData={cover:map,shade:shadow}
 mat.onBeforeCompile=s=>{
  s.uniforms.cover={value:map};s.uniforms.shade={value:shadow};s.uniforms.contour=contour
  s.vertexShader='varying vec2 plat;varying vec3 pointENU;\n'+s.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nplat=uv;pointENU=position;')
  s.fragmentShader=`
   float hashWorld(vec2 p){
    vec3 a=fract(p.xyx*vec3(.1031,.1081,.0973));
    a+=dot(a,a.yzx+33.33);
    return fract((a.x+a.y)*a.z);
   }
   float groundNoise(vec2 p){
    vec2 i=floor(p),f=fract(p);
    f=f*f*(3.-2.*f);
    return mix(mix(hashWorld(i),hashWorld(i+vec2(1.,0.)),f.x),mix(hashWorld(i+vec2(0.,1.)),hashWorld(i+1.),f.x),f.y);
   }
   `+'uniform sampler2D cover,shade;uniform float contour;varying vec2 plat;varying vec3 pointENU;\n'+s.fragmentShader.replace('#include <map_fragment>',`#include <map_fragment>
   float kind=floor(texture2D(cover,plat).r*255.+.5);
   vec2 q=pointENU.xy;
   float steep=abs(normalize(cross(dFdx(pointENU),dFdy(pointENU))).z);

   float fine=1.-smoothstep(.05,.66,length(fwidth(q)));
   float grit=mix(.5,groundNoise(q*5.),fine);
   float clay=.48*groundNoise(q*.047)+.35*groundNoise(q*.28)+.17*grit;
   vec3 rock=mix(vec3(.135,.127,.104),vec3(.40,.361,.28),clay);
   vec3 turf=mix(vec3(.060,.101,.043),vec3(.293,.267,.114),clay);
   vec3 loam=mix(rock,turf,smoothstep(.58,.91,steep+.27*(clay-.5)));
   if(kind==1.)loam=mix(loam,vec3(.148,.24,.065),.67);
   if(kind==2.)loam=mix(loam,vec3(.074,.088,.038),.75);
   if(kind==3.)loam=vec3(.026,.139,.171);
   if(kind==4.||kind==5.)loam=vec3(.175,.167,.155);
   if(kind==0.&&${data.buildings.length>16?'true':'false'})loam=mix(rock,vec3(.335,.298,.256),.73);
   diffuseColor.rgb=loam*(.68+.36*clay+.28*grit);
   diffuseColor.rgb*=1.-.81*texture2D(shade,plat).a;
   float band=abs(fract(pointENU.z/10.+.5)-.5);
   diffuseColor.rgb=mix(diffuseColor.rgb,vec3(.2,.91,.75),contour*(1.-smoothstep(.0,max(.001,fwidth(pointENU.z)*.08),band))*.7);`)
 }
 return mat
}

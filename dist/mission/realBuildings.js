import * as T from 'three'

// Presentation only. The survey footprint and its existing upper elevation bound
// are authoritative. Roof pitches, cladding, window and door layouts are inferred.
const clamp=T.MathUtils.clamp
const paint=hex=>new T.Color(hex)
const cladding=['#b6ada0','#c9c0ad','#b6b6b0','#b19785','#b9b2a3','#a69e94','#c3bcaf'].map(paint)
const frame=paint('#cfcac0'),sill=paint('#a29d92'),reveal=paint('#514c47'),plinth=paint('#8c8276')
const glass=paint('#293b40'),sky=paint('#93a7b3'),wood=paint('#694e3d')
const at=(p,z)=>[p.x,p.y,z]
const lerp=(a,b,t)=>a.clone().lerp(b,t)

// Keep the entire neighbourhood to three draw calls, including the trim.
function batch(group,name){
 const xyz=[],rgb=[],uv=[],indices=[],roofLocal=[]
 function vertex(p,c,u,v){
  xyz.push(...p);rgb.push(c.r,c.g,c.b);uv.push(u,v)
 }
 return {
  triangle(points,tint,g,local){
   const i=xyz.length/3
   for(const [x,y,z] of points){
    vertex([x,y,z],tint,(x-g.x[0])/g.dx,(y-g.y[0])/g.dy)
    roofLocal.push(...local(x,y))
   }
   indices.push(i,i+1,i+2)
  },
  quad(a,b,c,d,bottom,top=bottom){
   const i=xyz.length/3
   vertex(a,bottom,0,a[2]);vertex(b,bottom,1,b[2]);vertex(c,top,1,c[2]);vertex(d,top,0,d[2])
   indices.push(i,i+1,i+2,i,i+2,i+3)
  },
  finish(material){
   if(!indices.length)return
   const geo=new T.BufferGeometry()
   for(const [key,data,size] of [['position',xyz,3],['color',rgb,3],['uv',uv,2]])
    geo.setAttribute(key,new T.Float32BufferAttribute(data,size))
   if(roofLocal.length)geo.setAttribute('roofLocal',new T.Float32BufferAttribute(roofLocal,4))
   geo.setIndex(indices);geo.computeVertexNormals()
   const mesh=new T.Mesh(geo,material())
   mesh.name=name;mesh.userData.visualOnly=true
   group.add(mesh)
   return mesh
  }
 }
}

// A fourth-angle mean treats all parallel and perpendicular street-facing
// edges alike. Use the short axis for the pitch even on rotated L-shaped homes.
function roofShape(ring,base,top,detailed,hip){
 let x=0,y=0
 for(let i=0;i<ring.length;i++){
  const v=ring[(i+1)%ring.length].clone().sub(ring[i]),w=v.lengthSq()
  x+=w*Math.cos(4*v.angle());y+=w*Math.sin(4*v.angle())
 }
 function span(angle){
  const dir=new T.Vector2(Math.cos(angle),Math.sin(angle))
  let lo=Infinity,hi=-Infinity
  for(const p of ring){const t=p.dot(dir);lo=Math.min(lo,t);hi=Math.max(hi,t)}
  return {dir,mid:(lo+hi)/2,r:(hi-lo)/2}
 }
 const angle=Math.atan2(y,x)/4
 const [short,long]=[span(angle),span(angle+Math.PI/2)].sort((a,b)=>a.r-b.r)
 const h=top-base
 const rise=detailed&&h>2.8&&h<15&&long.r<19&&short.r>1.2?
  Math.min(short.r*.39,h*.33,h-2.55,3.25):0
 const slopes=[],pitch=rise/short.r
 if(rise)for(const axis of hip?[short,long]:[short]){
  for(const sign of [1,-1]){
   slopes.push(p=>top-rise+(axis.r+sign*(p.dot(axis.dir)-axis.mid))*pitch)
  }
 }
 if(!slopes.length)slopes.push(()=>top)
 // Local metres and signed half-extents encode the two ridge types. The
 // orthophoto keeps its own exact east/north UVs, independent of this frame.
 return {slopes,eave:top-rise,local:(x,y)=>[
  x*long.dir.x+y*long.dir.y-long.mid,x*short.dir.x+y*short.dir.y-short.mid,
  rise?long.r:0,hip?short.r:-short.r]}
}

// Intersect each triangulated footprint face with each roof plane's domain.
// Splitting at the ridges preserves concave courtyards and exact ortho UVs.
function clip(poly,distance){
 const result=[]
 let a=poly.at(-1),da=distance(a)
 for(const b of poly){
  const db=distance(b)
  if(da*db<0)result.push(lerp(a,b,da/(da-db)))
  if(db>=0)result.push(b)
  a=b;da=db
 }
 return result
}
function roofFaces(batch,ring,slopes,g,tone,local){
 for(const tri of T.ShapeUtils.triangulateShape(ring,[])){
  for(const plane of slopes){
   let poly=tri.map(i=>ring[i])
   for(const other of slopes)if(other!==plane&&poly.length)poly=clip(poly,p=>other(p)-plane(p))
   for(let i=2;i<poly.length;i++){
    const vertices=[poly[0],poly[i-1],poly[i]].map(p=>at(p,plane(p)))
    const [a,b,c]=vertices.map(p=>new T.Vector3(...p))
    const normal=b.sub(a).cross(c.sub(a))
    if(Math.abs(normal.z)<1e-8)continue
    if(normal.z<0){normal.negate();vertices.reverse()}
    normal.normalize()
    // Imagery already contains lighting. Only a slight change at the folds.
    const tint=tone.clone().multiplyScalar(.97+.24*normal.x+.13*normal.y)
    batch.triangle(vertices,tint,g,local)
   }
  }
 }
}

function roofMaterial(texture){
 const mat=new T.MeshBasicMaterial({map:texture||null,vertexColors:true,toneMapped:false})
 mat.onBeforeCompile=shader=>{
  shader.uniforms.roofTexel={value:new T.Vector2(1/(texture?.image?.width||1),1/(texture?.image?.height||1))}
  shader.vertexShader='attribute vec4 roofLocal; varying vec4 roofFrame;\n'+
   shader.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nroofFrame=roofLocal;')
  shader.fragmentShader=`
   varying vec4 roofFrame;
   uniform vec2 roofTexel;
   float roofNoise(vec2 p){
    vec3 a=fract(p.xyx*vec3(.1031,.11369,.13787));
    a+=dot(a,a.yzx+19.19);
    return fract((a.x+a.y)*a.z);
   }
  `+shader.fragmentShader.replace('#include <map_fragment>',`#include <map_fragment>
   // The image supplies the actual roof colours. Add some edge contrast
   // within the source resolution, then a separate, scale-limited finish.
   #ifdef USE_MAP
    vec2 stepUV=roofTexel*.84;
    vec3 mean=.25*(texture2D(map,vMapUv+stepUV).rgb+texture2D(map,vMapUv-stepUV).rgb+
                  texture2D(map,vMapUv+vec2(stepUV.x,-stepUV.y)).rgb+
                  texture2D(map,vMapUv+vec2(-stepUV.x,stepUV.y)).rgb);
    vec3 contrast=clamp(diffuseColor.rgb-mean,vec3(-.12),vec3(.12));
    diffuseColor.rgb=max(diffuseColor.rgb*.83,diffuseColor.rgb+.32*contrast);
   #endif
   vec2 q=roofFrame.xy;
   float px=max(.001,length(fwidth(q)));
   float fine=1.-smoothstep(.035,.31,px);
   float finish=1.+.19*fine*(roofNoise(floor(q*31.))-.5);
   if(roofFrame.z>0.){
    vec2 inset=abs(roofFrame.zw)-abs(q);
    bool hip=roofFrame.w>0.;
    bool endFace=hip&&inset.x<inset.y;
    // Overlapping asphalt shingle courses. Staggered joints break up
    // repetition, and a pixel footprint suppresses stripes at distance.
    float along=endFace?q.y:q.x;
    float row=(endFace?inset.x:inset.y)/.168;
    vec2 tile=vec2(along/.39+floor(row)*.47,row);
    float grain=roofNoise(floor(tile));
    float line=1.-smoothstep(.0,.17+.5*px,fract(row));
    finish+=fine*(.23*(grain-.5)-.17*line+.019);
    float ridge=abs(q.y);
    if(hip)ridge=min(endFace?1000.:ridge,abs(inset.x-inset.y)*.7071);
    float cap=1.-smoothstep(.054,.117+px*.53,ridge);
    float seam=1.-smoothstep(.021,.062+px*.4,abs(ridge-.143));
    finish+=(.18*cap-.25*seam)*(1.-smoothstep(.14,.62,px));
   }
   diffuseColor.rgb*=finish;
  `)
 }
 return mat
}

function wallShell(walls,trim,a,b,base,slopes,wall,detail){
 // Split the wall cap on the very same planes as the roof (including gables).
 for(const plane of slopes){
  let lo=0,hi=1
  for(const other of slopes)if(other!==plane){
   const u=other(a)-plane(a),v=other(b)-plane(b)
   if(u<0&&v<0){hi=0;break}
   if(u<0)lo=Math.max(lo,u/(u-v))
   if(v<0)hi=Math.min(hi,u/(u-v))
  }
  if(hi-lo<1e-6)continue
  const p=lerp(a,b,lo),q=lerp(a,b,hi),z=plane(p),h=plane(q)
  const lip=detail?Math.min(.18,(Math.min(z,h)-base)*.12):0
  const band=lip*3.45
  walls.quad(at(p,base),at(q,base),at(q,h-band),at(p,z-band),wall.clone().multiplyScalar(.62),wall)
  if(!lip)continue
  walls.quad(at(p,z-band),at(q,h-band),at(q,h-lip),at(p,z-lip),wall,wall.clone().multiplyScalar(.47))
  const n=new T.Vector2(q.y-p.y,p.x-q.x).setLength(lip*.84)
  const u=p.clone().add(n),v=q.clone().add(n)
  trim.quad(at(p,z-lip),at(q,h-lip),at(v,h-lip),at(u,z-lip),reveal)
  trim.quad(at(u,z-lip),at(v,h-lip),at(v,h),at(u,z),sill,frame)
  trim.quad(at(u,z),at(v,h),at(q,h),at(p,z),reveal)
 }
}

// Select one street frontage. Small paths are often rear walks or driveways.
function frontage(ring,streets){
 let best=Infinity,index=-1
 for(let i=0;i<ring.length;i++){
  const a=ring[i],b=ring[(i+1)%ring.length],length=a.distanceTo(b)
  if(length<3)continue
  const mid=lerp(a,b,.5)
  for(const [x,y] of streets){
   const dx=x-mid.x,dy=y-mid.y
   const facing=(dx*(b.y-a.y)-dy*(b.x-a.x))/length
   if(facing<=0)continue
   const score=(dx*dx+dy*dy)/facing-Math.min(length,11)*.42
   if(score<best){best=score;index=i}
  }
 }
 return best<55?index:-1
}

function facade(trim,a,b,base,ground,eave,levels,front,style){
 const width=a.distanceTo(b),dx=(b.x-a.x)/width,dy=(b.y-a.y)/width
 const pos=(u,z,out)=>[a.x+dx*u+dy*out,a.y+dy*u-dx*out,z]
 function panel(x,w,z,h,depth,c,upper=c){
  trim.quad(pos(x,z,depth),pos(x+w,z,depth),pos(x+w,z+h,depth),pos(x,z+h,depth),c,upper)
 }
 const height=eave-ground-.26
 if(width<1.1||height<2.15)return
 const step=height/levels
 const aspect=Math.abs(Math.sin(a.x*3.76+b.y*1.53))
 const sash=style<.28?reveal:style<.51?sill:frame
 panel(.02,width-.04,base,ground+.27-base,.022,plinth)
 for(let level=0;level<levels;level++){
  const floor=ground+level*step,entry=level===0&&front
  let start=.34
  if(entry&&width>7.8&&height<9){
   const w=width>10?4.9:3.12,h=Math.min(2.37,step-.2)
   panel(start,w,floor,h,.035,reveal)
   panel(start+.11,w-.22,floor,h-.13,.054,sill,frame)
   for(let j=1;j<5;j++)panel(start+.11,w-.22,floor+(h-.13)*j/5,.028,.062,plinth)
   start+=w+.46
  }
  if(entry){
   const h=Math.min(2.28,step-.08)
   panel(start,1.24,floor,h,.038,frame)
   panel(start+.09,1.06,floor,h-.1,.055,wood)
   panel(start+.22,.8,floor+h-.88,.62,.066,glass,sky)
   start+=1.81
  }
  const span=width-start-.34,n=clamp(Math.floor((span+.86)/(3.2+aspect*.99)),0,10)
  for(let i=0;i<n;i++){
   const key=Math.abs(Math.sin((a.x+b.y+i*7.1)*8.35))
   const picture=level===0&&key>.82&&span/n>3.2
   const panes=picture?3:key<.28?1:2
   const w=Math.min(picture?2.54:panes===1?.98:1.49+style*.38,span/n-.54)
   const h=Math.min(picture?1.78:1.29+aspect*.22,step*.52)
   const x=start+span*(i+.5+(key-.5)*.11)/n-w*.5,z=floor+step*.77-h
   const reflection=glass.clone().lerp(sky,.10+.31*(1+Math.cos(x*73+level*23)))
   panel(x-.065,w+.13,z-.055,h+.15,.024,reveal)
   panel(x,w,z,h,.042,sash)
   const pitch=(w-.10)/panes
   for(let j=0;j<panes;j++)panel(x+.078+j*pitch,pitch-.056,z+.08,h-.16,.05,glass,reflection)
   if(panes===1||style>.68)panel(x+.07,w-.14,z+h*.55,.05,.057,sash)
   panel(x-.073,w+.146,z-.066,.097,.093,sill,frame)
  }
 }
}

function siding(){
 // Fine courses use mipmaps so they disappear naturally in the aerial view.
 const data=new Uint8Array(32*4)
 for(let i=0;i<32;i++){
  const v=i===0?178:i===1?207:255-i*.66
  data.set([v,v,v,255],4*i)
 }
 const map=new T.DataTexture(data,1,32)
 map.wrapT=T.RepeatWrapping;map.repeat.y=1/.185
 map.generateMipmaps=true;map.magFilter=T.LinearFilter;map.minFilter=T.LinearMipmapLinearFilter
 map.needsUpdate=true
 return map
}

// Rasterise in survey coordinates. Sampling this mask in the ground shader
// keeps contact on the displayed DEM without a second, floating terrain mesh.
function buildingShade(g){
 const scale=Math.min(5,1536/Math.max(g.dx,g.dy))
 const w=Math.max(1,Math.round(g.dx*scale)),h=Math.max(1,Math.round(g.dy*scale))
 const contact=new Uint8Array(w*h),cast=new Uint8Array(w*h)
 function add(ring,height){
  const xy=ring.map(p=>[(p.x-g.x[0])*w/g.dx,(p.y-g.y[0])*h/g.dy])
  let low=h,high=0
  for(const [,y] of xy){low=Math.min(low,y);high=Math.max(high,y)}
  // A short, soft penumbra. Leave the long, measured shadows in the
  // orthophoto intact instead of imposing a second full sun model.
  const reach=Math.min(2.3,height*.26)*scale
  const dx=Math.round(-reach*.83),dy=Math.round(-reach*.55)
  for(let j=Math.max(0,Math.floor(low));j<Math.min(h,Math.ceil(high));j++){
   const y=j+.5,hits=[]
   let [x0,y0]=xy.at(-1)
   for(const [x1,y1] of xy){
    if((y1>y)!==(y0>y))hits.push(x0+(x1-x0)*(y-y0)/(y1-y0))
    x0=x1;y0=y1
   }
   hits.sort((a,b)=>a-b)
   for(let k=1;k<hits.length;k+=2){
    const a=Math.round(hits[k-1]),b=Math.round(hits[k])
    contact.fill(255,j*w+clamp(a,0,w),j*w+clamp(b,0,w))
    const row=j+dy
    if(row>=0&&row<h)cast.fill(255,row*w+clamp(a+dx,0,w),row*w+clamp(b+dx,0,w))
   }
  }
 }
 function finish(){
  const scratch=new Uint8Array(w*h)
  function blur(data,r){
   const n=2*r+1
   for(let y=0;y<h;y++){
    let sum=0
    for(let x=-r;x<w;x++){
     if(x+r<w)sum+=data[y*w+x+r]
     if(x>r)sum-=data[y*w+x-r-1]
     if(x>=0)scratch[y*w+x]=sum/n
    }
   }
   for(let x=0;x<w;x++){
    let sum=0
    for(let y=-r;y<h;y++){
     if(y+r<h)sum+=scratch[(y+r)*w+x]
     if(y>r)sum-=scratch[(y-r-1)*w+x]
     if(y>=0)data[y*w+x]=sum/n
    }
   }
  }
  const near=Math.max(1,Math.round(.33*scale))
  blur(contact,near);blur(contact,near)
  blur(cast,Math.max(1,Math.round(.58*scale)));blur(cast,near)
  for(let i=0;i<contact.length;i++)contact[i]=Math.min(146,contact[i]*.78+cast[i]*.23)
  const map=new T.DataTexture(contact,w,h,T.RedFormat)
  map.generateMipmaps=true;map.minFilter=T.LinearMipmapLinearFilter;map.magFilter=T.LinearFilter
  map.needsUpdate=true
  return map
 }
 return {add,finish}
}

export function realBuildings(group,d,g,texture){
 const items=d.buildings||[]
 if(!items.length)return
 const roofs=batch(group,'orthoRoofs'),walls=batch(group,'buildingWalls'),trim=batch(group,'residentialDetails')
 const shadows=buildingShade(g)
 const streets=[]
 if(items.length<=300)for(const [path,width] of d.roadPaths||[]){
  if(width<3)continue
  for(let j=0;j<path.length&&streets.length<2048;j+=2)streets.push(path[j])
 }
 const tone=paint(texture?'#ffffff':'#736e69')
 // Bound memory on dense imports by the number of potential window bays,
 // including upper storeys. Exhaustion only omits trim and roof folds.
 let budget=16000
 for(const [points,base,top] of items){
  if(!Number.isFinite(base)||!Number.isFinite(top)||top<=base)continue
  const ring=[]
  for(const [x,y] of points){
   const p=new T.Vector2(x,y)
   if(Number.isFinite(x)&&Number.isFinite(y)&&(!ring.length||ring.at(-1).distanceTo(p)>.001))ring.push(p)
  }
  if(ring.length>1&&ring[0].distanceTo(ring.at(-1))<.001)ring.pop()
  if(ring.length<3||Math.abs(T.ShapeUtils.area(ring))<.01)continue
  if(T.ShapeUtils.isClockWise(ring))ring.reverse()
  const {x,y}=ring[0],style=Math.abs(Math.sin(57*x+173*y)*7621)%1
  const wall=cladding[Math.floor(style*cladding.length)]
  const bays=ring.reduce((n,p,i)=>n+Math.min(10,Math.ceil(p.distanceTo(ring[(i+1)%ring.length])/3.25)),0)
  const cost=bays*clamp(Math.ceil((top-base)/3),1,32)
  const detail=items.length<=300&&ring.length<=96&&budget>=cost
  if(detail)budget-=cost
  const datum=p=>{
   const z=g.bed?.(p.x,p.y)
   return Number.isFinite(z)?clamp(z,base,top):base+.35
  }
  const grade=ring.reduce((sum,p)=>sum+datum(p),0)/ring.length
  const {slopes,eave,local}=roofShape(ring,grade,top,detail,style<.68)
  // Keep floor lines continuous around corners. Only the street entrance
  // follows the local slope. Downhill sides expose more of the foundation.
  const levels=clamp(Math.round((eave-grade-.26)/3.15),1,32)
  roofFaces(roofs,ring,slopes,g,tone,local)
  shadows.add(ring,Math.max(0,eave-grade))
  const front=detail?frontage(ring,streets):-1
  for(let i=0;i<ring.length;i++){
   const a=ring[i],b=ring[(i+1)%ring.length]
   wallShell(walls,trim,a,b,base,slopes,wall,detail)
   if(detail){
    const ground=i===front?clamp(datum(lerp(a,b,.5)),grade-.65,grade+.65):grade
    facade(trim,a,b,base,ground,eave,levels,i===front,style)
   }
  }
 }
 roofs.finish(()=>roofMaterial(texture))
 const shell=walls.finish(()=>new T.MeshLambertMaterial({map:siding(),vertexColors:true}))
 trim.finish(()=>new T.MeshLambertMaterial({vertexColors:true,side:T.DoubleSide}))
 if(!shell)return null
 const shade=shadows.finish()
 shell.geometry.addEventListener('dispose',()=>shade.dispose())
 return shade
}

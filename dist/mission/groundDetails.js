import * as T from 'three'

// Close-range visual inference only. These small patches never enter the
// elevation, obstacle or route data. North is +Y, and DEM row zero is south.
const clamp=T.MathUtils.clamp
const idle={draw(){},dispose(){}}

function inspectSurface(g,map,buildings){
 const image=map?.image,d=g.site.scene
 if(!image?.width||!image.height)return
 const scale=Math.min(1,1536/Math.max(image.width,image.height))
 const canvas=document.createElement('canvas')
 const w=canvas.width=Math.max(1,Math.round(image.width*scale))
 const h=canvas.height=Math.max(1,Math.round(image.height*scale))
 const c=canvas.getContext('2d',{willReadFrequently:true})
 if(!c)return
 // Canvas pixels are sampled in the same south-to-north order as the DEM.
 if(map.flipY)c.setTransform(1,0,0,-1,0,h)
 c.drawImage(image,0,0,w,h)
 const sx=w/g.dx,sy=h/g.dy
 c.setTransform(sx,0,0,sy,-g.x[0]*sx,-g.y[0]*sy)
 c.fillStyle=c.strokeStyle='#000'
 c.lineCap=c.lineJoin='round'
 function path(ring,width){
  if(!ring?.length)return
  c.beginPath()
  for(const [x,y] of ring)c.lineTo(x,y)
  if(!width){c.closePath();c.fill()}
  c.lineWidth=(width||0)+1.4;c.stroke()
 }
 for(const [ring] of buildings||[])path(ring)
 for(const [ring] of d.bridgeDecks||[])path(ring)
 for(const [ring] of d.waterPolygons||[])path(ring)
 for(const [line,width] of d.roadPaths||[])path(line,Math.max(1,width))
 for(const [x,y,,,radius] of d.trees||[]){
  if(!(radius>0))continue
  c.beginPath();c.arc(x,y,radius+.35,0,Math.PI*2);c.fill()
 }
 return {w,h,rgb:c.getImageData(0,0,w,h).data}
}

// Each patch shares a small mesh. Vertex Z is relative to its own triangular
// ground plane; blades rise vertically, while pebbles sit partly in the slope.
function geometry(grass){
 const points=[],tones=[]
 const vertex=(p,t)=>{points.push(...p);tones.push(t)}
 if(grass){
  for(let i=0;i<8;i++){
   const angle=i*2.4,x=Math.cos(angle),y=Math.sin(angle)
   const r=.08+.33*(i%4),width=.078+.026*(i%3)
   const z=1-r*.43,lean=r+.18
   const base=[x*r*.42,y*r*.42,-.13]
   const a=[base[0]-y*width,base[1]+x*width,base[2]]
   const b=[base[0]+y*width,base[1]-x*width,base[2]]
   const tip=[x*lean,y*lean,z]
   vertex(a,.34);vertex(b,.53);vertex(tip,1.46+.29*(i%3))
  }
 }else{
  const base=[[-1,-.28,-.48],[-.18,-.86,-.54],[.87,-.34,-.53],[.95,.46,-.48],[-.48,.74,-.51]]
  const lip=[[-.84,-.2,.47],[-.16,-.52,.81],[.55,-.3,.48],[.59,.31,.34],[-.38,.63,.5]]
  for(let i=0;i<5;i++){
   const j=(i+1)%5
   const side=.57+.21*Math.cos(i*2.3)
   vertex(base[i],.29);vertex(base[j],.32);vertex(lip[j],side)
   vertex(lip[j],side);vertex(lip[i],side);vertex(base[i],.29)
   vertex(lip[i],side+.3);vertex(lip[j],side+.3);vertex([-.16,.02,1],1.26)
  }
 }
 const geo=new T.InstancedBufferGeometry()
 geo.setAttribute('position',new T.Float32BufferAttribute(points,3))
 geo.setAttribute('tone',new T.Float32BufferAttribute(tones,1))
 return geo
}

function layer(parent,data,grass,mat,bounds){
 if(!data.length)return
 const geo=geometry(grass),instances=new T.InstancedInterleavedBuffer(new Float32Array(data),11)
 for(const [name,size,offset] of [['rootPoint',3,0],['gradient',2,3],['sizeAngle',3,5],['pigment',3,8]])
  geo.setAttribute(name,new T.InterleavedBufferAttribute(instances,size,offset))
 geo.instanceCount=instances.count
 geo.boundingBox=bounds
 geo.boundingSphere=bounds.getBoundingSphere(new T.Sphere())
 const mesh=new T.Mesh(geo,mat)
 mesh.name=grass?'meadow-tufts':'scree-fragments'
 mesh.raycast=()=>{}
 parent.add(mesh)
}

function material(view){
 return new T.ShaderMaterial({
  uniforms:{view},side:T.DoubleSide,
  vertexShader:`
   uniform vec2 view;
   attribute vec3 rootPoint,sizeAngle,pigment;
   attribute vec2 gradient;
   attribute float tone;
   varying vec3 tint;
   void main(){
    vec4 pt=modelViewMatrix*vec4(rootPoint,1.);
    float pixels=view.x/max(1.,mix(-pt.z,1.,view.y));
    float fade=smoothstep(2.85,8.2,pixels);
    vec2 axis=sizeAngle.xy;
    vec2 offset=mat2(axis.x,axis.y,-axis.y,axis.x)*position.xy*fade;
    float z=dot(offset,gradient)+position.z*sizeAngle.z*fade;
    gl_Position=projectionMatrix*(pt+modelViewMatrix*vec4(offset,z,0.));
    float sun=dot(normalize(vec3(-gradient,1.)),normalize(vec3(-.46,-.56,1.)));
    float sideLight=.13*dot(normalize(axis),vec2(.68,.73));
    tint=pigment*tone*(.88+.27*sun+sideLight);
   }`,
  fragmentShader:`
   varying vec3 tint;
   void main(){
    gl_FragColor=vec4(tint,1.);
    #include <colorspace_fragment>
   }`
 })
}

export function groundDetails(group,g,bed,map,cover,buildings){
 const d=g.site.scene,[rows,cols]=d.shape||[]
 if(!bed||bed.length!==rows*cols||rows<2||cols<2||!g.dx||!g.dy)return idle
 let photo
 try{photo=inspectSurface(g,map,buildings)}
 catch{return idle} // A cross-origin image may render but forbid pixel reads.
 if(!photo)return idle
 const {rgb,w,h}=photo,shade=cover?.image
 const x0=g.x[0],y0=g.y[0],sx=(cols-1)/g.dx,sy=(rows-1)/g.dy
 const nx=clamp(Math.ceil(g.dx/74),1,8),ny=clamp(Math.ceil(g.dy/74),1,8)
 const blocks=Array.from({length:nx*ny},()=>({grass:[],stone:[],bounds:new T.Box3()}))
 let seed=185731
 const rand=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296)
 const linear=Array.from({length:256},(_,v)=>T.ColorManagement.toWorkingColorSpace(new T.Color(v/255,0,0),T.SRGBColorSpace).r)
 const count=Math.min(142000,Math.ceil(g.dx*g.dy*1.3))
 // Vary patch spacing, spread and colour independently. Resample every
 // individual root so no clump crosses a path or hovers above a break in slope.
 for(let k=0;k<count;k++){
  const cx=rand()*g.dx,cy=rand()*g.dy
  const spread=.35+rand()*1.28
  const n=2+Math.floor(rand()*3)
  for(let j=0;j<n;j++){
   const x=cx+(rand()-.5)*spread,y=cy+(rand()-.5)*spread
   if(x<.28||y<.28||x>=g.dx-.28||y>=g.dy-.28)continue
   const u=x/g.dx,v=y/g.dy
   if(shade?.data){
    const p=Math.floor(u*shade.width)+Math.floor(v*shade.height)*shade.width
    if(shade.data[p]>17||shade.data[p-1]>48||shade.data[p+1]>48||
       shade.data[p-shade.width]>48||shade.data[p+shade.width]>48)continue
   }
   const p=4*(Math.floor(u*w)+Math.floor(v*h)*w)
   const r=rgb[p],green=rgb[p+1],b=rgb[p+2]
   if(green<42||green>212||b>green+4||rgb[p+3]<230)continue
   const a=x*sx,c=y*sy,i=Math.floor(a),l=Math.floor(c),s=a-i,t=c-l
   const off=l*cols+i,z0=bed[off],z1=bed[off+1],z2=bed[off+cols],z3=bed[off+cols+1]
   const du=s>=t?z1-z0:z3-z2,dv=s>=t?z3-z1:z2-z0
   const z=z0+s*du+t*dv,dx=du*sx,dy=dv*sy,slope=Math.hypot(dx,dy)
   if(!Number.isFinite(z)||slope>1.85)continue
   const chroma=green-b
   const alive=chroma>Math.max(12,.14*green)&&green>=r-4&&r>b+4&&slope<1.17
   const rock=chroma<.17*green&&Math.abs(green-r)<19&&r>67&&slope>.24
   if(!alive&&!rock)continue
   const patch=.5+.25*Math.sin(cx*.52+cy*.14)+.25*Math.sin(cy*.79-cx*.29)
   if(rand()>(alive?.19+.59*patch:.15+.38*patch))continue
   const angle=rand()*6.2832,size=rand()**2
   const radius=alive?.09+.18*size:.065+.20*size
   const height=alive?.095+(.13+.13*patch)*size:.038+radius*(.27+.39*rand())
   const light=.79+.49*rand(),straw=alive&&rand()<.16
   const block=blocks[Math.floor(u*nx)+Math.floor(v*ny)*nx]
   const instances=alive?block.grass:block.stone
   instances.push(x+x0,y+y0,z,dx,dy,radius*Math.cos(angle),radius*Math.sin(angle),height,
     linear[r]*light*(straw?1.48:1),linear[green]*light*(straw?1.18:1),linear[b]*light)
   const {bounds}=block
   bounds.min.z=Math.min(bounds.min.z,z);bounds.max.z=Math.max(bounds.max.z,z)
  }
 }
 if(!blocks.some(b=>b.grass.length||b.stone.length))return idle
 const node=new T.Group(),view={value:new T.Vector2()}
 node.name='ground-details';node.visible=false;node.userData.visualOnly=true
 const mat=material(view)
 for(let j=0;j<ny;j++)for(let i=0;i<nx;i++){
  const {grass,stone,bounds}=blocks[j*nx+i]
  if(!grass.length&&!stone.length)continue
  bounds.min.x=x0+g.dx*i/nx;bounds.min.y=y0+g.dy*j/ny
  bounds.max.x=x0+g.dx*(i+1)/nx;bounds.max.y=y0+g.dy*(j+1)/ny
  bounds.expandByScalar(.85)
  layer(node,grass,true,mat,bounds);layer(node,stone,false,mat,bounds)
 }
 group.add(node)
 return {
  draw(cam,pixels){
   const scale=.5*pixels*cam.projectionMatrix.elements[5]
   const ortho=!!cam.isOrthographicCamera
   const top=Math.abs(cam.matrixWorld.elements[10])>.995
   node.visible=false
   if(top)return
   for(const mesh of node.children){
    const distance=ortho?1:Math.max(1,mesh.geometry.boundingBox.distanceToPoint(cam.position))
    mesh.visible=scale/distance>2.85
    if(mesh.visible)node.visible=true
   }
   view.value.set(scale,ortho?1:0)
  },
  dispose(){
   group.remove(node)
   for(const mesh of node.children)mesh.geometry.dispose()
   mat.dispose()
   node.clear()
  }
 }
}

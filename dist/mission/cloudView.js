import * as T from 'three'
import {GLTFLoader} from '../vendor/GLTFLoader.js'
import {triangles} from './terrainMesh.js'

// Byte layout is shared with cloud_scene.py. Each vertex is a real LAS return.
export function cloudObject(meta,bytes){
 const stride=meta.rgb_max?8:5
 if(bytes.byteLength!==meta.point_count*stride*2)throw Error('点云长度不匹配')
 const geometry=new T.BufferGeometry(),data=new Uint16Array(bytes)
 const packed=new T.InterleavedBuffer(data,stride)
 if(meta.rgb_max)geometry.setAttribute('measured',new T.InterleavedBufferAttribute(packed,3,5,false))
 geometry.setAttribute('position',new T.InterleavedBufferAttribute(packed,3,0,true))
 geometry.setAttribute('echo',new T.InterleavedBufferAttribute(packed,2,3,false))
 const low=new T.Vector3().fromArray(meta.point_bounds)
 const span=new T.Vector3().fromArray(meta.point_bounds,3).sub(low)
 const material=new T.ShaderMaterial({
  uniforms:{low:{value:low},span:{value:span},px:{value:1},size:{value:meta.spacing_m},
   classified:{value:!meta.rgb_max},cutout:{value:new T.Vector4(0,0,-1,-1)}},
  vertexShader:`
   attribute vec2 echo;
   ${meta.rgb_max?'attribute vec3 measured;':''}
   uniform vec3 low,span;
   uniform float px,size;
   uniform vec4 cutout;
   uniform bool classified;
   varying vec3 pigment;
   void main(){
    if(cutout.z>0.&&all(greaterThanEqual(position.xy,cutout.xy))&&all(lessThanEqual(position.xy,cutout.zw))){
     gl_Position=vec4(2.,2.,2.,1.);
     gl_PointSize=1.;
     pigment=vec3(0.);
     return;
    }
    float kind=mod(echo.x,256.);
    float strength=floor(echo.x/256.)/255.;
    float above=(echo.y-32768.)*.01;
    vec3 p=low+position*span;
    vec4 view=modelViewMatrix*vec4(p,1.);
    gl_Position=projectionMatrix*view;
    gl_PointSize=clamp(px*size*(classified?.55:.94)/max(.01,-view.z),1.2,classified?5.:7.);
    bool plant=kind==3.||kind==4.||kind==5.;
    if(classified){
     pigment=plant?vec3(.085,.57,.34):kind==2.?vec3(.66,.40,.18):kind==6.?vec3(.92,.19,.12):kind==17.?vec3(.16,.51,.94):vec3(.49,.61,.68);
     pigment*=.56+strength*.6;
    }else{
     vec3 rgb=plant?vec3(.061,.144,.051):vec3(.42,.39,.32);
     float light=(.51+.57*smoothstep(.1,21.,above))*(.54+.84*strength);
     pigment=rgb*light;
     ${meta.rgb_max?'pigment=pow(measured/'+Number(meta.rgb_max).toFixed(1)+',vec3(2.2));':''}
    }
   }`,
  fragmentShader:`
   varying vec3 pigment;
   void main(){
    vec2 q=gl_PointCoord*2.-1.;
    float r=dot(q,q);
    if(r>1.)discard;
    gl_FragColor=vec4(pigment*(1.-r*.06-q.y*.06),1.);
    #include <colorspace_fragment>
   }`
 })
 const obj=new T.Points(geometry,material)
 obj.frustumCulled=false
 return obj
}

// The server packs every 3×3 crop in the full survey's coordinate frame.
// Keep the overview until a valid replacement has arrived for the focus.
export function cloudFocus(site,overview,container,report,draw){
 const meta=site.manifest
 if(site.readBlock||!meta.local_cloud||meta.geometry!=='classified'||!/^asset_[a-f0-9]{12}$/.test(site.id))return
 const [w,s,,e,n]=meta.point_bounds, stride=meta.rgb_max?16:10
 const cut=overview.material.uniforms.cutout.value
 let cell=null,layer=null,timer,request
 function clear(){
  clearTimeout(timer)
  cell=null
  request?.abort()
  request=null
  dropLayer()
 }
 function dropLayer(){
  cut.set(0,0,-1,-1)
  if(layer){
   layer.removeFromParent()
   layer.geometry.dispose()
   layer.material.dispose()
   layer=null
  }
 }
 async function read(target){
  const {col,row}=target,controller=new AbortController()
  request=controller
  const timeout=setTimeout(()=>controller.abort(),12000)
  try{
   const response=await fetch('/api/cloud-window/'+site.id+'/'+col+'/'+row,{signal:controller.signal})
   if(!response.ok||Number(response.headers.get('Content-Length'))>2200000*stride)throw Error()
   const bytes=await response.arrayBuffer(),count=bytes.byteLength/stride
   if(cell!==target)return
   if(!Number.isInteger(count)||count<1||count>2200000)throw Error()
   const spacing=Math.sqrt((e-w)*(n-s)/(16*count))
   layer=cloudObject({...meta,point_count:count,spacing_m:Math.min(meta.spacing_m,spacing)},bytes)
   container.add(layer)
   // Leave a one-code border for rounding at the 16-bit crop edges.
   const margin=1/65535
   cut.set(col/12+margin,row/12+margin,(col+3)/12-margin,(row+3)/12-margin)
   report('ready','局部 '+count.toLocaleString('zh-CN')+' 点')
   draw()
  }catch{
   if(cell===target){
    dropLayer()
    report('fallback','局部回波暂不可用，保留概览')
   }
  }finally{
   clearTimeout(timeout)
   if(request===controller)request=null
  }
 }
 function update(cam,aim,zoom){
  const u=aim&&(aim.x-w)*12/(e-w),v=aim&&(aim.y-s)*12/(n-s)
  const visible=aim&&2*(cam.isOrthographicCamera?1:cam.position.distanceTo(aim))/cam.projectionMatrix.elements[5]
  if(!aim||!(zoom>=2.5&&visible<=Math.min(180,.32*(e-w),.32*(n-s))&&u>=0&&u<=12&&v>=0&&v<=12)){
   if(cell){clear();report('overview')}
   return
  }
  if(layer)layer.material.uniforms.px.value=overview.material.uniforms.px.value
  // Hysteresis avoids reloading alternate windows when hovering at a seam.
  const axis=(pos,old)=>old!=null&&Math.abs(pos-old-1.5)<.78?old:Math.min(9,Math.max(0,Math.round(pos-1.5)))
  const col=axis(u,cell?.col),row=axis(v,cell?.row)
  if(cell?.col===col&&cell?.row===row)return
  clear()
  const target=cell={col,row}
  report('loading','正在载入局部回波…')
  timer=setTimeout(()=>read(target),350)
 }
 return {update,clear}
}

export async function sourceObject(meta,bytes){
 let object
 if(meta.visual_type==='glb'){
  const manager=new T.LoadingManager()
  manager.setURLModifier(url=>{
   if(!url.startsWith('blob:')&&!url.startsWith('data:'))throw Error('仅支持自包含模型')
   return url
  })
  object=(await new GLTFLoader(manager).parseAsync(bytes,'')).scene
 }else{
  const values=[]
  await triangles(new File([bytes],'scene.obj'),(...face)=>{for(const p of face)values.push(...p)})
  const geo=new T.BufferGeometry()
  geo.setAttribute('position',new T.Float32BufferAttribute(values,3));geo.computeVertexNormals()
  object=new T.Mesh(geo,new T.MeshStandardMaterial({color:0x98b8a7,side:T.DoubleSide,roughness:.9}))
 }
 const frame=new T.Group()
 frame.add(object)
 frame.scale.setScalar(meta.scale)
 if(meta.axis==='y')frame.rotation.x=Math.PI/2
 frame.position.fromArray(meta.visual_center).multiplyScalar(-1)
 return frame
}

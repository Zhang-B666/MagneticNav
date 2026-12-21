import * as T from 'three'
import {file,texture,products,imagery,visibleBuildings} from './sceneryInputs.js'
import {populate} from './foliage.js'
import {realBuildings} from './realBuildings.js'
import {groundDetails} from './groundDetails.js'
import {transport} from './worldObjects.js'

function processCloud(input,signal){
 return new Promise((resolve,reject)=>{
  signal.throwIfAborted()
  const worker=new Worker(new URL('./canopyWorker.js',import.meta.url),{type:'module'})
  const stop=()=>{worker.terminate();signal.removeEventListener('abort',cancel)}
  const cancel=()=>{stop();reject(signal.reason)}
  signal.addEventListener('abort',cancel,{once:true})
  worker.onerror=e=>{stop();reject(Error(e.message))}
  worker.onmessage=({data})=>{stop();data.error?reject(Error(data.error)):resolve(data)}
  worker.postMessage(input,[input.raw,input.cloud].filter(Boolean))
 })
}
async function foliageData(g,crowns,pack,read,signal){
 const m=g.site.manifest||{}
 const input={width:g.dx,height:g.dy,left:g.x[0],south:g.y[0],crowns,round:g.site.scene.canopy!=='分类回波'}
 if(pack.canopy){
  const {url,columns,rows}=pack.canopy
  try{
   const raw=await file(url,signal)
   if(raw.byteLength!==columns*rows*8)throw Error('植被尺寸无效')
   Object.assign(input,{raw,columns,rows})
  }catch{signal.throwIfAborted();pack.warning='冠层文件不可读，保留基础地物'}
 }
 if(!input.raw&&m.cloud_key&&m.point_count&&m.point_bounds){
  try{
   input.meta={rgb_max:m.rgb_max,point_count:m.point_count,point_bounds:m.point_bounds}
   input.cloud=await read(m.cloud_key,signal)
  }catch{signal.throwIfAborted();pack.warning='分类点云暂不可用'}
 }
 const heights=input.raw?pack.canopy.source:input.cloud?'classified':'model'
 const buildings=visibleBuildings(g.site.scene.buildings,g,input,heights)
 const result=await processCloud(input,signal)
 return {...result,heights,buildings}
}

// Prefer a patch with both canopy and clear ground when the centre is a
// featureless meadow. The aircraft, ray picking, model and user pan are independent.
function detailPoint(g,result){
 const {shade,shadeWidth:w,shadeHeight:h}=result
 if(!shade||!result.batches.length||result.buildings.length>5)return
 const span=Math.min(g.dx,g.dy)
 const d=Math.min(27,span*.12),rx=Math.max(1,Math.round(w*d/g.dx)),ry=Math.max(1,Math.round(h*d/g.dy))
 const stride=w+1,area=new Uint32Array(stride*(h+1))
 for(let y=0;y<h;y++){
  let row=0
  for(let x=0;x<w;x++){
   row+=shade[y*w+x]>26?1:0
   area[(y+1)*stride+x+1]=area[y*stride+x+1]+row
  }
 }
 const density=(x,y)=>{
  const a=(y-ry)*stride,b=(y+ry)*stride
  return (area[b+x+rx]+area[a+x-rx]-area[a+x+rx]-area[b+x-rx])/(4*rx*ry)
 }
 if(density(w>>1,h>>1)>.12)return
 let best=.12,point
 for(let i=0;i<=28;i++)for(let j=0;j<=28;j++){
  const u=.17+.66*i/28,v=.17+.66*j/28
  const ratio=density(Math.floor(u*w),Math.floor(v*h))
  const score=Math.min(.52,ratio)-Math.hypot(u-.5,v-.5)*.5
  if(score>best){best=score;point=[g.x[0]+g.dx*u,g.y[0]+g.dy*v]}
 }
 return point
}

function ground(g,scene,cover,contour,buildingShade){
 // World coordinates are shared with the survey grid and scientific overlays.
 // Never drape collision maxima over the image. Occluded ground uses muted
 // broad-scale colour under crowns instead of duplicating a treetop underneath.
 const top={value:1},material=new T.ShaderMaterial({
  side:T.DoubleSide,uniforms:{top,iso:contour,buildingShade:{value:buildingShade||null},map:{value:scene.map},shade:{value:cover},box:{value:new T.Vector4(g.x[0],g.y[0],g.dx,g.dy)}},
  vertexShader:`varying vec3 local;
   void main(){
    local=(modelMatrix*vec4(position,1.)).xyz;
    gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
   }`,
  fragmentShader:`uniform sampler2D map,shade,buildingShade;
   uniform vec4 box;
   uniform float top,iso;
   varying vec3 local;
   float hash2(vec2 p){
    vec3 p3=fract(vec3(p.xyx)*.1031);
    p3+=dot(p3,p3.yzx+33.33);
    return fract((p3.x+p3.y)*p3.z);
   }
   float grain(vec2 p){
    vec2 a=floor(p),f=fract(p);f=f*f*(3.-2.*f);
    return mix(mix(hash2(a),hash2(a+vec2(1.,0.)),f.x),
               mix(hash2(a+vec2(0.,1.)),hash2(a+1.),f.x),f.y)-.5;
   }
   void main(){
    vec2 p=(local.xy-box.xy)/box.zw;
    vec3 col=texture2D(map,p).rgb;
    vec3 avg=texture2D(map,p,1.3).rgb;
    col=max(vec3(.0005),col+(col-avg)*.24);
    vec2 texel=1./vec2(textureSize(map,0));
    float zoom=1.-smoothstep(.15,.85,length(fwidth(p)/texel));
    float grit=hash2(floor(local.xy*17.));
    col*=1.+zoom*.12*(grit-.5);
    if(top<.5){
     vec3 n=normalize(cross(dFdx(local),dFdy(local)));
     float slope=clamp(dot(n,normalize(vec3(-.46,-.56,1.))),.0,1.);
     col*=.85+.27*slope;
     // Retain broad photographic lighting and add only sub-metre contrast.
     float footprint=length(fwidth(local));
     float fine=(1.-smoothstep(.06,.4,footprint))*smoothstep(.016,.13,col.g);
     vec2 uv=mat2(.831,.556,-.556,.831)*local.xy+vec2(.31,.47)*local.z;
     float meadow=smoothstep(.012,.08,col.g-col.b);
     float moss=grain(uv*3.4)+.48*grain(uv*8.8);
     float shale=abs(grain(uv*vec2(4.,1.8)+moss*.5))-.18;
     float veins=grain(uv*vec2(14.,7.)+moss);
     float variation=mix(.58*shale+.16*moss,.39*moss,meadow)+.32*veins;
     vec3 wide=texture2D(map,p,3.3).rgb;
     col=max(col*.62,col+clamp(col-wide,-.105,.105)*(.29*fine));
     col*=1.+variation*fine;
     float q=textureLod(shade,p,1.7).r;
     vec3 floorColor=texture2D(map,p,3.5).rgb*vec3(.48,.44,.38);
     col=mix(col,floorColor,smoothstep(.06,.80,q)*.78);
     col*=1.-texture2D(buildingShade,p).r*smoothstep(.012,.18,dot(col,vec3(.2126,.7152,.0722)));
     float chips=hash2(floor((local.xy+local.z*.69)*9.))-.5;
     float chips2=hash2(floor(local.xy*3.5))-.5;
     col*=1.+zoom*(.17*chips+.12*chips2+.08*(grit-.5));
    }
    float t=abs(fract(local.z/10.+.5)-.5);
    col=mix(col,vec3(.08,.9,.64),iso*(1.-smoothstep(.0,max(.001,fwidth(local.z)*.12),t))*.83);
    gl_FragColor=vec4(col,1.);
    #include <colorspace_fragment>
   }`})
 material.name='survey-photo'
 return material
}

async function context(spec,g,signal){
 const {terrain,photo,size,side}=spec
 const dem=new Int16Array(await file(terrain,signal))
 if(dem.length!==side*side)throw Error('周边地形尺寸不符')
 const map=await texture(photo,signal)
 const geo=new T.PlaneGeometry(size,size,side-1,side-1)
 for(let k=0;k<dem.length;k++)geo.attributes.position.setZ(k,dem[k]*.1)
 const mat=new T.MeshBasicMaterial({map,side:T.FrontSide,color:0xe8f1f7})
 const obj=new T.Mesh(geo,mat)
 obj.position.set(g.mid[0],g.mid[1],0)
 obj.name='regional-imagery'
 obj.renderOrder=-6
 obj.onAfterRender=renderer=>renderer.clearDepth()
 return obj
}
function border(g,bed,shape){
 const [h,w]=shape,points=[]
 const add=(i,j)=>points.push(new T.Vector3(g.x[0]+i*g.dx/(w-1),g.y[0]+j*g.dy/(h-1),bed[j*w+i]+.28))
 for(let i=0;i<w;i++)add(i,0)
 for(let j=1;j<h;j++)add(w-1,j)
 for(let i=w-2;i>=0;i--)add(i,h-1)
 for(let j=h-2;j>=0;j--)add(0,j)
 const edge=new T.Line(new T.BufferGeometry().setFromPoints(points),new T.LineDashedMaterial({
   color:0x96fce8,dashSize:5,gapSize:3,transparent:true,opacity:.70,depthWrite:false,depthTest:false}))
 edge.computeLineDistances();edge.renderOrder=3
 return edge
}

// A view-local layer. Editing a texture never re-enters the solver or changes
// the terrain resource, its revision, archived frames or its flight envelope.
export function scenery({canvas,group,land,legacy,buildLegacy,heights,classes,g,world,crowns,read,release,draw,sync}){
 const host=canvas.parentElement,site=g.site,d=site.scene
 const control=host.querySelector('[data-photo-switch]'),status=host.querySelector('[data-real-status]')
 const surfaces=[]
 land.traverse(o=>{if(o.isMesh)surfaces.push([o,o.material])})
 const original=land.material,credit=host.querySelector('[data-map-credit]')
 const notice=document.createElement('span')
 const progress=document.createElement('div')
 progress.className='sceneryProgress';progress.setAttribute('role','status')
 let initial
 const ready=new Promise(resolve=>{initial=resolve})
 let wanted=true,active,controller,disposed=false,enabled=false,view='scene'
 function inform(text){
  canvas.dataset.sceneryInfo=text
  if(status)status.textContent=text
  notice.title=text
  const note=host.closest('.assetBody')?.querySelector('[data-live-imagery]')
  if(note)note.textContent=text
  const record=host.closest('.assetBody')?.querySelector('[data-scenery-record]')
  if(record)record.textContent=text
  if(control)control.title=text
 }
 function show(){
  enabled=!!active&&wanted
  for(const [obj,material] of surfaces)obj.material=enabled?active.material:material
  if(active)active.group.visible=enabled
  if(!enabled)buildLegacy()
  legacy.visible=!enabled
  if(control){
   const input=control.tagName==='INPUT'
   const toggle=input?control.closest('label'):control
   toggle.hidden=!active
   if(input)control.checked=enabled
   else{
    control.setAttribute('aria-pressed',String(enabled))
    control.textContent=(active?.estimated?'材质':'实景')+(enabled?' · 开':' · 关')
    control.classList.toggle('lit',enabled)
   }
  }
  if(credit&&enabled){
   notice.textContent=credit.querySelector('a[href*=swisstopo]')?active.credit?.replace(/ ©\s*swisstopo/,''):active.credit
   if(!notice.isConnected)credit.append(notice)
  }else notice.remove()
  canvas.dataset.scenery=enabled?'active':active?'disabled':site.scene.meshURL?'mesh':'geometry'
  sync()
 }
 function remove(){
  if(!active)return
  group.remove(active.group)
  for(const [obj,material] of surfaces)obj.material=material
  active.details?.dispose();active.foliage.dispose()
  active.material.dispose();active.map.dispose()
  active.group.traverse(obj=>{if(obj.isInstancedMesh)obj.dispose()})
  release(active.group)
  active=null
 }
 async function install(){
  controller?.abort()
  const signal=(controller=new AbortController()).signal
  canvas.dataset.scenery='loading'
  let photo,overlay,foliage,details
  try{
   let pack
   const pending=()=>{
    if(signal.aborted)return
    if(!active)buildLegacy()
    progress.textContent='正在配准航片和地物 · 可先查看地形'
    host.append(progress)
    inform(progress.textContent)
    initial()
    draw()
   }
   try{pack=await products(site,signal,pending)}
   catch(e){signal.throwIfAborted();pack={warning:e.message}}
   signal.throwIfAborted()
   photo=await imagery(g,pack,heights,classes,signal)
   signal.throwIfAborted()
   if(!photo){
    remove()
    inform(d.meshURL?'实测彩色三角网':site.manifest?.visual_key?'原始三维几何与自带材质':'没有配套影像 · 可在地形磁体导入里配准航片')
    show();return
   }
   const result=await foliageData(g,crowns,pack,read,signal)
   signal.throwIfAborted()
   overlay=new T.Group();overlay.name='scenic-layer'
   const buildings=result.buildings
   const omitted=(d.buildings?.length||0)-buildings.length
   foliage=populate(overlay,g,photo.map,result,crowns,result.heights==='model')
   const shadow=buildings.length?realBuildings(overlay,{...d,buildings},g,photo.map):null
   if(heights&&!photo.estimated)details=groundDetails(overlay,g,heights,photo.map,foliage.cover,buildings)
   if(d.bridgeDecks?.length)transport(overlay,{...d,roadPaths:[],waterPolygons:[]},g,heights)
   const material=ground(g,photo,foliage.cover,world.userData.contour,shadow)
   if(original?.stencilWrite){
    material.stencilWrite=true;material.stencilRef=1;material.stencilZPass=T.ReplaceStencilOp
   }
   let boundary,surroundings
   if(pack.context&&heights){
    boundary=border(g,heights,d.shape)
    overlay.add(boundary)
   }
   remove()
   group.add(overlay)
   active={...photo,material,group:overlay,foliage,boundary,surroundings,details,focus:detailPoint(g,result)}
   const year=pack.canopy?.year
   const vegetation=result.heights==='classified'?(year?year+' 年':'')+'激光植被回波，枝叶拟合':
       result.heights==='height'?'植被按地表与裸地高差估算':'树冠按地物模型推演'
   const info=[photo.credit,photo.estimated?'':photo.map.image.width+' × '+photo.map.image.height+' 像素',
     result.batches.length?vegetation:'',site.ready?.ground==='surface_proxy'||d.quality?.ground==='surface_proxy'?'粗地表，微地形未实测':'',buildings.length?'屋形与立面为推演':'',
     omitted?omitted+' 处疑似楼体仅保留在原模型':'',pack.warning,'只影响显示'].filter(Boolean).join(' · ')
   Object.assign(canvas.dataset,{coverSource:result.heights,visibleBuildings:buildings.length,
     omittedBuildings:omitted,canopyTiles:result.batches.length,region:boundary?'loading':'none',
     surfaceDetails:overlay.getObjectByName('ground-details')?'active':'none',imageSource:photo.estimated?'illustration':photo.user?'user':pack.cache||'paired'})
   inform(info)
   host.closest('.assetBody')?.querySelector('.siteEvidence')?.dispatchEvent(new CustomEvent('sceneryready',{detail:{image:pack.image||(!photo.user&&photo.url?{url:photo.url,credit:photo.credit}:null),info}}))
   show()
   if(boundary){
    context(pack.context,g,signal).then(obj=>{
     if(signal.aborted){obj.geometry.dispose();obj.material.map.dispose();obj.material.dispose();return}
     canvas.dataset.region='active'
     active.surroundings=obj
     overlay.add(obj)
     draw()
    }).catch(()=>{if(!signal.aborted){canvas.dataset.region='missing';inform(info+' · 外围暂缺')}})
   }
  }catch(e){
   if(photo&&active?.map!==photo.map)photo.map.dispose()
   if(overlay&&active?.group!==overlay){details?.dispose();foliage?.dispose();release(overlay)}
   if(signal.aborted)return
   remove()
   inform('实景未载入，已保留原三维模型 · '+e.message)
   show()
  }finally{
   if(!signal.aborted){
    progress.remove()
    initial()
    if(!disposed)draw()
   }
  }
 }
 const refresh=e=>{
  if(e.detail?.id!==site.id||disposed)return
  wanted=true;install()
 }
 if(control)control.onclick=()=>{if(active){wanted=!enabled;show();draw()}}
 window.addEventListener('scenerychange',refresh)
 install()
 return {
  ready,
  get active(){return enabled},
  get surrounding(){return enabled&&view==='scene'?active?.surroundings:null},
  get focus(){return enabled?active.focus:null},
  setView(v){view=v;notice.hidden=v!=='scene';progress.hidden=v!=='scene';canvas.dataset.worldMode=v},
  draw(cam,pixels,zoom){
   if(!active||!enabled)return
   const top=Math.abs(cam.matrixWorld.elements[10])>.9998
   active.material.uniforms.top.value=top?1:0
   active.foliage.draw(cam,pixels)
   active.details?.draw(cam,pixels)
   if(active.boundary)active.boundary.visible=!!active.surroundings&&zoom<3.2
   if(active.surroundings)active.surroundings.visible=view==='scene'
  },
  dispose(){
   disposed=true;controller?.abort();remove()
   window.removeEventListener('scenerychange',refresh)
   if(control){control.onclick=null;(control.closest('label')||control).hidden=true}
   notice.remove();progress.remove();initial()
   for(const k of ['scenery','sceneryInfo','worldMode','coverSource','canopyTiles','omittedBuildings','visibleBuildings','region','surfaceDetails','imageSource'])delete canvas.dataset[k]
  }
 }
}

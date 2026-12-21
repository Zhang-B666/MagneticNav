import {scenery} from './scenery.js'
import * as T from 'three'
import {forest,visibleCrowns,buildings,groundMaterial,transport} from './worldObjects.js'
import {cloudObject,cloudFocus,sourceObject} from './cloudView.js'
import {rockDetail} from './rockDetail.js'

async function block(key,signal){
 const r=await fetch('/api/relief/'+key,{signal})
 if(!r.ok)throw Error('三维数据缺失，请重新导入测区')
 return r.arrayBuffer()
}
function terrain(shape,g,bed,material){
 const [h,w]=shape
 if(bed.length!==w*h)throw Error('高程行列不一致')
 const geo=new T.PlaneGeometry(g.dx,g.dy,w-1,h-1)
 geo.translate(g.mid[0],g.mid[1],0)
 const pos=geo.attributes.position
 for(let i=0;i<h;i++)for(let j=0;j<w;j++)pos.setZ(i*w+j,bed[(h-1-i)*w+j])
 geo.computeVertexNormals()
 return new T.Mesh(geo,material)
}

async function measuredRock(url,g,contour){
 const r=await fetch(url)
 if(!r.ok)throw Error('缺少摄影测量三角网')
 const buffer=await r.arrayBuffer()
 const [count,indices]=new Uint32Array(buffer,0,2)
 if(buffer.byteLength!==8+15*count+4*indices)throw Error('三角网文件长度不符')
 const geo=new T.BufferGeometry()
 geo.setAttribute('position',new T.BufferAttribute(new Float32Array(buffer,8,count*3),3))
 geo.setIndex(new T.BufferAttribute(new Uint32Array(buffer,8+count*12,indices),1))
 const color=new T.BufferAttribute(new Uint8Array(buffer,8+count*12+indices*4),3,true)
 geo.setAttribute('color',color)
 // The unlit survey already contains sunlight and shadow. Convert its sRGB
 // colours to scene linear space once, without lighting the cliff twice.
 const mat=new T.MeshBasicMaterial({side:T.DoubleSide,vertexColors:true,toneMapped:false})
 mat.onBeforeCompile=s=>{
  s.uniforms.iso=contour
  s.vertexShader='varying vec3 p;\n'+s.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\np=position;')
  s.fragmentShader='uniform float iso;varying vec3 p;\n'+s.fragmentShader.replace('#include <color_fragment>',`#include <color_fragment>
   if(abs(p.x)>${(g.dx/2).toFixed(3)}||abs(p.y)>${(g.dy/2).toFixed(3)})discard;
   diffuseColor.rgb=mix(pow((diffuseColor.rgb+.055)/1.055,vec3(2.4)),diffuseColor.rgb/12.92,
                        lessThanEqual(diffuseColor.rgb,vec3(.04045)));
   float t=abs(fract(p.z/10.+.5)-.5);
   diffuseColor.rgb=mix(diffuseColor.rgb,vec3(.1,.86,.69),iso*(1.-smoothstep(.0,max(.001,fwidth(p.z)*.1),t)));`)
 }
 return new T.Mesh(geo,mat)
}

// The only map scene controller. Diagnostics never replace the underlying asset.
export function worldView({canvas,root,g,world,near,draw,release,onSurface,onWorldMode}){
 const host=canvas.parentElement,d=g.site.scene,m=g.site.manifest||{}
 if(!d)throw Error('测区尚未完成三维准备')
 const read=g.site.readBlock||block
 // Only the terrain editor has diagnostic tools. Keep the flight canvas
 // independent of them, including the potentially large collision preview.
 const audit=host.closest('.assetBody')?.querySelector('[data-terrain-audit]')
 const bar=audit?.querySelector('[data-terrain-views]')
 const credit=host.querySelector('[data-map-credit]')
 if(credit){
  credit.replaceChildren()
  for(const [enabled,text,url] of [
   [d.osm,'© OpenStreetMap','https://www.openstreetmap.org/copyright'],
   [d.worldcover,'ESA 2021','https://esa-worldcover.org/en/data-access'],
   [m.sources_las||m.geometry==='lidar'||d.meshURL,'© swisstopo','https://www.swisstopo.admin.ch/'],
   [d.meshURL,'FATDOM-DB','https://doi.org/10.5281/zenodo.18313886']
  ]){
   if(!enabled)continue
   const a=document.createElement('a')
   a.textContent=text;a.href=url;a.target='_blank';a.rel='noopener'
   credit.append(a)
  }
  credit.title=m.credit||''
 }
 if(bar){
  const options=[['scene','三维场景'],['roof','碰撞上界'],['bed','地质面']]
  if(m.cloud_key)options.push(['cloud','回波'])
  bar.innerHTML='<div>'+options.map(([key,label])=>'<button data-world="'+key+'">'+label+'</button>').join('')+'<button data-closeup>低空近看</button></div><small role="status">正在载入三维几何…</small>'
 }
 const label=bar?.querySelector('small')
 const group=new T.Group(),container=new T.Group()
 root.add(container);container.add(group)
 let current='scene',hidden=false,closed=false,land,roof,cloud,loading=false,trees=()=>{}
 let focus,cloudRequest,rock,detailNote='',real
 const nearby=host.querySelector('[data-nearby]')
 if(nearby)nearby.onclick=()=>{
  if(canvas.id==='benchCanvas'){
   host.querySelector('[data-eye="scene"]')?.click()
   if(!host.querySelector('#options')?.hidden)host.querySelector('#layers')?.click()
  }
  else{current='scene';hidden=false;sync()}
  near(real?.focus)
 }
 const rockNote=document.createElement('span')
 function rockStatus(state){
  if(!bar)return
  bar.dataset.rock=state
  rockNote.textContent={overview:'',loading:' · 正在细化采色',ready:' · 近景加密采色',fallback:' · 保留概览采色'}[state]
 }
 function echoLabel(stage='overview',note=''){
  if(closed||hidden||current!=='cloud')return
  bar.dataset.detail=stage
  detailNote=note
  if(!note)note=focus?'拉近查看局部回波':''
  label.textContent=(m.rgb_max?'实测回波 · 逐点原色':'实测回波 · 分类着色')+(note?'　'+note:'')
  label.title='概览 '+m.point_count.toLocaleString('zh-CN')+' 点。'+(focus?'拉近后从本地载入视野中心附近的测点。':'')+(m.credit||'')
  if(m.rgb_max)return
  const keys=Object.keys(m.class_counts||{}).filter(k=>m.class_counts[k]>0).map(Number)
  const legend=document.createElement('span')
  legend.style.display='block'
  for(const [name,classes,color] of [
    ['地面',[2],[.66,.40,.18]],['植被',[3,4,5],[.085,.57,.34]],['建筑',[6],[.92,.19,.12]],
    ['桥面',[17],[.16,.51,.94]],['其他',[],[.49,.61,.68]]]){
   if(keys.length&&!keys.some(k=>classes.length?classes.includes(k):![2,3,4,5,6,17].includes(k)))continue
   const entry=document.createElement('span'),dot=document.createElement('span')
   entry.style.cssText='white-space:nowrap;margin-right:10px'
   dot.style.color=new T.Color(...color).getStyle()
   dot.textContent='● '
   entry.append(dot,name)
   legend.append(entry)
  }
  label.append(legend)
 }
 const counts=[d.trees.length+' 个树冠',d.buildings.length+' 个楼体模型',(d.bridgeDecks||[]).length+' 段桥面']
 const proxy=d.quality?.ground==='surface_proxy'
 function sync(){
  if(closed)return
  if(bar)bar.hidden=hidden
  const mode=hidden?'bed':current
  group.visible=mode==='scene'
  if(!group.visible)rock?.clear()
  world.visible=mode==='bed'||mode==='cloud'
  real?.setView(mode)
  onWorldMode?.(mode,!!real?.active)
  const grid=root.getObjectByName('floorGrid')
  if(grid&&!hidden)grid.visible=mode==='bed'
  if(!bar)return
  if(mode==='roof'&&!roof){
   roof=terrain([g.y.length,g.x.length],g,Float32Array.from(g.z.flat()),new T.MeshStandardMaterial({color:0x538e92,roughness:1,side:T.DoubleSide}))
   container.add(roof)
  }
  if(roof)roof.visible=mode==='roof'
  if(cloud)cloud.visible=mode==='cloud'
  if(mode!=='cloud'){focus?.clear();delete bar.dataset.detail;detailNote=''}
  label.title=''
  for(const b of bar.querySelectorAll('[data-world]'))b.setAttribute('aria-pressed',String(b.dataset.world===current))
  if(mode==='scene'){
   const parts=[d.meshURL?'实测三角网':m.visual_key?'导入模型':(proxy?'粗地表 · ':'地形 · ')+d.spacing+' 米']
   if(d.trees.length||d.buildings.length||d.bridgeDecks?.length)parts.push('避障模型 · '+counts.filter((v,i)=>[d.trees.length,d.buildings.length,d.bridgeDecks?.length][i]).join(' / '))
   if(!d.meshURL&&!m.visual_key&&!d.trees.length&&!d.buildings.length&&!d.bridgeDecks?.length)parts.push('未检出独立障碍 · 可能缺测')
   if(d.warning)parts.push(d.warning)
   label.textContent=parts.join(' · ')
   if(d.meshURL)label.append(rockNote)
   label.title=[m.credit,...(d.quality?.warnings||[]),'版本 '+d.guard.revision].filter(Boolean).join(' · ')
  }else if(mode==='cloud'&&cloud)echoLabel(bar.dataset.detail,detailNote)
  else label.textContent=mode==='roof'?'含地物的保守净空网格 · 航线约束':mode==='cloud'?'读取实测回波…':(proxy?'地表代理 · 无裸地实测':'地质网格 · 正演与埋深基准')
 }
 for(const button of bar?.querySelectorAll('[data-world]')||[])button.onclick=async()=>{
  if(button.dataset.world==='cloud'&&bar.dataset.detail==='fallback'){
   focus?.clear();delete bar.dataset.detail;detailNote=''
  }
  current=button.dataset.world
  sync();draw()
  if(current==='cloud'&&!cloud&&!loading){
   loading=true
   try{
    cloudRequest=new AbortController()
    const buf=await read(m.cloud_key,cloudRequest.signal)
    if(closed)return
    cloud=cloudObject(m,buf)
    focus=cloudFocus(g.site,cloud,container,echoLabel,draw)
    container.add(cloud);sync();draw()
   }catch(e){if(!closed&&current==='cloud')label.textContent=e.message}
   finally{loading=false;cloudRequest=null}
  }
 }
 if(bar){
  bar.querySelector('[data-closeup]').onclick=()=>near(current==='scene'?real?.focus:null)
  audit.ontoggle=()=>{
   if(!audit.open&&current!=='scene'){current='scene';sync();draw()}
  }
 }
 async function load(){
  let material,shape,heights,classes
  const crowns=visibleCrowns(d)
  if(m.visual_key)shape=await sourceObject(m,await read(m.visual_key))
  else if(d.meshURL)shape=await measuredRock(d.meshURL,g,world.userData.contour)
  else{
   const [bed,mask]=await Promise.all([read(d.terrain),read(d.mask)])
   if(closed)return
   if(mask.byteLength!==d.maskShape[0]*d.maskShape[1])throw Error('地物分区数据缺失')
   classes=new Uint8Array(mask)
   material=groundMaterial({...d,trees:crowns},g,classes,world.userData.contour)
   heights=new Float32Array(bed)
   shape=terrain(d.shape,g,heights,material)
  }
  if(closed){const tmp=new T.Group();tmp.add(shape);release(tmp);return}
  land=shape;group.add(land)
  onSurface?.(heights,d.shape,land)
  if(!m.visual_key&&d.meshURL?.endsWith('.bin')&&!g.site.readBlock){
   rock=rockDetail(land,d.meshURL,rockStatus,draw)
   rockStatus('overview')
  }
  const legacy=new T.Group()
  group.add(legacy)
  let built=false
  const buildLegacy=()=>{
   if(built)return
   built=true
   buildings(legacy,d.buildings)
   transport(legacy,d,g,heights)
   trees=forest(legacy,crowns,d.canopy!=='分类回波')
  }
  if(g.site.readBlock){
   buildLegacy()
   canvas.dataset.scenery='model'
   const switcher=host.querySelector('[data-photo-switch]')
   if(switcher)(switcher.closest('label')||switcher).hidden=true
  }else{
   real=scenery({canvas,group,land,legacy,buildLegacy,heights,classes,g,world,crowns,read,release,draw,sync})
   await real.ready
  }
  if(closed)return
  canvas.dataset.sceneReady='true'
  sync()
 }
 canvas.dataset.sceneReady='loading'
 const ready=load().catch(e=>{if(!closed){canvas.dataset.sceneReady='error';if(label)label.textContent=e.message;throw e}})
 return {ready,
  get photo(){return !!real?.active},
  get surrounding(){return real?.surrounding},
  mode(hide){hidden=hide;current='scene';sync()},
  draw(cam,aim,zoom){
   if(group.visible&&real?.active){
    rock?.clear()
    real.draw(cam,canvas.height,zoom)
   }else if(group.visible){
    trees(cam,canvas.height)
    rock?.update(cam,aim,zoom,Math.min(g.dx,g.dy))
   }
   if(cloud?.visible){
    cloud.material.uniforms.px.value=canvas.height*.5*cam.projectionMatrix.elements[5]
    focus?.update(cam,aim,zoom)
   }
  },
  pick:()=>group.visible&&land?land:roof?.visible?roof:world,
  dispose(){
   closed=true;real?.dispose();if(nearby)nearby.onclick=null
   cloudRequest?.abort();focus?.clear();rock?.clear();root.remove(container)
   delete canvas.dataset.sceneReady
   if(audit)audit.ontoggle=null
   credit?.replaceChildren()
   container.traverse(o=>{if(o.isInstancedMesh)o.dispose()})
   land?.material?.userData?.cover?.dispose()
   land?.material?.userData?.shade?.dispose()
   release(container)
  }
 }
}

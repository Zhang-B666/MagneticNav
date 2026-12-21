import {request} from './resources.js'
import {meshGrid} from './terrainMesh.js'

const field=(id,title,value,type='number')=>`<label>${title}<input id="${id}" type="${type}" value="${value}" step="any"></label>`
const file=(id,title,types)=>`<label>${title}<input type="file" id="${id}" accept="${types}"></label>`

// Local WGS84 radii match the east/north metre axes used by the terrain builder.
function metresAt(lat){
 const rad=Math.PI/180,e2=0.0066943799901413165
 const d=1-e2*Math.sin(lat*rad)**2,k=6378137*rad/Math.sqrt(d)
 return [k*Math.cos(lat*rad),k*(1-e2)/d]
}
function extent({lat,lon,width,height}){
 const [east,north]=metresAt(lat),dx=width/(2*east),dy=height/(2*north)
 return [[lat-dy,lon-dx],[lat+dy,lon+dx]]
}
function areaFromCorners(a,b){
 const lat=(a.lat+b.lat)/2,lon=(a.lng+b.lng)/2
 const [east,north]=metresAt(lat)
 return {lat,lon,width:Math.max(1,Math.round(Math.abs(a.lng-b.lng)*east)),height:Math.max(1,Math.round(Math.abs(a.lat-b.lat)*north))}
}
function validateArea({lat,lon,width,height,texture,spacing}){
 const limit=texture==='auto'?5000:1000
 if(Math.abs(lat)>84||Math.abs(lon)>179.99)return '中心应在南北纬 84°、东西经 179.99° 以内。'
 if(texture!=='auto'&&!(lon>=5.95&&lon<=10.5&&lat>=45.8&&lat<=47.82))return '此数据源仅覆盖瑞士，请改选「自动」或移动选区。'
 if(Math.max(width,height)>limit||Math.min(width,height)<spacing*3)return `每边限 ${spacing*3} 至 ${limit} 米，请调整选框或更换数据源。`
 if(extent({lat,lon,width,height}).some(([,x])=>Math.abs(x)>180))return '暂不支持跨日期变更线的测区，请移回同一侧。'
 return ''
}

export function mapPicker({root,add,fileData,say,active,onReturn,selected}){
 const get=id=>root.querySelector('#'+id)
 const number=id=>get(id).valueAsNumber
 root.insertAdjacentHTML('afterbegin',`<section class="geoPanel">
  <div class="assetHeading"><b>新测区来源</b><button id="leaveSource" hidden>返回预览</button></div>
  <div class="geoTabs"><button id="openMap">世界地图</button><button id="localData">测绘文件</button><button id="meshData">三维模型</button><button id="stereoData">双目重建</button></div>
  <div id="geoOnline" hidden>
   <h3>在地图上拖出测区</h3>
   <div class="libLine"><input id="placeQuery" placeholder="地点名或 OSM / Google Maps 完整链接" aria-label="地名或地图链接"><button id="findPlace">查找</button></div>
   <div id="locations"></div>
   <div class="kitPair">
    ${field('geoLat','中心纬度 °',46.605)}${field('geoLon','中心经度 °',9.625)}
    ${field('geoWidth','东西跨度 · 米',600)}${field('geoHeight','南北跨度 · 米',600)}
   </div>
   <div class="libLine"><button id="zoomArea">定位选区</button><button id="sameBounds" hidden>定位到当前测区范围</button></div>
   <p id="gridHint"></p>
   <label>高程 · Copernicus 地表模型<select id="geoStep"><option value="30">GLO-30　约 30 米</option><option value="90">GLO-90　约 90 米</option></select></label>
   <label>三维场景<select id="geoTexture"><option value="auto">自动 · 优先实测三维</option><option value="cloud">瑞士分类点云 · 下载并重建</option><option value="lidar">瑞士激光雷达 · 高度网格</option></select></label>
   <button class="primary" id="buildRegion">下载并生成测区</button>
   <button id="cancelRegion" hidden>取消生成</button>
   <small id="areaOrigin">选区会发送给地图与影像服务。载入后自动配准可用航片和地物，本地已有的激光点优先使用。主动下载分类点云可能需要数 GB。</small>
   <details><summary>范围和数据来源</summary><p>普通高程每边至多 5 千米。瑞士境内每边不超过 1 千米时，自动模式优先使用实测高程，缺测时使用普通高程。选区用于查询 OpenStreetMap 和 ESA WorldCover。推断的树冠和楼体参与碰撞计算。</p></details>
  </div>
  <div id="geoLocal" hidden>
   <h3>配准与点云</h3>
   ${file('groundData','高程或分类点云','.las,.laz,.tif,.tiff,.npz')}
   ${file('roofData','障碍表面 · 可选','.tif,.tiff')}
   ${file('orthoData','正射航片 · 可选','.tif,.tiff')}
   ${field('verticalRef','垂直基准','本地相对高程','text')}
   <p>地面与附加图层须为同一米制投影、上北的 GeoTIFF。航片用覆盖全区的 8 位 RGB 彩图，随新测区保存。点云需含类别 2 地面点。普通照片可在测区预览的「实景航片」中添加。</p>
   <button id="ingestLayers" class="primary">生成配准测区</button>
  </div>
  <div id="geoMesh" hidden>
   <h3>局部地形 · 表面采样</h3>
   ${file('meshSource','静态网格 · 连续矩形覆盖','.obj,.glb')}
   <div class="kitPair"><label>上方向<select id="meshUp"><option value="z">Z 轴向上</option><option value="y">Y 轴向上</option></select></label>
   <label>模型单位<select id="meshScale"><option value="1">米</option><option value=".01">厘米</option><option value=".001">毫米</option></select></label></div>
   <label><input type="checkbox" id="envelope"> 多层时允许使用最高表面</label>
   <p>保留原始三维几何预览，GLB 保留内嵌材质。仿真按垂直投影生成 129 × 129 网格，原点取范围中心，高度相对中位数。桥下和洞穴会封闭。不根据形状推测经纬度。</p>
   <button class="primary" id="convertMesh">转换为可仿真地形</button>
  </div>
  <div id="geoStereo" hidden>
   <h3>双目航片 · 计算三维表面</h3>
   <p>使用已去畸变并水平校正的正下视像对。两相机等高、同焦距，主点在图像中心，左图向右为东、向上为北。单幅截图无法提供双目视差。</p>
   ${file('leftEye','左相机 · JPG / PNG','.jpg,.jpeg,.png')}
   ${file('rightEye','右相机 · JPG / PNG','.jpg,.jpeg,.png')}
   <div class="kitPair">${field('stereoFocal','焦距 · 像素','')}${field('stereoBase','基线 · 米','')}</div>
   <p>输入校正后的焦距和两相机光心间距。结果为局部相对高程，未区分树冠与裸地，仅作仿真估计。照片在本机处理。</p>
   <button id="stereoBuild" class="primary">匹配像素并重建</button>
  </div>
  <p id="geoMessage" role="status"></p>
 </section>`)
 let map,rect,badge,drag,disposeMap,overlay,busy=false,job
 const tabs=['openMap','localData','meshData','stereoData']
 const fields=['geoOnline','geoLocal','geoMesh','geoStereo']
 const message=text=>{get('geoMessage').textContent=text;say(text)}
 function close(){
  const opened=!get('leaveSource').hidden
  if(job)request('terrain/progress',{job,cancel:true}).catch(()=>{})
  disposeMap?.();disposeMap=null
  map?.remove();map=null;overlay?.remove();overlay=null;rect=null;badge=null
  root.closest('.assetBody')?.classList.remove('choosingSite')
  fields.forEach(id=>get(id).hidden=true)
  get('leaveSource').hidden=true
  get('geoMessage').textContent=''
  tabs.forEach(id=>get(id).setAttribute('aria-pressed','false'))
  if(opened)onReturn?.()
 }
 get('leaveSource').onclick=()=>{if(!busy)close()}
 function select(index){
  if(busy)return
  const opened=!get(fields[index]).hidden
  close()
  if(opened)return
  root.closest('.assetBody').classList.add('choosingSite')
  get('leaveSource').hidden=false
  get(fields[index]).hidden=false
  get(tabs[index]).setAttribute('aria-pressed','true')
  if(index===0)startMap()
 }
 const dimensions=['geoLat','geoLon','geoWidth','geoHeight']
 const snapshot=()=>dimensions.map(id=>get(id).value)
 const restore=values=>dimensions.forEach((id,i)=>get(id).value=values[i])
 function params(){
  const [lat,lon,width,height]=dimensions.map(number)
  if(![lat,lon,width,height].every(Number.isFinite)||Math.abs(lat)>=90||Math.min(width,height)<=0)throw Error('请核对经纬度和边长。')
  return {lat,lon,width,height,spacing:+get('geoStep').value,texture:get('geoTexture').value,image:false}
 }
 function refresh(zoom=false){
  const hint=get('gridHint')
  let area,error
  try{area=params();error=validateArea(area)}
  catch(err){error=err.message}
  if(area){
   const {lat,lon,width,height}=area
   const size=`${width} × ${height} 米`
   hint.textContent=error||size+'　'+(width*height/1e6).toFixed(3)+' km²'
   if(map){
    const bounds=extent(area)
    if(zoom&&Math.abs(lat)<=84&&Math.abs(lon)<=180&&Math.max(width,height)<=5000){
     map.fitBounds(bounds,{paddingTopLeft:[34,76],paddingBottomRight:[34,38],maxZoom:18,animate:false})
    }
    const [sw,ne]=bounds.map(pt=>map.latLngToContainerPoint(pt))
    rect.hidden=false
    Object.assign(rect.style,{left:sw.x+'px',top:ne.y+'px',width:(ne.x-sw.x)+'px',height:(sw.y-ne.y)+'px'})
    rect.classList.toggle('tiny',sw.y-ne.y<26||ne.x-sw.x<26)
    rect.classList.toggle('invalid',!!error)
    badge.textContent=size+(error?' · 超出限制':'')
    // Keep the live dimensions legible when the pointer is near an edge.
    const w=overlay.clientWidth,h=overlay.clientHeight
    badge.hidden=ne.x<0||sw.x>w||sw.y<0||ne.y>h
    badge.style.left=Math.min(Math.max(12+badge.offsetWidth/2,(sw.x+ne.x)/2),w-12-badge.offsetWidth/2)+'px'
    badge.style.top=Math.max(54,Math.min(h-58,ne.y<92?ne.y+15:ne.y-36))+'px'
    badge.classList.toggle('invalid',!!error)
   }
  }else{
   hint.textContent=error
   if(map)rect.hidden=badge.hidden=true
  }
  hint.classList.toggle('invalid',!!error)
  get('buildRegion').disabled=!!error||!!drag||busy
  return !error
 }
 function center(lat,lon,zoom){
  get('geoLat').value=lat.toFixed(7);get('geoLon').value=lon.toFixed(7);refresh(zoom)
 }
 function bindSelection(){
  const canvas=overlay,view=map
  const controls=document.createElement('div')
  controls.className='geoTools leaflet-control'
  controls.innerHTML='<button id="boxDraw">框选</button><button id="panArea">平移</button><button id="undoArea" disabled>撤销</button><button class="geoClose">返回预览</button>'
  canvas.append(controls)
  const [draw,pan,undo,back]=controls.children
  window.L.DomEvent.disableClickPropagation(controls)
  rect=document.createElement('div');rect.className='geoBounds'
  rect.innerHTML=['nw','ne','se','sw'].map(c=>`<i data-corner="${c}" title="拖动调整范围"></i>`).join('')
  badge=document.createElement('span');badge.className='geoSize'
  canvas.append(rect,badge)
  let previous
  function mode(on){
   canvas.classList.toggle('selectArea',on)
   draw.setAttribute('aria-pressed',on)
   pan.setAttribute('aria-pressed',!on)
   if(on)view.dragging.disable();else view.dragging.enable()
   canvas.querySelector('.geoHelp').textContent=on?'拖框重选 · 拖角调整 · 单击移到此处':'拖动地图 · 滚轮缩放'
  }
  const help=document.createElement('span')
  help.className='geoHelp';canvas.append(help)
  draw.onclick=()=>mode(true);pan.onclick=()=>mode(false)
  back.onclick=()=>{if(!busy)close()}
  undo.onclick=()=>{
   if(!previous||busy||drag)return
   restore(previous);previous=null;undo.disabled=true;refresh(true)
  }
  mode(true)
  function position(event){
   const p=view.mouseEventToContainerPoint(event)
   p.x=Math.max(0,Math.min(canvas.clientWidth,p.x));p.y=Math.max(0,Math.min(canvas.clientHeight,p.y))
   return view.containerPointToLatLng(p)
  }
  function begin(event){
   if(busy||drag||event.button!==0||!event.isPrimary||event.target.closest('.leaflet-control'))return
   const corner=event.target.dataset.corner
   if(!corner&&!canvas.classList.contains('selectArea'))return
   event.preventDefault();event.stopPropagation()
   let anchor=position(event)
   if(corner){
    const [sw,ne]=extent(params())
    anchor={lat:(corner[0]==='n'?sw:ne)[0],lng:(corner[1]==='e'?sw:ne)[1]}
   }
   drag={id:event.pointerId,anchor,corner,x:event.clientX,y:event.clientY,before:snapshot()}
   canvas.setPointerCapture(drag.id)
   view.dragging.disable();view.scrollWheelZoom.disable();view.touchZoom.disable()
   get('buildRegion').disabled=true
   help.textContent='松开完成 · Esc 取消'
  }
  function move(event){
   if(!drag||drag.id!==event.pointerId)return
   if(!drag.moved&&Math.hypot(event.clientX-drag.x,event.clientY-drag.y)<4)return
   drag.moved=true
   const {lat,lon,width,height}=areaFromCorners(drag.anchor,position(event))
   get('geoWidth').value=width;get('geoHeight').value=height
   center(lat,lon,false)
  }
  function finish(event){
   if(!drag||event&&event.pointerId!==drag.id)return
   if(event){
    move(event)
    if(!drag.moved&&!drag.corner){
     const point=position(event)
     center(point.lat,point.lng,false)
    }
    if(drag.moved||!drag.corner){previous=drag.before;undo.disabled=false}
   }else restore(drag.before)
   const id=drag.id
   drag=null
   if(canvas.hasPointerCapture(id))canvas.releasePointerCapture(id)
   view.scrollWheelZoom.enable();view.touchZoom.enable()
   mode(canvas.classList.contains('selectArea'));refresh()
  }
  const events=new AbortController(),opt={capture:true,signal:events.signal}
  canvas.addEventListener('pointerdown',begin,opt)
  canvas.addEventListener('pointermove',move,opt)
  canvas.addEventListener('pointerup',finish,opt)
  canvas.addEventListener('lostpointercapture',e=>{if(drag?.id===e.pointerId)finish()},opt)
  canvas.addEventListener('pointercancel',e=>{if(drag?.id===e.pointerId)finish()},opt)
  window.addEventListener('blur',()=>finish(),{signal:events.signal})
  window.addEventListener('keydown',e=>{
   if(e.key==='Escape'&&drag){e.preventDefault();e.stopPropagation();finish()}
  },opt)
  view.on('move zoom resize',()=>refresh())
  const observer=new ResizeObserver(()=>view.invalidateSize({animate:false}))
  observer.observe(canvas)
  return ()=>{observer.disconnect();events.abort();drag=null}
 }
 function startMap(){
  const site=selected?.(),c=site?.manifest?.center
  const usable=c?.length===2&&c.every(Number.isFinite)&&site.preview?.x&&site.preview?.y
  get('sameBounds').hidden=!usable
  get('sameBounds').onclick=()=>{
   if(!usable||busy)return
   for(const [id,v] of [['geoWidth',site.preview.x],['geoHeight',site.preview.y]])get(id).value=Math.round(v.at(-1)-v[0])
   center(c[1],c[0],true)
  }
  const leaflet=window.L
  if(!leaflet){message('地图组件未加载，仍可按经纬度和边长建区。');refresh();return}
  overlay=document.createElement('div')
  overlay.className='surveyMap'
  root.closest('.assetBody').querySelector('.inspectBox').append(overlay)
  map=leaflet.map(overlay,{boxZoom:false,doubleClickZoom:false,zoomAnimation:false,zoomControl:true,minZoom:2,maxZoom:19})
  const currentMap=map
  leaflet.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
   maxZoom:19,attribution:'© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a>'
  }).addTo(map).on('tileerror',()=>{if(map===currentMap&&!busy)message('底图加载失败，仍可通过经纬度选择测区。')})
  leaflet.control.scale({imperial:false}).addTo(map)
  const lat=number('geoLat'),lon=number('geoLon')
  map.setView(Math.abs(lat)<=84&&Math.abs(lon)<=180?[lat,lon]:[46.605,9.625],15)
  disposeMap=bindSelection()
  refresh(true)
  if(window.matchMedia('(max-width:720px)').matches)overlay.closest('.assetCenter').scrollIntoView({block:'start'})
 }
 tabs.forEach((id,index)=>get(id).onclick=()=>select(index))
 get('zoomArea').onclick=()=>refresh(true)
 for(const id of [...dimensions,'geoStep','geoTexture'])get(id).oninput=()=>refresh()
 async function run(button,operation){
  if(busy)return
  busy=true;button.disabled=true;message('正在处理测区，请稍候…')
  try{
   const asset=await operation()
   if(active()&&asset){
    close();get('geoMessage').textContent='已保存到可用资源，请检查三维预览后应用。'
    add(asset)
   }
  }catch(err){if(active())message(err.message)}
  finally{busy=false;button.disabled=false;if(!get('geoOnline').hidden)refresh()}
 }
 get('findPlace').onclick=event=>run(event.currentTarget,async()=>{
  get('locations').replaceChildren()
  const points=await request('geo/resolve',{query:get('placeQuery').value})
  for(const point of points){
   const button=document.createElement('button')
   button.textContent=point.name+' · '+point.lat.toFixed(5)+', '+point.lon.toFixed(5)
   button.onclick=()=>{if(map)center(point.lat,point.lon,true)}
   get('locations').append(button)
  }
  message(points.length?'请选择候选位置，核对选区后再下载。':'未找到位置，请使用经纬度。')
 })
 get('cancelRegion').onclick=()=>{if(job)request('terrain/progress',{job,cancel:true}).catch(err=>message(err.message))}
 get('buildRegion').onclick=event=>run(event.currentTarget,async()=>{
  if(!refresh())throw Error(get('gridHint').textContent)
  const input=params()
  job=crypto.randomUUID()
  const identifier=job
  const lock=root.closest('.assetBody').querySelector('.assetRail')
  lock.inert=true
  for(const input of get('geoOnline').querySelectorAll('input,select'))input.disabled=true
  get('cancelRegion').hidden=false
  const timer=setInterval(async()=>{
   try{
    const status=await request('terrain/progress',{job:identifier})
    if(job===identifier&&active())message(status.stage)
   }catch{}
  },1200)
  message('正在按选区读取高程、构建三维地形和地物…')
  try{return await request('terrain/build',{...input,job})}
  finally{
   clearInterval(timer);job=null;lock.inert=false
   for(const input of get('geoOnline').querySelectorAll('input,select'))input.disabled=false
   get('cancelRegion').hidden=true
  }
 })
 get('stereoBuild').onclick=e=>run(e.currentTarget,async()=>{
  const files=['leftEye','rightEye'].map(id=>get(id).files[0])
  if(!files.every(Boolean)||!(number('stereoFocal')>0&&number('stereoBase')>0))throw Error('请提供左右航片、焦距和基线')
  const [left,right]=await Promise.all(files.map(f=>fileData(f,30000000)))
  return request('terrain/stereo',{left,right,focal:number('stereoFocal'),baseline:number('stereoBase')})
 })
 get('meshSource').onchange=()=>get('meshUp').value=/\.glb$/i.test(get('meshSource').value)?'y':'z'
 get('convertMesh').onclick=event=>run(event.currentTarget,async()=>{
  const source=get('meshSource').files[0]
  if(!source)throw Error('请选择三维模型')
  const grid=await meshGrid(source,get('meshUp').value,+get('meshScale').value,get('envelope').checked)
  return request('terrain/mesh',{...grid,visual:(await fileData(source)).data})
 })
 get('ingestLayers').onclick=event=>run(event.currentTarget,async()=>{
  const body={vertical:get('verticalRef').value}
  for(const [key,id] of [['ground','groundData'],['surface','roofData'],['ortho','orthoData']]){
   const source=get(id).files[0]
   if(source)body[key]=await fileData(source)
  }
  if(!body.ground)throw Error('请选择地面高程或点云文件')
  if((body.ortho||body.surface)&&!/\.tiff?$/i.test(body.ground.name))throw Error('附加图层需要 GeoTIFF 地面。请先单独导入点云或高程，再从「实景航片」添加照片。')
  return request('survey/import',body)
 })
 return {close}
}

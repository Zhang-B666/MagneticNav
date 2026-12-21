// The image is a browser-local view of one revision. Nothing is attached to
// site, the flight draft, or the server's terrain/collision cache.
const keyFor=site=>{
 const revision=site?.scene?.guard?.revision||site?.scene?.revision||site?.ready?.revision||site?.revision||site?.sha256
 return site?.id&&revision?JSON.stringify([site.id,revision]):null
}
const stores=['info','original','rendered']
let opening
function database(){
 if(!opening)opening=new Promise((resolve,reject)=>{
  const req=indexedDB.open('aeromag.scenery',1)
  req.onupgradeneeded=()=>{for(const name of stores)req.result.createObjectStore(name)}
  req.onsuccess=()=>{
   const db=req.result
   db.onversionchange=()=>{db.close();opening=null}
   db.onclose=()=>{opening=null}
   resolve(db)
  }
  req.onerror=()=>reject(req.error)
 }).catch(error=>{opening=null;throw error})
 return opening
}
// Only metadata is read for the menu. Raw files and baked textures are read
// separately. A failed replacement leaves the previous image and settings intact.
async function photos(key,fields,write){
 const db=await database()
 return new Promise((resolve,reject)=>{
  const tx=db.transaction(fields,write===undefined?'readonly':'readwrite')
  const requests=[]
  try{
   for(const field of fields){
    const store=tx.objectStore(field)
    if(write===undefined)requests.push(key?store.get(key):store.getAll())
    else if(write)store.put(write[field],key)
    else store.delete(key)
   }
  }catch(error){tx.abort();reject(error);return}
  tx.oncomplete=()=>resolve(requests.map(r=>r.result))
  tx.onabort=()=>reject(tx.error)
 })
}

export async function customPhoto(site){
 const key=keyFor(site)
 if(!key)return null
 try{
  const [info,blob]=await photos(key,['info','rendered'])
  if(!info||!blob||key!==keyFor(site))return null
  const url=URL.createObjectURL(blob)
  return {url,credit:'自带航片 · 本机配准',width:info.width,height:info.height,
   dispose:()=>URL.revokeObjectURL(url)}
 }catch{return null} // No storage access: let the viewer load its normal imagery.
}

const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v))
const defaults=()=>({fit:'bounds',zoom:1,angle:0,x:0,y:0})
const meters=v=>Number(v.toFixed(2))
function extent(site){
 const {x,y}=site.preview||{}
 const w=x?.at(-1)-x?.[0],h=y?.at(-1)-y?.[0]
 return w>0&&h>0&&Number.isFinite(w+h)?{w,h}:null
}

// Work in metres, not screen pixels. Project the four terrain corners onto the
// rotated photo axes, then restrict panning to the actual spare margins.
function frame(area,source,pose){
 const {w,h}=area,{width,height}=source
 const angle=pose.angle*Math.PI/180,c=Math.cos(angle),s=Math.sin(angle)
 const rx=Math.abs(c)*w+Math.abs(s)*h,ry=Math.abs(s)*w+Math.abs(c)*h
 const sx=pose.fit==='bounds'?w:width,sy=pose.fit==='bounds'?h:height
 const k=Math.max(rx/sx,ry/sy)*pose.zoom,fw=sx*k,fh=sy*k
 const mx=Math.max(0,(fw-rx)/2),my=Math.max(0,(fh-ry)/2)
 const u=clamp(c*pose.x+s*pose.y,-mx,mx),v=clamp(-s*pose.x+c*pose.y,-my,my)
 return {fw,fh,angle,x:u*c-v*s,y:u*s+v*c}
}
function draw(canvas,image,{w,h},{fw,fh,angle,x,y}){
 const ctx=canvas.getContext('2d')
 ctx.setTransform(canvas.width/w,0,0,canvas.height/h,0,0)
 ctx.clearRect(0,0,w,h)
 ctx.translate(w/2+x,h/2+y)
 ctx.rotate(angle)
 ctx.imageSmoothingQuality='high'
 ctx.drawImage(image,-fw/2,-fh/2,fw,fh)
}
function sheet(width,height){
 const el=document.createElement('canvas')
 el.width=Math.max(1,Math.round(width));el.height=Math.max(1,Math.round(height))
 return el
}
async function readImage(blob,fn){
 const img=new Image(),url=URL.createObjectURL(blob)
 try{
  img.src=url
  await img.decode()
  return fn(img)
 }finally{
  URL.revokeObjectURL(url)
  img.removeAttribute('src')
 }
}
async function thumbnail(blob){
 const b=new Uint8Array(await blob.slice(0,12).arrayBuffer())
 const tag=String.fromCharCode(...b)
 if(!(b[0]===255&&b[1]===216&&b[2]===255||tag.startsWith('\x89PNG\r\n\x1a\n')||
  tag.startsWith('RIFF')&&tag.slice(8)==='WEBP'))throw Error('请选用 JPG、PNG 或 WebP 格式的航片。')
 return readImage(blob,img=>{
  const width=img.naturalWidth,height=img.naturalHeight
  const ratio=Math.min(1,1280/Math.max(width,height))
  const thumb=sheet(width*ratio,height*ratio)
  const ctx=thumb.getContext('2d')
  ctx.imageSmoothingQuality='high'
  ctx.drawImage(img,0,0,thumb.width,thumb.height)
  return {width,height,thumb}
 })
}
async function bake(area,source,pose){
 const {width,height,original}=source
 if(pose.fit==='bounds'&&pose.zoom===1&&!pose.angle&&Math.max(width,height)<=4096)
  return {width,height,rendered:original}
 const layout=frame(area,source,pose)
 const scale=Math.min(4096/Math.max(area.w,area.h),Math.max(width/layout.fw,height/layout.fh))
 const out=sheet(area.w*scale,area.h*scale)
 try{
  await readImage(original,image=>draw(out,image,area,layout))
  const rendered=await new Promise(resolve=>out.toBlob(resolve,'image/webp',.96))
  if(!rendered)throw Error('照片处理失败，请换用较小的图片。')
  return {width:out.width,height:out.height,rendered}
 }finally{out.width=out.height=1}
}

// A north-up hillshade from the selected ground grid remains fixed while the
// photo moves. It is a registration aid only and is never baked into the image.
function relief(canvas,site,area){
 const z=site.preview.z,ny=z?.length,nx=z?.[0]?.length
 if(!(ny>1&&nx>1))return false
 const w=canvas.width=Math.min(600,nx),h=canvas.height=Math.min(600,ny)
 const ctx=canvas.getContext('2d'),img=ctx.createImageData(w,h)
 const dx=area.w/(nx-1),dy=area.h/(ny-1)
 for(let j=0;j<h;j++)for(let i=0;i<w;i++){
  const y=Math.round((h-1-j)*(ny-1)/(h-1)),x=Math.round(i*(nx-1)/(w-1))
  const l=Math.max(0,x-1),r=Math.min(nx-1,x+1),b=Math.max(0,y-1),t=Math.min(ny-1,y+1)
  const u=(z[y][r]-z[y][l])/((r-l)*dx),v=(z[t][x]-z[b][x])/((t-b)*dy)
  const level=clamp(108+95*(u-v)/Math.hypot(u,v,.33),24,226)
  img.data.set([level*.81,level*1.08,level*1.2,255],4*(j*w+i))
 }
 ctx.putImageData(img,0,0)
 return true
}

const panelMarkup=`<summary><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
 <rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 16l5-5 5 5 3-3 5 5"/><circle cx="15" cy="9" r="1.6"/></svg>
 实景航片<span data-badge>本机选图</span></summary>
 <div class="aerialBody">
 <fieldset>
  <div class="aerialFiles">
   <input data-file type="file" accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp" hidden>
   <button type="button" data-pick>选择照片</button>
   <span data-formats>JPG / PNG / WebP</span>
   <select data-saved aria-label="选用本机保存的航片" hidden></select>
  </div>
  <div data-empty>选择或拖入覆盖本测区的正射图、俯拍照。默认上北，整张匹配测区边界。</div>
  <div data-edit hidden>
   <div class="aerialMeta"><span data-name></span><span data-size></span></div>
   <div class="aerialFrame">
    <div class="aerialMap"><canvas data-image role="img" tabindex="0" aria-label="上北航片预览，拖动或按方向键平移"></canvas><canvas data-shade hidden></canvas></div>
    <span class="aerialNorth" aria-hidden="true">北</span>
    <button type="button" data-overlay aria-pressed="false">叠加地形</button>
   </div>
   <div class="aerialMeta"><span data-span></span><output data-pan></output></div>
   <div class="aerialFit">
    <button type="button" data-fit="bounds">全图匹配</button>
    <button type="button" data-fit="cover">等比裁切</button>
   </div>
   <label>缩放<input data-zoom type="range" min="100" max="500" value="100"><output data-scale></output></label>
   <label>旋转<input data-angle type="range" min="-180" max="180" step=".5" value="0"><output data-degrees></output></label>
   <div class="aerialTips">放大后拖动或按方向键微调。旋转时自动铺满。</div>
   <div class="aerialActions">
    <button type="button" data-reset>复位</button>
    <button type="button" data-remove hidden>移除</button>
    <button type="button" data-revert hidden>取消</button>
    <button type="button" class="primary" data-save>保存并应用</button>
   </div>
  </div>
  <div class="aerialConfirm" data-confirm hidden>移除本版本的航片并恢复默认显示？
   <div><button type="button" data-keep>保留</button><button type="button" data-delete>确认移除</button></div>
  </div>
 </fieldset>
 <div data-note role="status"></div>
 <div class="aerialFoot">仅存当前浏览器，只影响显示。单张斜照无法还原真实侧面。</div>
 </div>`

export function photoPanel(host,site){
 host.querySelector(':scope > .aerialLayer')?.remove()
 const panel=document.createElement('details')
 panel.className='aerialLayer'
 panel.innerHTML=panelMarkup
 host.append(panel)
 const key=keyFor(site),area=extent(site)
 const get=id=>panel.querySelector('[data-'+id+']')
 const file=get('file'),list=get('saved'),preview=get('image'),field=panel.querySelector('fieldset')
 const note=(s,error=false)=>{get('note').textContent=s;get('note').classList.toggle('aerialError',error)}
 if(!key||!area){
  field.disabled=true;get('badge').textContent='等待地形'
  note('地形范围或场景版本缺失，请重新选择测区。',true)
  return panel
 }
 let source,pose,saved,busy=false,drag,dirty=false,prepared=false,scheduled=0
 function badge(){
  get('badge').textContent=dirty?'待保存':saved?'已应用':'本机选图'
  panel.classList.toggle('aerialBound',!!saved&&!dirty)
  get('edit').hidden=!source;get('empty').hidden=!!source
  get('pick').textContent=source?'更换照片':'选择照片'
  get('revert').hidden=!dirty;get('remove').hidden=!saved||dirty
  get('save').disabled=!dirty
  get('confirm').hidden=true
 }
 function paint(){
  if(!source)return
  const current=frame(area,source,pose)
  pose.x=current.x;pose.y=current.y
  if(!scheduled)scheduled=requestAnimationFrame(()=>{
   scheduled=0
   if(panel.isConnected&&source)draw(preview,source.thumb,area,frame(area,source,pose))
  })
  get('pan').textContent='东 '+meters(pose.x)+'　北 '+meters(-pose.y)+' 米'
  get('scale').textContent=Math.round(100*pose.zoom)+'%'
  get('degrees').textContent=pose.angle+'°'
  get('zoom').value=Math.round(100*pose.zoom);get('angle').value=pose.angle
  for(const el of panel.querySelectorAll('[data-fit]'))el.setAttribute('aria-pressed',String(el.dataset.fit===pose.fit))
 }
 function edit(change){
  if(busy||!source)return
  Object.assign(pose,change)
  dirty=true;badge();paint();note('')
 }
 async function show(blob,name,settings){
  const picture=await thumbnail(blob)
  if(!panel.isConnected)return
  source={original:blob,name,...picture}
  pose=settings?{...settings}:defaults()
  dirty=!settings
  if(!prepared){
   const size=900/Math.max(area.w,area.h)
   preview.width=Math.max(1,Math.round(area.w*size))
   preview.height=Math.max(1,Math.round(area.h*size))
   panel.querySelector('.aerialMap').style.setProperty('--photo-aspect',area.w/area.h)
   get('overlay').hidden=!relief(get('shade'),site,area)
   get('span').textContent=meters(area.w)+' × '+meters(area.h)+' 米'
   prepared=true
  }
  get('name').textContent=get('name').title=name
  get('size').textContent=source.width+' × '+source.height
  const stretch=source.width*area.h/(source.height*area.w)
  badge();paint()
  note(!settings&&Math.abs(Math.log(stretch))>.05?'图幅比例与测区不同。可选「等比裁切」避免拉伸。':'')
 }
 async function operation(label,fn){
  if(busy)return
  busy=true;field.disabled=true;drag=null
  panel.setAttribute('aria-busy','true')
  note(label)
  try{await fn()}
  catch(e){
   note(e?.name==='QuotaExceededError'?'本机存储空间不足，请清理空间或换用较小的照片。':
    e?.name==='EncodingError'?'照片无法解码，请检查文件是否完整。':
    e?.name==='Error'?e.message:'本机存储不可用，请检查浏览器站点设置。',true)
  }finally{
   busy=false;field.disabled=false;panel.removeAttribute('aria-busy')
  }
 }
 async function restore(){
  if(saved){
   const [blob]=await photos(key,['original'])
   if(!blob)throw Error('未找到原图，请重新选择。')
   await show(blob,saved.name,saved.pose)
  }else{
   source=null;dirty=false;badge();note('')
  }
 }
 async function init(){
  const [items]=await photos(null,['info'])
  saved=items.find(item=>item.key===key)
  const choices=items.filter(item=>item.key!==key).sort((a,b)=>b.at-a.at)
  list.replaceChildren(new Option('选用本机已有航片',''))
  for(const item of choices)list.add(new Option(item.name+' · '+item.site,item.key))
  list.hidden=!choices.length;get('formats').hidden=!!choices.length
  badge();note('')
  if(panel.open&&saved)await restore()
 }
 panel.ontoggle=()=>{
  if(!panel.open||busy)return
  if(!source&&saved)operation('正在读取原图…',restore)
 }
 const openFile=blob=>{if(blob)operation('正在读取照片…',()=>show(blob,blob.name))}
 get('pick').onclick=()=>file.click()
 file.onchange=()=>{openFile(file.files[0]);file.value=''}
 list.onchange=()=>{
  const selected=list.value
  list.value=''
  if(selected)operation('正在载入本机航片…',async()=>{
   const [info,blob]=await photos(selected,['info','original'])
   if(!blob)throw Error('此航片已移除，请重新选择。')
   await show(blob,info.name)
  })
 }
 panel.ondragover=e=>{e.preventDefault();e.dataTransfer.dropEffect='copy'}
 panel.ondrop=e=>{
  e.preventDefault()
  panel.open=true
  openFile(e.dataTransfer.files[0])
 }
 function pan(x,y){
  edit({x,y})
  if(Math.hypot(x-pose.x,y-pose.y)>.001)note('已到照片边界，继续放大可增加平移空间。')
 }
 preview.onpointerdown=e=>{
  if(busy||e.button!==0||!e.isPrimary)return
  preview.setPointerCapture(e.pointerId)
  drag={id:e.pointerId,x:pose.x,y:pose.y,sx:e.clientX,sy:e.clientY,box:preview.getBoundingClientRect()}
 }
 preview.onpointermove=e=>{
  if(!drag||e.pointerId!==drag.id)return
  pan(drag.x+(e.clientX-drag.sx)*area.w/drag.box.width,drag.y+(e.clientY-drag.sy)*area.h/drag.box.height)
 }
 preview.onlostpointercapture=()=>{drag=null}
 preview.onkeydown=e=>{
  const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key]
  if(!delta||busy)return
  e.preventDefault();e.stopPropagation()
  const step=Math.max(area.w,area.h)/(e.shiftKey?100:1000)
  pan(pose.x+step*delta[0],pose.y+step*delta[1])
 }
 get('zoom').oninput=e=>edit({zoom:+e.target.value/100})
 get('angle').oninput=e=>edit({angle:+e.target.value})
 get('overlay').onclick=e=>{
  const el=get('shade')
  el.hidden=!el.hidden
  e.currentTarget.setAttribute('aria-pressed',String(!el.hidden))
 }
 for(const el of panel.querySelectorAll('[data-fit]'))el.onclick=()=>edit({fit:el.dataset.fit})
 get('reset').onclick=()=>edit(defaults())
 get('revert').onclick=()=>operation('正在还原…',restore)
 get('remove').onclick=()=>{get('confirm').hidden=false;get('keep').focus()}
 get('keep').onclick=()=>{get('confirm').hidden=true;get('remove').focus()}
 function changed(){
  window.dispatchEvent(new CustomEvent('scenerychange',{detail:{id:site.id}}))
 }
 get('delete').onclick=()=>operation('正在移除…',async()=>{
  await photos(key,stores,null)
  saved=null;source=null;dirty=false;badge()
  note('已移除，恢复默认显示。');changed()
 })
 get('save').onclick=()=>operation('正在生成贴图…',async()=>{
  const {original,name}=source
  const {width,height,rendered}=await bake(area,source,pose)
  const info={key,site:site.name||site.id,at:Date.now(),name,pose:{...pose},width,height}
  await photos(key,stores,{info,original,rendered})
  saved=info;dirty=false;badge()
  note('已应用 · 贴图 '+width+' × '+height+' 像素，原图保留在本机。')
  changed()
 })
 operation('正在读取本机航片…',init)
 return panel
}

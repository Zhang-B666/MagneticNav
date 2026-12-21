// Each comparison is tied to a checked scene revision. Rebuilding the same
// asset or importing a nearby one must not inherit these observations.
const swiss='https://www.swisstopo.admin.ch/en/orthoimage-swissimage-10'
const us='https://imagery.geoplatform.gov/iipp/rest/services/NAIP/NAIP2021_CONUS/ImageServer'
const areas={
 rock:{image:'fa7000000008',w:192,h:192,where:'Piz d’Err · 46.53627°N 9.71977°E',
  detail:'航片以裸露岩面为主。实景来自摄影测量，避障高度取同一高程图的邻域最大值。未见明显房屋或林木。'},
 suburb:{image:'000000000001',w:252,h:252,where:'Wasatch · 40.73659°N 111.80812°W',
  detail:'航片能看到住宅、街道和树木。美国地质调查局提供地面高程，树冠按土地覆盖推算，建筑沿地图轮廓估高。'},
 forest:{image:'d16fe3a7af6e',w:600,h:600,where:'瑞士林区 · 46.60613°N 9.61425°E',
  detail:'航片可见密林和林间空地。桥面类的 170 个激光测点全部落在模型桥段内。两版树冠数量因建模方法不同而有差异。',
  pins:[['桥',142.5965,-181.4555,'桥段内有 170 个标为桥面的激光测点。']]},
 hill:{image:'201ea8032811',w:489,h:419,where:'瑞士山坡 · 46.60586°N 9.62995°E',
  detail:'A、B 两处疑似楼体更像植被，C 处凸起可能来自陡坎。点击标记查看局部及测点依据。',
  pins:[['A',-78.25,-38,'A 区高出地面 2.8 米以上的 391 个测点全部标为植被。'],
        ['B',-206.75,35.75,'B 区高出地面 2.8 米以上的 402 个测点全部标为植被。'],
        ['C',150.9682,30.9949,'C 点周围 1 米内地面起伏 17.55 米。点云版避障网格比此处裸地高 16.10 米，不能据此认定有楼。']]}
}
const scenes={
 asset_fa7000000008:['06f807e637fd','rock','摄影测量 · 高山岩面','岩层和磁体为模拟设置'],
 asset_000000000001:['fb2504f29cb2','suburb','实测裸地 · 住宅区','树冠与楼高为估算值'],
 asset_55f99a700fc9:['a96f97b559c5','forest','实测高程 · 林区','2020 年地表与 2023 年裸地，树冠由高差推算'],
 asset_d16fe3a7af6e:['b817103bc976','forest','分类点云 · 林区','2020 年激光测点，树冠按植被回波拟合'],
 asset_201ea8032811:['dbc791ac1a3a','hill','实测高程 · 山坡','两处楼体疑为植被，另有树冠漏绘'],
 asset_4cbf22aa2936:['589ef8bc2eb4','hill','分类点云 · 山坡','2021 年激光测点，两处疑似楼体的高位回波均属植被']
}
function checked(site){
 const item=scenes[site?.id],revision=site?.scene?.guard?.revision||site?.ready?.revision
 return item&&revision?.startsWith(item[0])?item:null
}
export function modelCounts(site){
 const c=site.ready?.counts
 if(!c)return ''
 const disputed=site.manifest?.geometry==='lidar'
 return [c.trees&&c.trees+' 个树冠模型',c.buildings&&c.buildings+(disputed?' 处拟合楼体':' 个楼体模型'),c.bridges&&c.bridges+' 段桥面'].filter(Boolean).join(' · ')
}
export function clearPhoto(box){
 const panel=box.querySelector('.sitePhoto')
 panel?.restorePhotoButton()
 panel?.remove()
 for(const el of box.querySelectorAll('[data-photo-inert]')){el.inert=false;delete el.dataset.photoInert}
}
export function addEvidence(summary,site,g,showCloud){
 const item=checked(site),area=areas[item?.[1]]
 const fixed=area&&Math.abs(g.dx-area.w)<=.01&&Math.abs(g.dy-area.h)<=.01
 const strip=document.createElement('div')
 strip.className='siteEvidence'+(item?.[1]==='hill'&&site.ready?.counts?.buildings?' disputed':'')
 strip.innerHTML=fixed?'<div><strong>'+item[2]+'</strong><small>'+item[3]+'</small></div><button type="button" id="comparePhoto">对照航片</button>':
  '<div><strong>当前测区</strong><small data-live-imagery>正在核对影像与地物来源…</small></div><button type="button" id="comparePhoto" hidden>对照航片</button>'
 summary.prepend(strip)
 const button=strip.querySelector('button')
 if(showCloud){
  const cloud=document.createElement('button')
  cloud.type='button';cloud.id='compareCloud';cloud.textContent='看同区点云'
  cloud.title='只切换预览，点击应用后才会更换实验地形'
  cloud.onclick=showCloud
  strip.insertBefore(cloud,button)
 }
 const box=summary.parentElement.querySelector('.inspectBox')
 if(fixed)button.onclick=()=>showPhoto(box,area,button)
 else{
  const name=site.manifest?.center
  const where=name?.length===2?'测区中心 · 经度 '+Number(name[0]).toFixed(5)+'°　纬度 '+Number(name[1]).toFixed(5)+'°':'配套测区'
  const w=Number(g.dx.toFixed(2)),h=Number(g.dy.toFixed(2))
  const update=({detail:{image,info}})=>{
   if(!strip.isConnected||!image?.url)return
   button.hidden=false
   button.onclick=()=>showPhoto(box,{w,h,where,detail:info,url:image.url,credit:image.credit},button)
  }
  strip.addEventListener('sceneryready',update)
 }
}
function showPhoto(box,area,button){
 clearPhoto(box)
 const survey=area===areas.forest?'forest':area===areas.hill?'hill':null
 const panel=document.createElement('div'),src=area.url?new URL(area.url,import.meta.url).href:new URL('./terrain/asset_'+area.image+'.jpg',import.meta.url).href
 const {w,h,where,pins=[]}=area,usa=area===areas.suburb
 panel.className='sitePhoto'
 panel.setAttribute('role','region')
 panel.setAttribute('aria-label','测区航片对照')
 panel.innerHTML='<header><b>'+where+'</b><button type="button" data-return>返回三维</button></header>'+
  '<div class="photoFrame"><div class="photoMap"><img alt="同范围正射航片" decoding="async"></div></div>'+
  '<div class="photoControls"></div><p role="status"></p><footer>上北 · '+w+' × '+h+' 米 <a target="_blank" rel="noopener noreferrer" href="'+(usa?us:swiss)+'">'+(usa?'USDA / USGS · NAIP 2021':survey?'SWISSIMAGE 2025 © swisstopo':'SWISSIMAGE © swisstopo')+' ↗</a></footer>'
 const map=panel.querySelector('.photoMap'),about=panel.querySelector('p'),controls=panel.querySelector('.photoControls')
 const back=panel.querySelector('[data-return]'),img=map.querySelector('img')
 if(area.url){
  const source=panel.querySelector('footer a')
  source.textContent=area.credit||'配套航片'
  if(/swisstopo/i.test(area.credit))source.href=swiss
  else if(/NAIP/i.test(area.credit))source.href=us
  else source.removeAttribute('href')
 }
 button.hidden=true
 panel.restorePhotoButton=()=>{button.hidden=false}
 const close=()=>{clearPhoto(box);button.focus({preventScroll:true})}
 map.style.setProperty('--aspect',w/h)
 back.onclick=close
 panel.onkeydown=e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close()}}
 for(const el of box.children)if(!el.inert){el.inert=true;el.dataset.photoInert=''}
 box.append(panel)
 back.focus({preventScroll:true})
 const locate=([,x,y])=>[.5+x/w,.5-y/h]
 for(const pin of pins){
  const dot=document.createElement('button'),[x,y]=locate(pin)
  dot.type='button';dot.title='放大查看 '+pin[0];dot.onclick=()=>zoom(pin)
  dot.style.left=x*100+'%';dot.style.top=y*100+'%'
  const label=document.createElement('span')
  label.textContent=pin[0];dot.append(label);map.append(dot)
 }
 function zoom(pin){
  const [x,y]=pin?locate(pin):[.5,.5],scale=pin?Math.min(5,w/112):1
  const offset=v=>Math.max(1-scale,Math.min(0,.5-v*scale))*100+'%'
  map.style.setProperty('--zoom',scale)
  map.style.transform='translate('+offset(x)+','+offset(y)+') scale('+scale+')'
  for(const b of controls.children)b.setAttribute('aria-pressed',String(b.textContent===(pin?.[0]||'全区')))
  about.textContent=pin?pin[3]:area.detail
 }
 if(!pins.length&&area.url)pins.push(['中心',0,0,area.detail])
 if(pins.length)for(const pin of [null,...pins]){
  const b=document.createElement('button')
  b.type='button';b.textContent=pin?.[0]||'全区';b.onclick=()=>zoom(pin)
  controls.append(b)
 }
 zoom(null)
 img.onerror=()=>{
  if(img.src!==src){
   panel.querySelector('footer a').textContent='SWISSIMAGE © swisstopo · 预览图 ↗'
   img.src=src
   return
  }
  controls.hidden=true;map.hidden=true;about.textContent='本地航片读取失败，可通过下方来源核查。'
 }
 img.src=survey?new URL('./scenery/'+survey+'.jpg',import.meta.url).href:src
}

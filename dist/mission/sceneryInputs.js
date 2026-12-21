import * as T from 'three'
import {customPhoto} from './photoLayer.js'

export async function file(url,signal){
 const r=await fetch(url,{signal})
 if(!r.ok)throw Error('缺少本地实景数据')
 return r.arrayBuffer()
}
export async function texture(url,signal){
 const map=await new T.TextureLoader().loadAsync(url)
 if(signal.aborted){map.dispose();signal.throwIfAborted()}
 map.colorSpace=T.SRGBColorSpace;map.anisotropy=8
 return map
}

function pause(ms,signal){
 return new Promise((resolve,reject)=>{
  signal.throwIfAborted()
  const abort=()=>{clearTimeout(id);reject(signal.reason)}
  const id=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve()},ms)
  signal.addEventListener('abort',abort,{once:true})
 })
}

// The same product contract is used for a cached, new, moved or resized map.
// Never look up a neighbouring tile by a human-readable name or by asset ID.
export async function products(site,signal,pending){
 const m=site.manifest||{}
 if(site.scene.meshURL||m.visual_key||site.readBlock)return {}
 if(!m.auto_photo&&!m.cloud_key&&!m.relief&&!m.top_key&&!site.preview?.surface)return {}
 const r=await fetch('/api/terrain/scenery',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({id:site.id,sha256:site.sha256}),signal})
 if(!r.ok)throw Error('实景服务暂不可用')
 let data=await r.json()
 if(data.state==='building'){
  pending()
  const poll=data.poll
  const limit=performance.now()+180000
  let delay=350
  while(data.state==='building'){
   if(performance.now()>limit)throw Error('实景仍在后台处理，可稍后重新选择')
   await pause(delay,signal)
   delay=Math.min(1600,delay*1.25)
   const reply=await fetch(poll,{signal})
   if(!reply.ok)throw Error('实景进度暂不可用')
   data=await reply.json()
  }
 }
 if(data.state!=='ready')throw Error(data.warning||'实景未生成')
 return data
}

// When imagery is unavailable, keep the real relief, cover and measured objects.
// Colours are indicative only and are labelled as such in every view.
function terrainColour(g,bed,classes){
 const s=g.site.scene
 if(!bed||!s.shape||!s.maskShape||!classes)return
 const [h,w]=s.shape,[mh,mw]=s.maskShape
 const c=document.createElement('canvas')
 const nx=c.width=Math.max(128,Math.min(1536,Math.ceil(g.dx*2)))
 const ny=c.height=Math.max(128,Math.min(1536,Math.ceil(g.dy*2)))
 const ctx=c.getContext('2d'),pixels=ctx.createImageData(nx,ny)
 const palette=[[148,136,111],[137,143,92],[73,99,67],[58,100,112],[150,148,140],[161,153,139]]
 const rand=(x,y)=>{let n=Math.imul(x,42131)^Math.imul(y,1234117);n=Math.imul(n^(n>>>11),10619863);return ((n^(n>>>16))&65535)/65535-.5}
 const noise=(x,y)=>{
  const u=Math.floor(x),v=Math.floor(y),a=x-u,b=y-v
  return (rand(u,v)*(1-a)+rand(u+1,v)*a)*(1-b)+(rand(u,v+1)*(1-a)+rand(u+1,v+1)*a)*b
 }
 for(let y=0;y<ny;y++)for(let x=0;x<nx;x++){
  const u=(x+.5)/nx,v=(y+.5)/ny
  const label=classes[Math.floor(v*mh)*mw+Math.floor(u*mw)]
  const color=palette[label]||palette[0]
  const j=Math.min(h-2,Math.floor(v*(h-1))),i=Math.min(w-2,Math.floor(u*(w-1))),p=j*w+i
  const steep=Math.hypot((bed[p+1]-bed[p])*(w-1)/g.dx,(bed[p+w]-bed[p])*(h-1)/g.dy)
  const rock=label<3?T.MathUtils.smoothstep(steep,.52,1.6):0
  const light=(label>2?7:19)*(noise(x*.057,y*.057)+noise(x*.22,y*.22)*.54+rand(x,y)*.55)
  const offset=((ny-y-1)*nx+x)*4
  for(let b=0;b<3;b++)pixels.data[offset+b]=color[b]*(1-rock)+(129-4*b)*rock+light
  pixels.data[offset+3]=255
 }
 ctx.putImageData(pixels,0,0)
 const map=new T.CanvasTexture(c)
 map.colorSpace=T.SRGBColorSpace;map.anisotropy=8
 return {map,credit:'无航片 · 示意材质',estimated:true}
}
export async function imagery(g,pack,bed,classes,signal){
 const site=g.site
 const local=await customPhoto(site)
 if(local){
  try{return {map:await texture(local.url,signal),credit:local.credit,user:true}}
  finally{local.dispose()}
 }
 signal.throwIfAborted()
 if(site.scene.meshURL||site.manifest?.visual_key)return null
 const own=site.preview?.ortho
 const options=[
  own&&{url:own,credit:site.manifest?.geometry==='stereo'?'双目匹配 · 表面颜色估计':'配套正射影像'},
  pack.image,
  site.builtin&&site.manifest?.geometry==='survey_ground'&&{url:new URL('./terrain/'+site.id+'.jpg',import.meta.url).href,credit:'USDA / USGS · NAIP 2021'}
 ]
 for(const a of options)if(a?.url){
  try{return {map:await texture(a.url,signal),credit:a.credit,url:a.url}}
  catch{signal.throwIfAborted();pack.warning='配套影像读取失败'}
 }
 return terrainColour(g,bed,classes)
}

// A height patch on a ridge is not sufficient evidence of a house. Sample
// inside each footprint in the aligned, south-up canopy grid before drawing.
export function visibleBuildings(items,g,input,source){
 if(!items?.length)return []
 const {raw,columns,rows,left,south,width,height}=input
 const bytes=raw&&new Uint8Array(raw),cm=raw&&new Int16Array(raw)
 return items.filter(([ring,,,kind])=>{
  if(kind!=='surface')return true
  let area=0,xmin=Infinity,ymin=Infinity,xmax=-Infinity,ymax=-Infinity
  for(let i=0;i<ring.length;i++){
   const [x,y]=ring[i],[a,b]=ring[(i+1)%ring.length]
   area+=x*b-y*a
   xmin=Math.min(xmin,x);xmax=Math.max(xmax,x);ymin=Math.min(ymin,y);ymax=Math.max(ymax,y)
  }
  area=Math.abs(area)*.5
  let samples=0,high=0
  if(raw)for(let i=0;i<11;i++)for(let j=0;j<11;j++){
   const x=xmin+(i+.5)*(xmax-xmin)/11,y=ymin+(j+.5)*(ymax-ymin)/11
   let inside=false
   for(let k=0,l=ring.length-1;k<ring.length;l=k++){
    const [a,b]=ring[k],[u,v]=ring[l]
    if((b>y)!==(v>y)&&x<(u-a)*(y-b)/(v-b)+a)inside=!inside
   }
   if(!inside)continue
   const col=Math.floor((x-left)*columns/width),row=Math.floor((y-south)*rows/height)
   if(col<0||row<0||col>=columns||row>=rows)continue
   const p=row*columns+col
   samples++
   if(bytes[p*8+4]>25&&cm[p*4+1]-cm[p*4]>200)high++
  }
  if(samples&&high/samples>(source==='classified'?.12:.38))return false
  // Small, irregular height islands without a footprint or classified roof
  // remain uncertain. Keep them on the collision/geometry view for review.
  const compact=area/Math.max(.01,(xmax-xmin)*(ymax-ymin))
  return !(ring.length>6&&(area<32||compact<.46))
 })
}

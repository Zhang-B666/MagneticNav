// Local JS/CSS only. This test never starts a task or reads a user's workspace.
import {strict as assert} from 'node:assert'
import {createServer} from 'node:http'
import {createRequire} from 'node:module'
import {once} from 'node:events'
import {existsSync,readdirSync,readFileSync,mkdirSync} from 'node:fs'
import {resolve,join,dirname} from 'node:path'
import {fileURLToPath} from 'node:url'

const root=resolve(dirname(fileURLToPath(import.meta.url)),'..')
const out=join(root,'output','playwright','photo-layer')
const require=createRequire(import.meta.url)
function browserModule(){
 const links=join(process.env.LOCALAPPDATA||'','ms-playwright','.links')
 const found=existsSync(links)?readdirSync(links).map(name=>readFileSync(join(links,name),'utf8').trim()):[]
 for(const id of [process.env.PLAYWRIGHT_MODULE,'playwright','playwright-core',...found].filter(Boolean)){
  try{return require(id).chromium}catch{}
 }
 throw Error('Set PLAYWRIGHT_MODULE to the installed playwright-core directory')
}
const chromium=browserModule()
const html=`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<link rel="stylesheet" href="style.css"><link rel="stylesheet" href="studio.css"><link rel="stylesheet" href="photoLayer.css">
<style>body{overflow:auto}.assetRight{width:min(355px,100vw);height:auto}#assetInfo{min-width:0}</style>
<body><div class="assetRight"><div id="assetInfo"></div></div><div hidden><canvas id="render"></canvas></div>
<script type="importmap">{"imports":{"three":"/three.module.js"}}</script>
<script type="module">
import {photoPanel,customPhoto} from './photoLayer.js'
const line=Array.from({length:65},(_,i)=>i)
const z=line.map(y=>line.map(x=>24*Math.cos(x/8)*Math.sin(y/6)))
window.events=[]
window.addEventListener('scenerychange',e=>events.push(e.detail.id))
window.load=revision=>{
 window.view?.dispose()
 window.site={id:'test',name:'临时山谷',scene:{guard:{revision},buildings:[],bridgeDecks:[]},preview:{x:[-120,120],y:[-80,80],z}}
 window.before=JSON.stringify(site)
 photoPanel(document.getElementById('assetInfo'),site)
}
window.photo=customPhoto
window.connect=async()=>{
 const T=await import('three'),{scenery}=await import('./scenery.js')
 const canvas=document.getElementById('render')
 const group=new T.Scene(),legacy=new T.Group(),world=new T.Group()
 const g={site,x:site.preview.x,y:site.preview.y,dx:240,dy:160}
 const land=new T.Mesh(new T.PlaneGeometry(g.dx,g.dy),new T.MeshBasicMaterial())
 world.userData.contour={value:0}
 group.add(land,legacy)
 window.original=land.material;window.land=land
 window.view=scenery({canvas,group,land,legacy,buildLegacy(){},g,world,crowns:[],release(){},draw(){},sync(){}})
 await view.ready
 window.readTopLeft=()=>{
  const renderer=new T.WebGLRenderer({canvas,preserveDrawingBuffer:true})
  renderer.setSize(120,80)
  const camera=new T.OrthographicCamera(-120,120,80,-80,.1,400)
  camera.position.z=20
  renderer.render(group,camera)
  const gl=renderer.getContext(),data=new Uint8Array(4)
  gl.readPixels(20,60,1,1,gl.RGBA,gl.UNSIGNED_BYTE,data)
  renderer.dispose()
  return Array.from(data)
 }
}
load('one')
</script>`
const server=createServer((req,res)=>{
 if(req.url==='/'){res.setHeader('Content-Type','text/html;charset=utf-8');return res.end(html)}
 const filename=req.url.slice(1)
 if(filename==='three.module.js'){
  res.setHeader('Content-Type','text/javascript')
  return res.end(readFileSync(join(root,'dist/vendor',filename)))
 }
 if(['photoLayer.js','style.css','studio.css','photoLayer.css','scenery.js','foliage.js','terrainEvidence.js',
     'sceneryInputs.js','groundDetails.js','canopyWorker.js','worldObjects.js','realBuildings.js'].includes(filename)){
  res.setHeader('Content-Type',filename.endsWith('.css')?'text/css':'text/javascript')
  return res.end(readFileSync(join(root,'dist/mission',filename)))
 }
 res.writeHead(404).end()
})
server.listen(0,'127.0.0.1')
await once(server,'listening')
let browser
try{
 browser=await chromium.launch({headless:true,...(process.platform==='win32'?{channel:'msedge'}:{})})
 const page=await browser.newPage({viewport:{width:375,height:790},locale:'zh-CN'})
 page.setDefaultTimeout(6000)
 const errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 const el=key=>page.locator('[data-'+key+']')
 const idle=()=>page.locator('.aerialLayer:not([aria-busy])').waitFor()
 const open=async()=>{
  await idle()
  await page.locator('.aerialLayer>summary').click()
  await idle()
 }
 const testURL='http://127.0.0.1:'+server.address().port
 await page.goto(testURL)
 await open()
 assert.equal(await page.evaluate(()=>photo(site)),null)
 await el('file').setInputFiles({name:'bad.jpg',mimeType:'image/jpeg',buffer:Buffer.from('bad file')})
 await idle()
 assert.ok((await el('note').textContent()).includes('请选择')||(await el('note').textContent()).includes('请选用'))
 await el('file').setInputFiles(join(root,'dist/mission/terrain/asset_201ea8032811.jpg'))
 await el('image').waitFor()
 await el('zoom').fill('154')
 await el('angle').fill('12.5')
 await el('overlay').click()
 const box=await el('image').boundingBox()
 const x=box.x+box.width*.5,y=box.y+box.height*.5
 await page.mouse.move(x,y)
 await page.mouse.down()
 await page.mouse.move(x+20,y-12,{steps:5})
 await page.mouse.up()
 assert.doesNotMatch(await el('pan').textContent(),/东 0\s+北 0/)
 const drag=await el('pan').textContent()
 await el('image').press('ArrowRight')
 assert.notEqual(await el('pan').textContent(),drag)
 mkdirSync(out,{recursive:true})
 await page.screenshot({path:join(out,'alignment.png')})
 await el('save').click()
 await idle()
 assert.deepEqual(await page.evaluate(()=>events),['test'])
 const dimensions=await page.evaluate(async()=>{
  if(JSON.stringify(site)!==before)throw Error('The terrain changed')
  const f=await photo(site)
  const im=new Image()
  im.src=f.url
  await im.decode()
  f.dispose()
  if(await fetch(f.url).then(()=>true,()=>false))throw Error('Object URL not revoked')
  return [im.naturalWidth,im.naturalHeight]
 })
 assert.ok(dimensions[0]>100&&Math.abs(dimensions[0]/dimensions[1]-1.5)<.02)
 await page.reload()
 await open()
 await el('image').waitFor()
 assert.equal(await el('angle').inputValue(),'12.5')
 assert.equal(await el('zoom').inputValue(),'154')
 await el('reset').click()
 assert.equal(await el('angle').inputValue(),'0')
 assert.equal(await el('zoom').inputValue(),'100')
 await el('revert').click()
 await idle()
 assert.equal(await el('angle').inputValue(),'12.5')
 await page.evaluate(()=>load('two'))
 await open()
 assert.equal(await page.evaluate(()=>photo(site)),null)
 await page.evaluate(()=>connect())
 assert.equal(await page.evaluate(()=>land.material===original),true)
 await el('saved').selectOption({index:1})
 await el('image').waitFor()
 assert.equal(await el('angle').inputValue(),'0')
 await el('save').click()
 await idle()
 assert.ok(await page.evaluate(async()=>{const image=await photo(site);image.dispose();return !!image.width}))
 await page.setViewportSize({width:320,height:780})
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
 await page.screenshot({path:join(out,'mobile.png')})
 await page.evaluate(async()=>{
  const c=document.createElement('canvas')
  c.width=5400;c.height=3600
  const ctx=c.getContext('2d')
  for(const [x,y,color] of [[0,0,'red'],[2700,0,'lime'],[0,1800,'blue'],[2700,1800,'white']]){
   ctx.fillStyle=color
   ctx.fillRect(x,y,2700,1800)
  }
  const blob=await new Promise(r=>c.toBlob(r,'image/png'))
  const file=new File([blob],'hi.png',{type:'image/png'})
  const dt=new DataTransfer()
  dt.items.add(file)
  document.querySelector('.aerialLayer').dispatchEvent(new DragEvent('drop',{dataTransfer:dt,bubbles:true,cancelable:true}))
 })
 await idle()
 assert.equal(await el('size').textContent(),'5400 × 3600')
 await page.waitForFunction(()=>view.active&&land.material!==original)
 await el('save').click()
 await idle()
 await page.waitForFunction(()=>view.active&&land.material.uniforms.map.value.image.width===4096)
 const limits=await page.evaluate(async()=>{const f=await photo(site);f.dispose();return [f.width,f.height]})
 assert.deepEqual(limits,[4096,2731])
 await el('angle').fill('90')
 await el('save').click()
 await idle()
 await page.waitForFunction(()=>view.active&&land.material.uniforms.map.value.image.width!==4096)
 const topLeft=await page.evaluate(async()=>{
  const f=await photo(site),im=new Image()
  im.src=f.url
  await im.decode()
  f.dispose()
  const c=document.createElement('canvas'),ctx=c.getContext('2d')
  ctx.drawImage(im,0,0,120,80)
  return Array.from(ctx.getImageData(20,20,1,1).data)
 })
 assert.ok(topLeft[2]>235&&topLeft[0]<25&&topLeft[1]<25&&topLeft[3]===255)
 const rendered=await page.evaluate(()=>readTopLeft())
 assert.ok(rendered[2]>210&&rendered[0]<35&&rendered[1]<35&&rendered[3]===255,rendered.join(','))
 await el('remove').click()
 await el('keep').click()
 await el('remove').click()
 await el('delete').click()
 await idle()
 await page.waitForFunction(()=>!view.active&&land.material===original)
 assert.equal(await page.evaluate(()=>photo(site)),null)
 assert.equal(await page.evaluate(()=>events.length),4)
 await page.evaluate(async()=>{
  const c=document.createElement('canvas')
  c.width=400;c.height=300
  const ctx=c.getContext('2d')
  ctx.fillStyle='#38bdf8';ctx.fillRect(0,0,400,300)
  const webp=await new Promise(r=>c.toBlob(r,'image/webp'))
  const dt=new DataTransfer()
  dt.items.add(new File([webp],'tile.webp',{type:'image/webp'}))
  const input=document.querySelector('input[data-file]')
  input.files=dt.files
  input.dispatchEvent(new Event('change'))
 })
 await idle()
 await page.locator('[data-fit="cover"]').click()
 await el('save').click()
 await idle()
 assert.deepEqual(await page.evaluate(async()=>{const f=await photo(site);f.dispose();return [f.width,f.height]}),[400,267])
 await el('remove').click()
 await el('delete').click()
 await idle()
 await page.evaluate(()=>load('one'))
 await open()
 await el('image').waitFor()
 assert.equal(await el('angle').inputValue(),'12.5')
 assert.deepEqual(errors,[])
 console.log('PASS isolated registration, storage, reuse, removal, rotation, WebGL, immutability and URL disposal',{dimensions,limits,topLeft,rendered})
}finally{
 await browser?.close()
 server.close()
}

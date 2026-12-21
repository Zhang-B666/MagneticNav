const {chromium}=require(process.env.LOCALAPPDATA+'/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright')
const fs=require('fs'),assert=require('node:assert/strict'),path=require('path'),{spawn}=require('node:child_process')
const root=fs.mkdtempSync(path.join(require('os').tmpdir(),'mission-qa-')),dir=root+'/',base='http://127.0.0.1:18317'
console.log('QA',root)
fs.copyFileSync('output/playwright/qa-1797322246000/missions.sqlite3',root+'/missions.sqlite3')
const proc=spawn(path.resolve('../软著交付整理_20261029/Aeromag_Simulation_Handoff_20261029_v2/runtime/python/python.exe'),['-B','server.py','18317'],{windowsHide:true,env:{...process.env,AEROMAG_WORKSPACE:root}})
proc.stderr.on('data',x=>console.log(x.toString().slice(-500)))
;(async()=>{
 for(let n=0;n<60;n++){
   if(await fetch(base+'/').then(r=>r.ok).catch(()=>false))break
   await new Promise(r=>setTimeout(r,300))
 }
 if(proc.exitCode!==null)throw Error('QA server unavailable')
 const browser=await chromium.launch({channel:'msedge',headless:true,args:['--enable-unsafe-swiftshader','--disable-background-timer-throttling']})
 try{
 let p=await browser.newPage({viewport:{width:1440,height:900}})
 const errors=[]
 p.on('response',async r=>{if(r.status()>=400)console.log(r.url(),(await r.text()).slice(0,320))})
 p.on('pageerror',e=>{errors.push(e.message);console.error(e.stack)})
 p.on('console',m=>{if(['error','warning'].includes(m.type()))console.log(m.text().slice(-800))})
 const shot=async name=>{
   await p.waitForTimeout(400);await p.screenshot({path:dir+name+'.jpg',quality:89})
   console.log(name,await p.locator('#time').innerText(),await p.locator('#error').textContent())
 }
 const click=s=>p.locator(s).click({timeout:10000})
 const ready=()=>p.waitForSelector('#load',{state:'hidden',timeout:48000})
 const until=(fn,arg)=>p.waitForFunction(fn,arg,{timeout:110000})
 const seek=async t=>{
   await p.locator('#seek').evaluate((el,t)=>{el.value=t;el.dispatchEvent(new Event('input'))},t)
   await p.waitForTimeout(420)
 }
 const call=(op,body={})=>fetch(base+'/api/v2/'+op,{method:'POST',body:JSON.stringify(body)}).then(r=>r.json())
 await p.goto(base+'/?log=fly_33c5d7fa57c345baa2437087d395e16a');await ready()
 await seek(85);await p.selectOption('#scope','0')
 await until(()=>document.querySelector('#error').textContent==='5.43 m')
 await click('#inputs');assert.match(await p.innerText('#content'),/外来 25 组/);await click('#close')
 await click('#saveStatus')
 await p.selectOption('#speed',{label:'8×'})
 await click('#start');await click('#launch')
 await p.waitForSelector('#stop')
 await until(()=>+document.querySelector('#seek').value>=5)
 const id=new URL(p.url()).searchParams.get('log')
 await p.close()
 const before=(await call('read',{id,after:132})).last
 await new Promise(r=>setTimeout(r,2050))
 const after=(await call('read',{id,after:132})).last
 assert(after>before);console.log('No browser',before,after)
 p=await browser.newPage({viewport:{width:1366,height:768}})
 p.on('pageerror',e=>errors.push(e.message))
 await p.goto(base);await ready()
 await p.waitForSelector('#takeover',{timeout:6500})
 await click('#takeover');await p.waitForSelector('#takeover',{state:'hidden'})
 await seek(3)
 assert.match(await p.textContent('#saveStatus'),/返回最新/)
 await click('#saveStatus')
 await p.waitForSelector('#stop',{state:'hidden',timeout:35000})
 await seek(85)
 await p.selectOption('#scope','0');await shot('paired-on')
 assert.equal(await p.textContent('#error'),'5.43 m')
 await click('#saveStatus');await click('#radio');await click('#start')
 await p.waitForSelector('#launch')
 assert.match(await p.innerText('#content'),/与原实验相比　机间通信/)
 await click('#launch');await p.waitForSelector('#stop')
 await p.waitForSelector('#stop',{state:'hidden',timeout:40000})
 await seek(85);await p.selectOption('#scope','0');await shot('paired-off')
 assert.equal(await p.textContent('#error'),'5.31 m')
 await click('#logs')
 const checks=p.locator('#records input')
 await checks.nth(0).check();await checks.nth(1).check()
 await click('#compare');await p.waitForSelector('#compareTime',{timeout:45000})
 assert.equal(await p.locator('#compareSeek').getAttribute('max'),'120')
 assert.match(await p.innerText('#cs0'),/86 组 · 配对 1/)
 assert.match(await p.innerText('#cs1'),/111 组 · 配对 2/)
 await shot('compare')
 await click('#close');await click('#logs')
 const pending=p.waitForEvent('download',{timeout:60000})
 await p.locator('.package').nth(1).click()
 const dl=await pending
 await dl.saveAs(dir+'run.zip')
 await click('#close');await click('#more')
 await p.waitForSelector('.shelves [data-kind]');await shot('resources')
 await click('#close');await click('#experiments');await click('#quickMode')
 const unpack=require('child_process').spawnSync('py',['-3','-c',[
   'import sys,zipfile,json,hashlib,pathlib',
   'p=pathlib.Path(sys.argv[1])',
   'z=zipfile.ZipFile(p/"run.zip")',
   'm=json.loads(z.read("manifest.json"))',
   'assert all(hashlib.sha256(z.read(n)).hexdigest()==e["sha256"] for n,e in m["files"].items())',
   '(p/"review.html").write_bytes(z.read("review.html"))'
 ].join('\n'),root],{windowsHide:true})
 assert.equal(unpack.status,0,String(unpack.stderr))
 await p.goto(require('url').pathToFileURL(dir+'review.html').href)
 await p.selectOption('#scope','0')
 assert.match(await p.textContent('#matched'),/5.43/)
 assert.match(await p.textContent('#groups'),/外来 25/)
 await p.screenshot({path:dir+'offline.jpg'})
 assert.deepEqual(errors,[]);console.log('PASS',root)
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>proc.kill())

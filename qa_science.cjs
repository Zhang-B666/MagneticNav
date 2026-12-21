const {chromium}=require(process.env.LOCALAPPDATA+'/npm-cache/_npx/31e32ef8478fbf80/node_modules/playwright')
const fs=require('fs'),assert=require('node:assert/strict'),path=require('path'),{spawn}=require('node:child_process')
const root=fs.mkdtempSync(path.join(require('os').tmpdir(),'mission-qa-')),dir=root+'/',base='http://127.0.0.1:18318'
console.log('QA',root)
fs.copyFileSync('output/playwright/qa-1797322246000/missions.sqlite3',root+'/missions.sqlite3')
const proc=spawn(path.resolve('../软著交付整理_20261029/Aeromag_Simulation_Handoff_20261029_v2/runtime/python/python.exe'),['-B','server.py','18318'],{windowsHide:true,env:{...process.env,AEROMAG_WORKSPACE:root}})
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
 const post=async (op,args)=>{
   const r=await fetch(base+'/api/'+op,{method:'POST',body:JSON.stringify(args)})
   const d=await r.json()
   assert(r.ok,d.error)
   return d
 }
 const boot=await (await fetch(base+'/api/bootstrap')).json(),c=boot.config
 const draft={earth_field:c.earth_field,ore_bodies:c.ore_bodies,geology:boot.geology.layers,drone:c.drone,planner:'fixed_lawnmower',terrain_asset:null}
 const {run_id:id}=await post('start',{draft,backend:'kinematic',verification_steps:160})
 for(let i=0;i<100;i++){
   const state=await (await fetch(base+'/api/run/'+id)).json()
   if(state.state==='FAILED')throw Error(state.error||state.message)
   if(['COMPLETED','TIME_LIMIT'].includes(state.state)){console.log(state.state,state.step,state.samples);break}
   await new Promise(r=>setTimeout(r,1500))
 }
 const {steps}=await post('v2/online',{id})
 console.log('Online versions',steps)
 assert(steps.length>1)
 const first=await post('v2/online',{id,step:steps[0]})
 assert.equal(first.step,steps[0])
 await p.goto(base+'/review.html?run='+id)
 await until(()=>document.querySelector('#historyTitle').textContent.includes('版'))
 await click('#historyTitle')
 await until(()=>document.querySelector('#historyTime').textContent.includes('步'))
 await p.locator('#historySeek').press('Home')
 await until(n=>document.querySelector('#historyTime').textContent.includes('第 '+n+' 步'),steps[0])
 await p.screenshot({path:dir+'science.jpg'})
 await p.goto(base+'/editor.html?tool=assets')
 await until(()=>window.workbench?.getState().page==='assets')
 await p.goto(base+'/atlas.html?site=piz&view=fleet')
 await p.waitForSelector('#phaseHint')
 await p.screenshot({path:dir+'fleet.jpg'})
 assert.deepEqual(errors,[])
 console.log('PASS',id)
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>proc.kill())

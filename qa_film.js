async p=>{
const errors=[];p.on('pageerror',e=>errors.push(e.message))
await p.goto('http://127.0.0.1:8766/');await p.waitForFunction(()=>!!window.atlas);await p.click('#film')
await p.waitForTimeout(1700)
let data=await p.locator('#movie').evaluate(v=>({width:v.videoWidth,time:v.currentTime,duration:v.duration,error:v.error?.message}))
await p.click('[data-minute="70"]');await p.waitForTimeout(700);data.jump=await p.locator('#movie').evaluate(v=>v.currentTime);await p.screenshot({path:'cinema.png'});await p.click('#close')
await p.click('#sceneSelect');await p.click('#alps');await p.click('#centerCrop');data.crop=await p.locator('.crop').evaluateAll(a=>a.map(b=>b.value));await p.click('#close')
await p.click('#sceneSelect');await p.click('#blocks');await p.waitForTimeout(300);data.file=await p.locator('#ground').evaluate(f=>f.files[0].name);await p.click('#close')
let widths=[];for(let width of [1920,1366,1152,905,744,390,360]){await p.setViewportSize({width,height:900});widths.push(await p.evaluate(()=>[innerWidth,document.documentElement.scrollWidth,document.querySelector('header').offsetHeight]))}
await p.setViewportSize({width:1680,height:1000});return {errors,data,widths}}

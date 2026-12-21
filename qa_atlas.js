async page=>{
const p=page, errors=[],ok=[]
p.on('pageerror',e=>errors.push(e.message))
const check=(b,s)=>{if(!b)throw Error(s);ok.push(s)}
const text=id=>page.locator(id).innerText()
const base='http://127.0.0.1:8766/'
await page.setViewportSize({width:1680,height:1000})
await p.goto(base);await p.waitForFunction(()=>!!window.atlas)
check((await text('#title')).includes('Wasatch'),'active base')
await p.waitForTimeout(450);await p.screenshot({path:'official.png'})
await p.click('#point');await p.mouse.click(550,435);check((await text('#reading')).includes('坡度'),'point')
await p.click('#cut');await p.mouse.click(530,464);await p.mouse.click(730,422);check(!(await text('#reading')).includes('240.05'),'custom profile')
await p.click('#example');await p.waitForFunction(()=>!!atlas.getResult());await p.evaluate(()=>atlas.time(194))
check((await text('#rx')).includes('/'),'time playback')
await p.click('#logIndex');check((await text('#dialog')).includes('地面站使用'),'packet trace')
await p.fill('#logSeq','8');await p.locator('#logSeq').press('Tab');await p.click('#seekPacket')
check(Number((await text('#stamp')).split(' ')[0])<5,'seek sample')
await p.evaluate(()=>atlas.time(451));check(await text('#rx')==='1745 / 1804','delivery count')
await p.click('#probe');await p.click('#advance');await p.waitForTimeout(450);check((await text('#label')).includes('1745'),'arrival filtered map')
await p.screenshot({path:'delivered.png'})
await p.click('[data-mode=records]');await p.waitForSelector('#radioReplay');check((await text('#results')).includes('run_9d6f84af1ee0'),'history retained')
await p.click('#radioReplay');await p.waitForFunction(()=>atlas.getResult()?.options.radio==='ns3');await p.evaluate(()=>atlas.time(147));check(await text('#rx')==='63 / 590','wifi trace')
await p.click('[data-mode=site]');await p.click('[data-mode=fleet]');await p.waitForSelector('[data-u]')
await p.selectOption('#radio','limited');await p.check('#outage');await p.check('#retry');await p.waitForTimeout(500);check(await p.isChecked('#retry'),'buffering')
await p.click('[data-mode=site]');await p.click('a[href*="tool=ores"]');await p.waitForFunction(()=>!!window.workbench);check((await text('#inspector-title')).includes('矿体'),'ore editor')
await p.click('a.brand');await p.waitForFunction(()=>!!window.atlas)
check(!/ChatGPT|提示词|AI 批注|Codex/i.test(await text('body')),'clean interface')
check(!errors.length,JSON.stringify(errors))
return {ok,errors}}

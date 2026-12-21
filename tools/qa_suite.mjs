#!/usr/bin/env node
/**
 * 磁航仿真工作台 · 用户可执行全栈测评与压力测试套件 (Zero-dependency, Node 24 + Edge CDP)
 *
 * 用法:
 *   node tools/qa_suite.mjs [--url http://127.0.0.1:8766] [--stress 40] [--out output/qa_report]
 *
 * 包含两大模块:
 *   A. 真实前端浏览器 E2E 交互与 UI 回归测试 (通过 Edge Headless CDP)
 *   B. 接口契约、边界泛化性、安全健壮性与高并发压力测试
 */

import { spawn } from 'node:child_process'
import fs from 'node:fs'
import { createHash } from 'node:crypto'
import path from 'node:path'
import net from 'node:net'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(__dirname, '..')

const args = process.argv.slice(2)
const arg = (k, def) => {
  const i = args.indexOf(k)
  return i >= 0 && args[i + 1] ? args[i + 1] : def
}
const BASE_URL = arg('--url', 'http://127.0.0.1:8766').replace(/\/$/, '')
const STRESS_CONCURRENCY = Number(arg('--stress', '40'))
const OUT_PREFIX = path.resolve(ROOT, arg('--out', 'output/qa_report'))
fs.mkdirSync(path.dirname(OUT_PREFIX), { recursive: true })

const findings = []
const record = (suite, name, status, detail = '', metrics = null) => {
  const item = { suite, name, status, detail, metrics, at: new Date().toISOString() }
  findings.push(item)
  const icon = status === 'PASS' ? '[PASS]' : status === 'WARN' ? '[WARN]' : '[FAIL]'
  console.log(`${icon} (${suite}) ${name}${detail ? ' — ' + detail : ''}`)
}

const percentile = (arr, p) => {
  if (!arr.length) return 0
  const s = [...arr].sort((a, b) => a - b)
  return Number(s[Math.min(s.length - 1, Math.max(0,Math.ceil((p / 100) * s.length)-1))].toFixed(1))
}

async function timedFetch(url, opts = {}, timeoutMs = 15000) {
  const ctrl = new AbortController()
  const t = setTimeout(() => ctrl.abort(), timeoutMs)
  const t0 = performance.now()
  try {
    const res = await fetch(url, { ...opts, signal: ctrl.signal })
    const text = await res.text()
    const ms = performance.now() - t0
    let json = null
    try { json = JSON.parse(text) } catch {}
    return { ok: res.ok, status: res.status, ms, text, json, error: null }
  } catch (e) {
    return { ok: false, status: 0, ms: performance.now() - t0, text: '', json: null, error: e.message }
  } finally {
    clearTimeout(t)
  }
}

function findBrowser() {
  const candidates = [
    process.env.QA_BROWSER,
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  ].filter(Boolean)
  return candidates.find(p => fs.existsSync(p)) || null
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer()
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address()
      srv.close(() => resolve(port))
    })
    srv.on('error', reject)
  })
}

class CDPClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl
    this.id = 0
    this.pending = new Map()
    this.handlers = new Map()
  }
  async connect() {
    await new Promise((resolve, reject) => {
      this.ws = new WebSocket(this.wsUrl)
      this.ws.addEventListener('open', resolve)
      this.ws.addEventListener('error', reject)
      this.ws.addEventListener('message', ev => {
        const msg = JSON.parse(ev.data)
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve: res, reject: rej } = this.pending.get(msg.id)
          this.pending.delete(msg.id)
          if (msg.error) rej(new Error(msg.error.message))
          else res(msg.result)
        } else if (msg.method) {
          for (const fn of this.handlers.get(msg.method) || []) fn(msg.params)
        }
      })
    })
  }
  on(method, fn) {
    if (!this.handlers.has(method)) this.handlers.set(method, [])
    this.handlers.get(method).push(fn)
  }
  send(method, params = {}) {
    const id = ++this.id
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject })
      this.ws.send(JSON.stringify({ id, method, params }))
    })
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    })
    if (r.exceptionDetails) {
      throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text || 'Eval error')
    }
    return r.result?.value
  }
  close() {
    try { this.ws?.close() } catch {}
  }
}

const sleep = ms => new Promise(r => setTimeout(r, ms))

async function waitFor(cdp, expr, timeoutMs = 15000, intervalMs = 150) {
  const end = Date.now() + timeoutMs
  while (Date.now() < end) {
    try {
      const v = await cdp.eval(expr)
      if (v) return v
    } catch {}
    await sleep(intervalMs)
  }
  return false
}

// ============================================================================
// PART A: 真实前端浏览器 E2E 与 UI 健康度测评
// ============================================================================
async function runFrontendTests() {
  const browserPath = findBrowser()
  if (!browserPath) {
    record('Frontend', '浏览器检测', 'FAIL', '未找到 Edge 或 Chrome，无法执行前端实测')
    return
  }
  const port = await freePort()
  const userDataDir = path.join(ROOT, 'output', '.qa_edge_profile_' + Date.now())
  fs.mkdirSync(userDataDir, { recursive: true })
  const proc = spawn(browserPath, [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${userDataDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-gpu-sandbox',
    '--window-size=1440,900',
    'about:blank',
  ], { stdio: 'ignore' })

  let cdp = null
  try {
    let target = null
    for (let i = 0; i < 40; i++) {
      try {
        const res = await fetch(`http://127.0.0.1:${port}/json/list`)
        const list = await res.json()
        target = list.find(x => x.type === 'page')
        if (target?.webSocketDebuggerUrl) break
      } catch {}
      await sleep(200)
    }
    if (!target) throw new Error('无法连接 Edge CDP 调试端口')

    cdp = new CDPClient(target.webSocketDebuggerUrl)
    await cdp.connect()
    await cdp.send('Page.enable')
    await cdp.send('Runtime.enable')
    await cdp.send('Network.enable')
    await cdp.send('Log.enable')
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: 1440, height: 900, deviceScaleFactor: 1, mobile: false,
    })

    const consoleErrors = []
    const failedReqs = []
    const abortedReqs = []
    const reqUrls = new Map()

    cdp.on('Runtime.consoleAPICalled', p => {
      if (p.type === 'error') consoleErrors.push(p.args.map(a => a.value || a.description).join(' '))
    })
    cdp.on('Runtime.exceptionThrown', p => {
      consoleErrors.push(p.exceptionDetails.exception?.description || p.exceptionDetails.text)
    })
    cdp.on('Network.requestWillBeSent', p => reqUrls.set(p.requestId, p.request.url))
    cdp.on('Network.responseReceived', p => {
      if (p.response.status >= 400) {
        failedReqs.push({ url: p.response.url, status: p.response.status })
      }
    })
    cdp.on('Network.loadingFailed', p => {
      const url = reqUrls.get(p.requestId) || ''
      if (p.canceled) abortedReqs.push({ url, reason: p.errorText })
      else failedReqs.push({ url, status: 0, reason: p.errorText })
    })

    // 1. 打开自定义主实验台 (?bench=1) 并测量加载耗时
    const t0 = performance.now()
    await cdp.send('Page.navigate', { url: `${BASE_URL}/?bench=1` })
    const loaded = await waitFor(cdp, `Boolean(document.getElementById('load')?.hidden && document.getElementById('benchCanvas'))`, 25000)
    const loadMs = Math.round(performance.now() - t0)
    record('Frontend', '主实验台首屏加载与三维初始化', loaded ? 'PASS' : 'FAIL',
      loaded ? `加载耗时 ${loadMs} ms` : '25秒内未完成加载', { loadMs })

    const capture = async name => {
      if (!args.includes('--views')) return
      const {data} = await cdp.send('Page.captureScreenshot', {format:'png'})
      fs.writeFileSync(OUT_PREFIX+'-'+name+'.png', Buffer.from(data,'base64'))
    }
    if(args.includes('--navigation')){
      if(!loaded)throw Error('主台未就绪')
      const {verifyNavigation}=await import('./qa_navigation.mjs')
      await verifyNavigation({cdp,record,waitFor,capture,site:arg('--site','b27caf2a9846')})
      record('Navigation','无脚本异常',consoleErrors.length?'FAIL':'PASS',consoleErrors.join(' | '))
      return
    }
    if (args.includes('--scenery-only')){
      if(!loaded)throw Error('主台未就绪 '+await cdp.eval("document.querySelector('#load')?.textContent"))
      await cdp.eval("document.getElementById('more').click()")
      await cdp.eval(`document.querySelector('.shelves [data-kind="0"]').click()`)
      await waitFor(cdp,"!!document.querySelector('#comparePhoto')&&!document.querySelector('.loadingPreview')",18000)
      const surveyEntry=await cdp.eval(`(()=>{
        document.querySelector('#localData')?.click()
        const visible=id=>document.getElementById(id)?.getClientRects().length>0
        const opened=visible('groundData')&&visible('roofData')&&visible('orthoData')&&visible('ingestLayers')
        document.querySelector('#leaveSource')?.click()
        return opened&&!visible('orthoData')
      })()`)
      record('Scenery','打开测绘文件，核对高程、障碍表面和正射航片入口并返回',surveyEntry?'PASS':'FAIL')
      let sites=arg('--sites','d16fe3a7af6e,4cbf22aa2936,000000000001').split(',')
      if(args.includes('--fresh-map')){
        if(BASE_URL!=='http://127.0.0.1:18765')throw Error('新建选区测试使用独立工作区')
        const prior=await cdp.eval("Array.from(document.querySelectorAll('[data-resource]'),el=>el.dataset.resource)")
        await cdp.eval(`(()=>{
          document.querySelector('#openMap').click()
          for(const [id,value] of Object.entries({geoLat:Number(${JSON.stringify(arg('--fresh-lat','46.60649'))}),geoLon:Number(${JSON.stringify(arg('--fresh-lon','9.61576'))}),geoWidth:284,geoHeight:218,geoTexture:'auto'})){
            const e=document.getElementById(id);e.value=value;e.dispatchEvent(new Event('input',{bubbles:true}))
          }
          document.querySelector('#buildRegion').click()
        })()`)
        const fresh=await waitFor(cdp,"!!document.querySelector('#geoOnline[hidden]')&&!!document.querySelector('[data-resource][aria-pressed=true]')&&!document.querySelector('.inspectBox.loadingPreview')",210000)
        const current=await cdp.eval("document.querySelector('[data-resource][aria-pressed=true]')?.dataset.resource")
        if(!fresh||!current||prior.includes(current))throw Error('未生成新测区 '+await cdp.eval("document.querySelector('#geoMessage')?.textContent"))
        sites=[current.slice(6)]
        record('Scenery','世界地图新建未缓存坐标 284 × 218 米','PASS',current)
      }
      for(const id of sites){
        const selector='[data-resource="asset_'+id+'"]'
        if(!args.includes('--fresh-map'))await cdp.eval(`(()=>{
          if(!document.querySelector('${selector}'))document.querySelector('#showVariants[aria-expanded=false]')?.click()
          document.querySelector('${selector}').click()
        })()`)
        const ready=await waitFor(cdp,`document.querySelector('${selector}')?.getAttribute('aria-pressed')==='true'&&document.querySelector('#inspectCanvas')?.dataset.sceneReady==='true'&&document.querySelector('#inspectCanvas').dataset.scenery!=='loading'&&document.querySelector('#inspectCanvas').dataset.region!=='loading'&&!document.querySelector('.inspectBox.loadingPreview')`,120000)
        const meta=await cdp.eval("({...document.querySelector('#inspectCanvas')?.dataset})")
        record('Scenery','实景 '+id,ready&&['active','mesh'].includes(meta.scenery)&&meta.region!=='missing'?'PASS':'FAIL',JSON.stringify(meta))
        if(args.includes('--fresh-map'))record('Scenery','未手动切换或刷新即完成高清航片、植被和周边地形',
          ready&&meta.imageSource==='local'&&meta.coverSource==='height'&&meta.region==='active'&&+meta.canopyTiles>0?'PASS':'FAIL')
        if(!ready)continue
        await sleep(750)
        await capture(id+'-overview')
        const box=await cdp.eval("document.querySelector('#inspectCanvas').getBoundingClientRect().toJSON()")
        const detail=async name=>{
          const clip={x:Math.ceil(box.x),y:Math.ceil(box.y),width:Math.floor(box.width),height:Math.floor(box.height),scale:1}
          const {data}=await cdp.send('Page.captureScreenshot',{format:'png',clip})
          fs.writeFileSync(OUT_PREFIX+'-'+id+'-'+name+'.png',Buffer.from(data,'base64'))
        }
        await cdp.eval("document.querySelector('#inspectNav [data-nearby]').click()")
        await sleep(400)
        await detail('near')
        if(meta.scenery==='mesh')continue
        if(meta.imageSource==='local'){
          const compare=await cdp.eval(`(()=>{
           const btn=document.querySelector('#comparePhoto')
           if(!btn||btn.hidden)return false
           btn.click()
           return !!document.querySelector('.sitePhoto')
          })()`)
          const visible=compare&&await waitFor(cdp,"document.querySelector('.sitePhoto img')?.naturalWidth>0",8000)
          if(compare)await cdp.eval("document.querySelector('.sitePhoto [data-return]').click()")
          record('Scenery','新测区同范围正射图 '+id,visible?'PASS':'FAIL')
        }
        await cdp.eval("document.querySelector('#inspectNav [data-photo-switch]').click()")
        await detail('old')
        await cdp.eval("document.querySelector('#inspectNav [data-photo-switch]').click()")
        await cdp.eval("document.querySelector('#modelTop').click()")
        await detail('top')
        record('Scenery','切换实景、几何与俯视 '+id,(await cdp.eval("document.querySelector('#inspectCanvas').dataset.scenery==='active'"))?'PASS':'FAIL')
      }
      if(args.includes('--scenery-bench')){
        const enabled=await waitFor(cdp,"!!document.querySelector('#applyBench:enabled')",50000)
        if(!enabled)throw Error('预览未能应用 '+await cdp.eval("document.querySelector('#libMsg')?.textContent"))
        await cdp.eval("document.querySelector('#applyBench').click()")
        await sleep(1000)
        const benchReady=await waitFor(cdp,"document.querySelector('#load')?.hidden&&document.querySelector('#benchCanvas')?.dataset.scenery==='active'",32000)
        record('Scenery','实景随测区进入主台',benchReady?'PASS':'FAIL')
        if(benchReady){
          for(const eye of ['top','scene','follow','ore','scene']){
            await cdp.eval(`document.querySelector('[data-eye="${eye}"]').click()`)
            await sleep(330)
            await capture('bench-'+eye)
          }
          await cdp.eval("document.querySelector('#options [data-nearby]').click()")
          await sleep(400)
          await capture('bench-near')
          const invariants=await cdp.eval(`(async()=>{
            const canvas=document.querySelector('#benchCanvas')
            const toggle=document.querySelector('#options [data-photo-switch]')
            async function input(){
              const draft=localStorage.getItem('aeromag.bench.v10')
              const r=await fetch('/api/forward/key',{method:'POST',headers:{'Content-Type':'application/json'},body:draft})
              const key=(await r.json()).key
              return {draft,key,state:canvas.dataset.scenery}
            }
            const original=await input()
            toggle.click()
            const off=await input()
            toggle.click()
            const restored=await input()
            return {states:[original,off,restored].map(i=>i.state).join(','),
              draft:!!original.draft&&[off,restored].every(i=>i.draft===original.draft),
              field:!!original.key&&[off,restored].every(i=>i.key===original.key),key:original.key}
          })()`)
          record('Scenery','切换显示前后草稿和正演模型编号不变',invariants?.draft&&invariants?.field&&invariants.states==='active,disabled,active'?'PASS':'FAIL',JSON.stringify(invariants))
        }
      }
      record('Scenery','渲染异常',failedReqs.length+consoleErrors.length?'FAIL':'PASS',JSON.stringify({consoleErrors,failedReqs}).slice(0,2200))
      return
    }
    const checkMenu = async () => cdp.eval(`(()=>{
      const d=document
      d.querySelector('#experiments').click()
      const paths=Array.from(d.querySelectorAll('#content .route'),n=>n.id||n.pathname)
      d.querySelector('#close').click()
      return paths.join(',')==='returnBench,returnQuick,/validation/r21.html'
    })()`)
    if(loaded){
      const aerial=await cdp.eval(`Boolean(document.querySelector('[data-eye="top"].on') && document.querySelector('#hud:not([hidden])') && document.querySelector('#benchCanvas').dataset.sceneReady==='true')`)
      record('Frontend','默认航测与机号标记', aerial?'PASS':'FAIL',aerial?'主台实景已加载，航测标记已启用':'未进入航测')
      await capture('aerial')
      const visited=[]
      for(const eye of ['scene','follow','ore','top']){
        if(await cdp.eval(`(()=>{
          const btn=document.querySelector('[data-eye="${eye}"]')
          btn.click()
          return btn.getAttribute('aria-pressed')==='true' && document.querySelector('#hud').hidden===('${eye}'!=='top')
        })()`))visited.push(eye)
        if(eye!=='top')await capture(eye)
      }
      record('Frontend','航测、三维、跟飞与地下透视往返',visited.length===4?'PASS':'FAIL',visited.join(' → '))
      record('Frontend','主台实验菜单仅保留三个入口',await checkMenu()?'PASS':'FAIL')
    }
    // 等待正演就绪
    await waitFor(cdp, `Boolean(document.getElementById('start') && !document.getElementById('start').textContent.includes('正演中'))`, 20000)

    const fieldReady=await waitFor(cdp,`document.querySelector('[data-eye="surface"]:enabled')!=null`,12000)
    if(fieldReady){
      const shown=await cdp.eval(`(()=>{
        document.querySelector('[data-eye="surface"]').click()
        const legend=document.getElementById('surfaceLegend')
        return !legend.hidden&&legend.textContent.includes('正演总场异常')&&legend.textContent.includes('纳特斯拉')
      })()`)
      await capture('surface')
      await cdp.eval("document.getElementById('reset').click()")
      const reset=await cdp.eval(`document.querySelector('[data-eye="top"].on')!=null&&document.getElementById('surfaceLegend').hidden`)
      record('Frontend','正演磁场曲面与航测复位',shown&&reset?'PASS':'FAIL','曲面可见 '+shown+'，复位 '+reset)
    }else record('Frontend','正演磁场曲面与航测复位','WARN','正演尚未就绪')

    // 2. 检测右侧各 Tab 切换 & 控件可用性 & 下拉框高度/溢出问题
    const tabs = ['monitor', 'measured', 'ore', 'task']
    const selectIssues = []
    for (const tabKey of tabs) {
      await cdp.eval(`document.querySelector('[data-page="${tabKey}"]')?.click()`)
      await sleep(300)
      const check = await cdp.eval(`(() => {
        const panel = document.getElementById('benchPanel');
        const sels = [...panel.querySelectorAll('select')].filter(s => s.offsetParent !== null);
        const bad = sels.map(s => {
          const cs = getComputedStyle(s);
          const r = s.getBoundingClientRect();
          return { id: s.id, h: Math.round(r.height), w: Math.round(r.width), appearance: cs.appearance, padR: cs.paddingRight };
        });
        const overflow = panel.scrollWidth > panel.clientWidth + 2;
        return { tab: '${tabKey}', overflow, selects: bad };
      })()`)
      if (check.overflow) {
        record('Frontend', `右侧面板横向溢出 (${tabKey})`, 'FAIL', '出现水平滚动条/内容截断')
      }
      for (const s of check.selects) selectIssues.push({ tab: tabKey, ...s })
    }
    record('Frontend', '右侧四标签页切换与无横向溢出', 'PASS', `共检测 ${tabs.length} 个标签页，${selectIssues.length} 个可见下拉框`, { selectIssues })

    // 3. 检测沉浸视图是否真的隐藏了右侧栏
    await cdp.eval(`document.getElementById('clean')?.click()`)
    await sleep(250)
    const cleanCheck = await cdp.eval(`(() => {
      const drawer = document.getElementById('drawer');
      const r = drawer?.getBoundingClientRect();
      return { cleanClass: document.body.classList.contains('clean'), drawerVisible: r ? r.width > 0 && getComputedStyle(drawer).display !== 'none' : false };
    })()`)
    await cdp.eval(`document.getElementById('exit')?.click()`)
    await sleep(200)
    record('Frontend', '沉浸视图全屏纯净度', cleanCheck.cleanClass && !cleanCheck.drawerVisible ? 'PASS' : 'FAIL',
      cleanCheck.drawerVisible ? '进入沉浸视图后右侧栏依然占据画面（未隐藏）' : '已全屏隐藏非画布区域', cleanCheck)

    // 4. 检测飞行轨迹 Toast 是否与右下角文字重叠
    await cdp.eval(`document.getElementById('paths')?.click()`)
    await sleep(250)
    const overlapCheck = await cdp.eval(`(() => {
      const toast = document.getElementById('toast');
      const note = document.getElementById('statusLine');
      if (!toast || toast.hidden || !note) return { overlap: false, toastHidden: true };
      const a = toast.getBoundingClientRect(), b = note.getBoundingClientRect();
      const overlap = !(a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom);
      return { overlap, toast: [a.left, a.top, a.right, a.bottom].map(Math.round), statusLine: [b.left, b.top, b.right, b.bottom].map(Math.round) };
    })()`)
    record('Frontend', 'Toast 提示与画布底部状态栏防遮挡', overlapCheck.overlap ? 'FAIL' : 'PASS',
      overlapCheck.overlap ? 'Toast 弹窗与底部状态栏发生几何重叠' : '无重叠', overlapCheck)

    // 5. 检测资源库 3 张入口大卡片 & 子页面（巡航算法 / 地形磁体 / 无人机）
    await cdp.eval(`document.getElementById('more')?.click()`)
    await sleep(500)
    const shelvesCheck = await cdp.eval(`(() => {
      const dlg = document.getElementById('dialog');
      const cards = [...dlg.querySelectorAll('.shelves button')];
      const closeBtn = document.getElementById('close');
      return {
        open: dlg.open,
        cardCount: cards.length,
        hasAlgoCanvasOrRichSvg: Boolean(dlg.querySelector('[data-kind="2"] canvas, [data-kind="2"] svg.algoCoverArt')),
        closeHasAriaLabel: Boolean(closeBtn?.getAttribute('aria-label') || closeBtn?.title),
      };
    })()`)
    record('Frontend', '资源库入口卡片与视觉丰富度',
      shelvesCheck.cardCount === 3 && shelvesCheck.hasAlgoCanvasOrRichSvg ? 'PASS' : 'WARN',
      `卡片数=${shelvesCheck.cardCount}, 算法卡片含富图形封面=${shelvesCheck.hasAlgoCanvasOrRichSvg}`, shelvesCheck)

    const coverReady=await waitFor(cdp,`document.querySelector('#tileLand')?.dataset.ready==='true'`,5000)
    record('Frontend','实测地形剖面封面',coverReady?'PASS':'FAIL','检查独立取景及高程载入')
    await capture('shelves')
    // 点击进入「巡航算法」
    await cdp.eval(`document.querySelector('.shelves [data-kind="2"]')?.click()`)
    await waitFor(cdp, `Boolean(document.querySelector('#routeSketch svg, #routeSketch .noSketch'))`, 10000)
    await sleep(300)
    const algoCheck = await cdp.eval(`(() => {
      const svg = document.querySelector('#routeSketch svg.planDiagram');
      const items = document.querySelectorAll('#libList .assetItem').length;
      const ticks = [...document.querySelectorAll('#routeSketch svg text')].map(t => t.textContent);
      return { hasSvg: Boolean(svg), items, tickCount: ticks.length, sampleTicks: ticks.slice(0, 6) };
    })()`)
    record('Frontend', '巡航算法分析图表渲染', algoCheck.hasSvg ? 'PASS' : 'FAIL',
      `算法条目=${algoCheck.items}, 坐标刻度数=${algoCheck.tickCount}`, algoCheck)

    for (const [key,entry,mode] of [['fleet','plan','online'],['astar','astar','route'],['dijkstra','dijkstra','route']]) {
      await cdp.eval(`document.querySelector('[data-local="${key}"]')?.click()`)
      const ok=await waitFor(cdp,`document.querySelector('#plannerEntry')?.selectedOptions[0]?.textContent==='${entry}' && document.querySelector('#plannerMode')?.value==='${mode}' && !document.querySelector('#registerEntry')?.disabled`,5000)
      record('Frontend', '本地示例静态检查 · '+key, ok?'PASS':'FAIL', '期望入口 '+entry+' · '+ mode)
    }

    // 点击进入「地形磁体」
    await cdp.eval(`document.querySelector('.assetBread [data-kind="0"]')?.click()`)
    await waitFor(cdp, `Boolean(document.querySelector('#libField canvas, #libField .fieldError'))`, 15000)
    await sleep(300)
    const terrainCheck = await cdp.eval(`(() => {
      const fieldCanvas = document.querySelector('#libField canvas');
      const right = document.querySelector('.assetRight');
      const fieldTop = fieldCanvas ? fieldCanvas.getBoundingClientRect().top - right.getBoundingClientRect().top : -1;
      return { hasFieldCanvas: Boolean(fieldCanvas), fieldTopPx: Math.round(fieldTop), rightHeight: Math.round(right?.clientHeight || 0) };
    })()`)
    record('Frontend', '地形磁体三维与磁场正演首屏可见性',
      terrainCheck.hasFieldCanvas ? (terrainCheck.fieldTopPx < terrainCheck.rightHeight ? 'PASS' : 'WARN') : 'FAIL',
      `磁场画布距右栏顶部 ${terrainCheck.fieldTopPx}px (右栏可视高 ${terrainCheck.rightHeight}px)`, terrainCheck)

    if(args.includes('--evidence')){
      for(const id of ['fa7000000008','201ea8032811','4cbf22aa2936','000000000001','55f99a700fc9','d16fe3a7af6e']){
        const sel='[data-resource="asset_'+id+'"]'
        await cdp.eval(`(()=>{
          if(!document.querySelector('${sel}'))document.querySelector('#showVariants[aria-expanded=false]')?.click()
          document.querySelector('${sel}')?.click()
        })()`)
        const selected=await waitFor(cdp,`document.querySelector('${sel}')?.getAttribute('aria-pressed')==='true'&&!!document.querySelector('#comparePhoto')&&!document.querySelector('.inspectBox.loadingPreview')`,24000)
        if(!selected){record('Frontend','航片入口 '+id,'FAIL',await cdp.eval('document.querySelector("#libMsg")?.textContent'));continue}
        if(['201ea8032811','d16fe3a7af6e'].includes(id))await capture('site-'+id)
        await cdp.eval(`document.querySelector('#comparePhoto').click()`)
        const ok=await waitFor(cdp,`document.querySelector('.sitePhoto img')?.naturalWidth>400&&document.querySelector('.photoMap').clientWidth>90&&Math.abs(document.querySelector('.photoMap img').getBoundingClientRect().top-document.querySelector('.photoMap').getBoundingClientRect().top)<1`,4500)
        const hill=['201ea8032811','4cbf22aa2936'].includes(id)
        await capture('photo-'+id)
        const pin=await cdp.eval(`(()=>{
          const btns=document.querySelectorAll('.photoControls button')
          if(btns.length!==4)return false
          btns[1].click()
          const a=document.querySelector('.sitePhoto p').textContent.includes('391')
          btns[2].click()
          const b=document.querySelector('.sitePhoto p').textContent.includes('402')
          document.querySelector('.photoMap button:last-child').click()
          return a&&b&&document.querySelector('.sitePhoto p').textContent.includes('16.10')
        })()`)
        if(hill)await capture('detail-'+id)
        const returned=await cdp.eval(`(()=>{
          document.querySelector('[data-return]')?.click()
          return !document.querySelector('.sitePhoto')&&!document.querySelector('#inspectCanvas').inert
        })()`)
        if(id==='201ea8032811'){
          await cdp.eval(`document.querySelector('#compareCloud')?.click()`)
          const switched=await waitFor(cdp,`document.querySelector('[data-resource="asset_4cbf22aa2936"]')?.getAttribute('aria-pressed')==='true'&&!!document.querySelector('#comparePhoto')&&!document.querySelector('.inspectBox.loadingPreview')`,18000)
          record('Frontend','山坡切换同区分类点云',switched?'PASS':'FAIL','从双层高程打开相同地块')
        }
        record('Frontend','航片核查与返回三维 '+id,ok&&returned&&hill===pin?'PASS':'FAIL','航片 '+ok+'，山坡三处标注 '+pin+'，可返回 '+returned)
      }
    }
    // 点击进入「无人机导入」并检查起点高程精度
    await cdp.eval(`document.querySelector('.assetBread [data-kind="1"]')?.click()`)
    await waitFor(cdp, `Boolean(document.getElementById('pos2'))`, 10000)
    await sleep(300)
    const droneCheck = await cdp.eval(`(() => {
      const pos2 = document.getElementById('pos2')?.value || '';
      const frac = (pos2.split('.')[1] || '').length;
      return { pos2, decimals: frac };
    })()`)
    record('Frontend', '无人机表单数值精度规范', droneCheck.decimals <= 4 ? 'PASS' : 'WARN',
      `起点高程显示="${droneCheck.pos2}" (${droneCheck.decimals}位小数)`, droneCheck)

    // 6. 测试 Escape 键关闭弹窗
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 })
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 })
    await sleep(250)
    const escClosed = await cdp.eval(`!document.getElementById('dialog')?.open`)
    if (!escClosed) await cdp.eval(`document.getElementById('dialog')?.close()`)
    record('Frontend', 'Escape 键关闭模态对话框', escClosed ? 'PASS' : 'FAIL',
      escClosed ? '按 Esc 正常关闭' : '按 Esc 未能关闭对话框')

    // 7. 测试「实验记录」弹窗中英文状态一致性
    await cdp.eval(`document.getElementById('logs')?.click()`)
    await waitFor(cdp, `Boolean(document.querySelector('#records .log, #records p'))`, 8000)
    await sleep(300)
    const recCheck = await cdp.eval(`(() => {
      const text = document.getElementById('records')?.innerText || '';
      const rawEn = (text.match(/\\b(INTERRUPTED|PAUSED|RUNNING|QUEUED|STOPPED|FAILED|COMPLETED|TIME_LIMIT)\\b/g) || []);
      return { count: document.querySelectorAll('#records .log').length, rawEnglishStates: [...new Set(rawEn)] };
    })()`)
    await cdp.eval(`document.getElementById('dialog')?.close()`)
    record('Frontend', '实验记录中文化状态一致性', recCheck.rawEnglishStates.length === 0 && recCheck.count>0 ? 'PASS' : 'WARN',
      recCheck.count===0 ? '没有记录，无法验证翻译' : recCheck.rawEnglishStates.length ? `存在未翻译的英文状态: ${recCheck.rawEnglishStates.join(', ')}` : `共 ${recCheck.count} 条记录，状态均已中文化`, recCheck)

    // 8. 重复切换 Tab 压力测试 (20 轮)，检测 DOM 节点泄漏与卡顿
    const domBefore = await cdp.eval(`document.getElementsByTagName('*').length`)
    const tSwitch0 = performance.now()
    for (let i = 0; i < 20; i++) {
      const k = tabs[i % tabs.length]
      await cdp.eval(`document.querySelector('[data-page="${k}"]')?.click()`)
      await sleep(40)
    }
    const switchMs = Math.round(performance.now() - tSwitch0)
    const domAfter = await cdp.eval(`document.getElementsByTagName('*').length`)
    record('Frontend', '高频切换面板稳定性 (20次连续切换)', Math.abs(domAfter - domBefore) < 200 ? 'PASS' : 'WARN',
      `耗时 ${switchMs} ms, DOM 节点数 ${domBefore} -> ${domAfter}`, { switchMs, domBefore, domAfter })

    // 9. 多分辨率响应式布局测试 (1440 / 1024 / 768)
    for (const [w, h] of [[1024, 768], [768, 1024]]) {
      await cdp.send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: w < 800 })
      await sleep(250)
      const ov = await cdp.eval(`({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth })`)
      record('Frontend', `响应式视口无横向溢出 (${w}×${h})`, ov.sw <= ov.cw + 2 ? 'PASS' : 'FAIL',
        `scrollWidth=${ov.sw}, clientWidth=${ov.cw}`, ov)
    }
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false })

    // Verify the in-place demo invoked from an existing experiment. No flight command is sent.
    const beforeDemo=await cdp.eval(`(()=>{
      const draft=localStorage.getItem('aeromag.bench.v10')
      document.getElementById('quickMode').click()
      return draft
    })()`)
    const attached=await waitFor(cdp,`(()=>{
      const f=document.getElementById('otherMode')
      return !!f?.dataset.ready&&!f.hidden&&!!f.contentDocument.querySelector('#customMode')&&
       f.contentDocument.body.dataset.workbench==='quick'
    })()`,30000)
    const returned=attached&&await cdp.eval(`(()=>{
      const f=document.getElementById('otherMode'),d=f.contentDocument
      const original=d.location.search
      d.getElementById('experiments').click()
      d.getElementById('returnBench').click()
      const home=()=>f.hidden&&location.search==='?bench=1'&&!document.querySelector('header').inert
      const menu=home()
      document.getElementById('quickMode').click()
      const same=!f.hidden&&f.contentDocument===d&&original===location.search
      d.getElementById('customMode').click()
      return {menu,same,home:home(),draft:localStorage.getItem('aeromag.bench.v10')}
    })()`)
    const sameDraft=returned&&returned.draft===beforeDemo
    record('Frontend','主台往返示例两次并保留草稿',returned?.home&&returned.menu&&returned.same&&sameDraft?'PASS':'FAIL',
      '菜单返回 '+!!returned?.menu+'，原记录 '+!!returned?.same+'，按钮返回 '+!!returned?.home+'，草稿一致 '+!!sameDraft)

    // 10. 示例演示模式 (?quick=1) 检查
    await cdp.send('Page.navigate', { url: `${BASE_URL}/?quick=1` })
    const quickLoaded = await waitFor(cdp, `Boolean(document.getElementById('load')?.hidden && document.getElementById('field'))`, 25000)
    record('Frontend', '示例演示模式 (?quick=1) 加载', quickLoaded ? 'PASS' : 'FAIL',
      quickLoaded ? '正常载入三维露头与 2D 磁图' : '加载超时')

    if(quickLoaded){
      if(await cdp.eval(`document.querySelector('#state')?.textContent.includes('已暂停')`)){
        const paused=await cdp.eval(`(()=>{
          const note=document.getElementById('queueNote')
          document.getElementById('fresh').click()
          return !!note&&!note.hidden&&note.textContent.includes('让出')&&!note.textContent.includes('等待继续')
        })()`)
        const canDraft=await waitFor(cdp,`!!document.querySelector('#dialog[open] #presetNew')`,4500)
        await cdp.eval(`document.getElementById('dialog').close()`)
        record('Frontend','暂停已让出计算名额，可新建实验',paused&&canDraft?'PASS':'FAIL','暂停提示 '+paused+'，可新建 '+canDraft)
      }
      record('Frontend','示例实验菜单与主台一致',await checkMenu()?'PASS':'FAIL')
      const navigation=[]
      for(const width of [990,768,390]){
        await cdp.send('Emulation.setDeviceMetricsOverride',{width,height:880,deviceScaleFactor:1,mobile:false})
        const visible=await cdp.eval(`(()=>{
         const element=document.getElementById('customMode'), rect=element.getBoundingClientRect()
         return rect.width>0&&rect.x>=0&&rect.right<=innerWidth&&element.textContent.includes('返回主实验台')&&
          element.contains(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2))&&document.querySelector('header').scrollWidth<=innerWidth+1
        })()`)
        if(visible)navigation.push(width)
        if(width===990||width===390)await capture('demo-'+width)
      }
      record('Frontend','示例返回按钮在三个窗口宽度下可见',navigation.length===3?'PASS':'FAIL','可用宽度 '+navigation.join('、'))
      await cdp.send('Emulation.setDeviceMetricsOverride',{width:990,height:880,deviceScaleFactor:1,mobile:false})
      await cdp.eval("document.getElementById('customMode').click()")
      const back=await waitFor(cdp,`Boolean(document.getElementById('otherMode')?.contentDocument?.querySelector('#benchCanvas[data-scene-ready=true]')&&document.getElementById('otherMode').dataset.ready&&location.search==='?bench=1')`,25000)
      if(back)await capture('returned')
      const again=back&&await cdp.eval(`(()=>{
        const f=document.getElementById('otherMode')
        f.contentDocument.getElementById('quickMode').click()
        return f.hidden && new URLSearchParams(location.search).has('bench')===false
      })()`)
      record('Frontend','从独立示例打开主台再返回原示例',again?'PASS':'FAIL','主台就绪 '+back+'，返回 '+again)
    }
    await cdp.send('Page.navigate', { url: `${BASE_URL}/validation/r21.html` })
    const chart = await waitFor(cdp, `Boolean(document.querySelector('#trails polyline'))`, 10000)
    const pairCheck = chart && await cdp.eval(`(async()=>{
      const report=await fetch('/validation/r21-pair.json').then(r=>r.json())
      const [first,second]=report.runs, get=id=>document.getElementById(id)
      const diff=first.tracks[0].findIndex((p,i)=>p[1]!==second.tracks[0][i][1])
      get('two').click()
      const same=get('position').textContent.includes('重合') && first.tracks[1].every((p,i)=>p[1]===second.tracks[1][i][1])
      get('jump').click()
      const selected=Number(get('cursor').value)
      return {diff,selected,same,valid:diff>0&&diff===selected&&same&&first.leader>second.leader&&get('one').getAttribute('aria-pressed')==='true'}
    })()`)
    record('Frontend','双机对照回放与分歧点',pairCheck?.valid?'PASS':'FAIL',
      pairCheck?'1 号机首次分开在第 '+pairCheck.diff+' 步，跳转到第 '+pairCheck.selected+' 步，2 号机重合='+pairCheck.same:'归档加载失败', pairCheck)

    const redirects=[]
    for(const retired of ['editor.html?tool=flight','atlas.html?view=fleet','terrain.html?scene=valley']){
      await cdp.send('Page.navigate',{url:BASE_URL+'/'+retired})
      const ok=await waitFor(cdp,`location.pathname==='/'&&location.search==='?bench=1'&&!!document.querySelector('#benchCanvas[data-scene-ready=true]')`,16000)
      if(ok)redirects.push(retired)
    }
    record('Frontend','三个旧网址返回主实验台',redirects.length===3?'PASS':'FAIL',redirects.join('、'))

    // 11. 汇总控制台与网络错误
    record('Frontend', '零控制台/未捕获 JS 异常', consoleErrors.length === 0 ? 'PASS' : 'FAIL',
      consoleErrors.length ? `${consoleErrors.length} 条错误: ${consoleErrors.slice(0, 3).join(' | ')}` : '0 错误', { consoleErrors })
    record('Frontend', '零 HTTP 4xx/5xx 失败请求', failedReqs.length === 0 ? 'PASS' : 'FAIL',
      failedReqs.length ? `${failedReqs.length} 个失败请求` : `0 失败 (另有 ${abortedReqs.length} 个切换中止请求)`, { failedReqs, abortedReqs })
  } catch (e) {
    record('Frontend', '浏览器 E2E 测试执行', 'FAIL', e.message)
  } finally {
    cdp?.close()
    try { proc.kill() } catch {}
    await sleep(300)
    try { fs.rmSync(userDataDir, { recursive: true, force: true }) } catch {}
  }
}

// ============================================================================
// PART B: 接口契约、边界泛化性、安全健壮性与高并发压力测试
// ============================================================================
async function runApiAndStressTests() {
  // 1. 基础引导接口获取
  const benchRes = await timedFetch(`${BASE_URL}/api/bench`)
  if (!benchRes.ok || !benchRes.json) {
    record('API', 'GET /api/bench 连通性', 'FAIL', `HTTP ${benchRes.status} ${benchRes.error || ''}`)
    return
  }
  const boot = benchRes.json
  record('API', 'GET /api/bench 连通性', 'PASS',
    `build=${boot.build}, 资产数=${boot.assets?.length || 0}, 响应 ${benchRes.ms.toFixed(1)} ms`)

  const terrainAsset = boot.assets.find(a => a.kind === 'terrain' && !a.deleted_at)
  const vehicleAsset = boot.assets.find(a => a.kind === 'vehicle' && !a.deleted_at)

  const makeDraft = (overrides = {}) => ({
    workbench: 10,
    experiment_name: 'QA 边界测试',
    terrain_asset: terrainAsset?.id,
    vehicle_asset: vehicleAsset?.id,
    planner: 'fixed_lawnmower',
    backend: 'kinematic',
    aircraft_count: 1,
    survey_lines: 7,
    field_refine: 1,
    field_coupling: 'linear',
    earth_field: { intensity_nt: 47000, inclination_deg: 62, declination_deg: 2, gradient_enu_nt_per_km: [0, 0, 0] },
    geology: boot.geology.layers,
    ore_bodies: [],
    drone: { tracking_speed_mps: 2, terrain_tracking_clearance_m: 20, initial_position_enu_m: [0, 0, 120] },
    ...overrides,
  })

  // 2. 接口错误码与路径泄露检测 (安全与接口契约)
  const missingScene = await timedFetch(`${BASE_URL}/api/scene/scene_000000000000`)
  const leaksPath = /[A-Za-z]:\\|\\user_workspace\\|\/user_workspace\//.test(missingScene.text)
  record('Contract', '不存在资源的 HTTP 状态码与路径信息保护',
    missingScene.status === 404 && !leaksPath ? 'PASS' : 'FAIL',
    `GET /api/scene/scene_000000000000 返回 HTTP ${missingScene.status} (期望 404), 泄露本机绝对路径=${leaksPath}`,
    { status: missingScene.status, bodyPreview: missingScene.text.slice(0, 160) })

  const badJson = await timedFetch(`${BASE_URL}/api/validate`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{invalid json',
  })
  record('Contract', '畸形 JSON 请求容错', badJson.status === 400 ? 'PASS' : 'FAIL',
    `返回 HTTP ${badJson.status}`)

  const traversal = await timedFetch(`${BASE_URL}/uploads/../../server.py`)
  record('Contract', '路径穿越防护 (/uploads/../../server.py)',
    traversal.status >= 400 && !traversal.text.includes('WorkbenchServer') ? 'PASS' : 'FAIL',
    `返回 HTTP ${traversal.status}`)

  const corsCheck = await timedFetch(`${BASE_URL}/api/validate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Origin: 'https://evil.example.com' },
    body: '{}',
  })
  record('Contract', '跨源 Origin 拒绝保护', corsCheck.status === 403 ? 'PASS' : 'FAIL',
    `异源 POST 返回 HTTP ${corsCheck.status} (期望 403)`)

  // 3. 检测 /api/upload 失败时是否泄漏孤儿文件到磁盘
  const workspace = path.resolve(ROOT, arg('--workspace','user_workspace'))
  const assetsDir = path.join(workspace, 'assets')
  const correctWorkspace = fs.existsSync(assetsDir) && createHash('sha256')
    .update(fs.realpathSync(workspace).toLowerCase()).digest('hex') === boot.workspace_id
  const beforeFiles = new Set(fs.existsSync(assetsDir) ? fs.readdirSync(assetsDir) : [])
  const badUpload = await timedFetch(`${BASE_URL}/api/upload`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      name: 'qa_broken.py',
      kind: 'adapter_code',
      data: Buffer.from('def broken_syntax(:\n  pass\n').toString('base64'),
    }),
  })
  const afterFiles = fs.existsSync(assetsDir) ? fs.readdirSync(assetsDir) : []
  const leakedFiles = afterFiles.filter(f => !beforeFiles.has(f))
  // Never delete a file that may have been added by another user or concurrent request.
  record('Contract', '失败上传零孤儿文件泄漏 (/api/upload)',
    badUpload.status === 422 && correctWorkspace && leakedFiles.length === 0 ? 'PASS' : 'FAIL',
    !correctWorkspace ? '未匹配本地目录，请用 --workspace 指定工作区' : leakedFiles.length
      ? `校验失败 (HTTP ${badUpload.status}) 但仍在 assets/ 残留 ${leakedFiles.length} 个新增文件: ${leakedFiles.join(', ')} (未删除，需核对归属)`
      : `校验失败返回 HTTP ${badUpload.status} 且无文件残留`)

  // 4. 实验泛化性与物理边界测试 (/api/validate)
  const boundaryCases = [
    { name: '0 矿体纯围岩验证', draft: makeDraft({ ore_bodies: [] }), expectOk: true },
    { name: '51 矿体超限拦截', draft: makeDraft({ ore_bodies: Array.from({ length: 51 }, () => ({ shape: 'ellipsoid', center_enu_m: [0, 0, -30], dimensions_m: [5, 5, 5], susceptibility_si: 0.1 })) }), expectOk: false },
    { name: '矿体埋深不足 0.5m 拦截', draft: makeDraft({ ore_bodies: [{ shape: 'ellipsoid', center_enu_m: [0, 0, 999], dimensions_m: [5, 5, 5], susceptibility_si: 0.1 }] }), expectOk: false },
    { name: 'NaN / 非法数值类型拦截', draft: makeDraft({ drone: { tracking_speed_mps: 'abc', terrain_tracking_clearance_m: 20, initial_position_enu_m: [0, 0, 120] } }), expectOk: false },
    { name: '速度超上限 (12 m/s) 拦截', draft: makeDraft({ drone: { tracking_speed_mps: 12, terrain_tracking_clearance_m: 20, initial_position_enu_m: [0, 0, 120] } }), expectOk: false },
    { name: '多机 (3架) + 非割草算法 (sgp_aipp) 泛化性检测', draft: makeDraft({ aircraft_count: 3, planner: 'sgp_aipp' }), expectOk: false, note: 'SGP-AIPP 仍限单机，多机在线接入另测 PythonPlanner/v2' },
    { name: '8 机编队极限配置验证', draft: makeDraft({ aircraft_count: 8, survey_lines: 16, planner: 'fixed_lawnmower', backend: 'kinematic' }), expectOk: true },
    { name: '9 机超编队上限拦截', draft: makeDraft({ aircraft_count: 9, survey_lines: 18, planner: 'fixed_lawnmower', backend: 'kinematic' }), expectOk: false },
    { name: '200 条极限测线验证', draft: makeDraft({ survey_lines: 200 }), expectOk: true },
    { name: '自定义多边形矿体 (65顶点超限拦截)', draft: makeDraft({ ore_bodies: [{ shape: 'polygon', outline_xy: Array.from({ length: 65 }, (_, i) => [0.4 * Math.cos(i * 0.09), 0.4 * Math.sin(i * 0.09)]), center_enu_m: [0, 0, -40], dimensions_m: [20, 20, 10], susceptibility_si: 0.1 }] }), expectOk: false },
  ]
  for (const tc of boundaryCases) {
    const r = await timedFetch(`${BASE_URL}/api/validate`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(tc.draft),
    })
    const matched = tc.expectOk ? r.ok && r.json?.valid === true : r.status===422 && r.json?.error_code==='INVALID_INPUT'
    record('Generalization', tc.name, matched ? 'PASS' : 'FAIL',
      `HTTP ${r.status} (${r.ms.toFixed(0)}ms)${r.json?.error ? ' · ' + r.json.error : ''}${tc.note ? ' [' + tc.note + ']' : ''}`)
  }

  // 5. GitHub 在线搜索接口延迟/阻塞检测
  const ghRes = await timedFetch(`${BASE_URL}/api/v2/library/search`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: 'A*' }),
  }, 15000)
  record('Network', 'GitHub 算法搜索响应时效',
    ghRes.ok && ['cache','github'].includes(ghRes.json?.source) && ghRes.ms < 4000 ? 'PASS' : 'WARN',
    `HTTP ${ghRes.status} · ${ghRes.json?.source || '无结果'} · ${ghRes.json?.warning || ''} 耗时 ${ghRes.ms.toFixed(0)} ms${ghRes.json?.error ? ' · ' + ghRes.json.error : ghRes.error ? ' · ' + ghRes.error : ''}`,
    { ms: Math.round(ghRes.ms), status: ghRes.status })

  // 6. 高并发压力测试 (Concurrency Stress Test)
  const stressEndpoints = [
    { name: `并发 ${STRESS_CONCURRENCY} 路 GET /api/bench`, fn: () => timedFetch(`${BASE_URL}/api/bench`) },
    { name: `并发 ${STRESS_CONCURRENCY} 路 GET /api/v2/runs`, fn: () => timedFetch(`${BASE_URL}/api/v2/runs`) },
    { name: `并发 ${Math.min(20, STRESS_CONCURRENCY)} 路 POST /api/validate`, count: Math.min(20, STRESS_CONCURRENCY), fn: () => timedFetch(`${BASE_URL}/api/validate`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(makeDraft()),
    }) },
    { name: `并发 ${Math.min(16, STRESS_CONCURRENCY)} 路 POST /api/forward/key`, count: Math.min(16, STRESS_CONCURRENCY), fn: () => timedFetch(`${BASE_URL}/api/forward/key`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(makeDraft()),
    }) },
  ]

  for (const ep of stressEndpoints) {
    const n = ep.count || STRESS_CONCURRENCY
    const t0 = performance.now()
    const results = await Promise.all(Array.from({ length: n }, () => ep.fn()))
    const totalMs = Math.round(performance.now() - t0)
    const okCount = results.filter(r => r.ok).length
    const latencies = results.map(r => r.ms)
    const p50 = percentile(latencies, 50), p95 = percentile(latencies, 95), p99 = percentile(latencies, 99)
    const maxMs = Number(Math.max(...latencies).toFixed(1))
    const errSamples = [...new Set(results.filter(r => !r.ok).map(r => r.error || r.json?.error || `HTTP ${r.status}`))].slice(0, 3)
    const status = okCount !== n ? 'FAIL' : ep.name.endsWith('/api/bench') ? (p95 < 300 ? 'PASS' : 'FAIL') : (p95 > 3000 ? 'WARN' : 'PASS')
    record('Stress', ep.name, status,
      `成功 ${okCount}/${n} | 总耗时 ${totalMs}ms | P50=${p50}ms P95=${p95}ms MAX=${maxMs}ms${errSamples.length ? ' | 错误: ' + errSamples.join('; ') : ''}`,
      { n, okCount, totalMs, p50, p95, p99, maxMs, errSamples })
  }
}

async function main() {
  console.log(`\n=============================================================`)
  console.log(`  磁航仿真工作台 · 全栈前端实测与压力测评套件`)
  console.log(`  目标地址: ${BASE_URL} | 并发强度: ${STRESS_CONCURRENCY}`)
  console.log(`=============================================================\n`)

  await runFrontendTests()
  if(!args.includes('--scenery-only')&&!args.includes('--navigation'))await runApiAndStressTests()

  const summary = {
    url: BASE_URL,
    timestamp: new Date().toISOString(),
    total: findings.length,
    pass: findings.filter(f => f.status === 'PASS').length,
    warn: findings.filter(f => f.status === 'WARN').length,
    fail: findings.filter(f => f.status === 'FAIL').length,
    findings,
  }

  fs.writeFileSync(`${OUT_PREFIX}.json`, JSON.stringify(summary, null, 2), 'utf-8')
  const md = [
    `# 磁航仿真工作台 · 测评与压力测试报告`,
    ``,
    `- 测试目标: \`${BASE_URL}\``,
    `- 测试时间: ${summary.timestamp}`,
    `- 总计: **${summary.total}** 项 | 通过: **${summary.pass}** | 警告: **${summary.warn}** | 失败: **${summary.fail}**`,
    ``,
    '每一行检查一种操作。首行从左到右为所属模块、实际操作、是否通过和本机耗时。网络项单列外部可用性，缓存命中不证明网络畅通。',
    '把这一组的数从小到大排好，P50 和 P95 分别取约 50%、95% 位置的耗时，代表居中和偏慢的请求。30 路时取第 15 和第 29 个。MAX 是最慢一次，单位 ms 为毫秒。每组总耗时从并发发起计至最后一项完成。',
    '',
    `| 类别 | 测试项 | 状态 | 详情 |`,
    `|---|---|---|---|`,
    ...findings.map(f => `| ${f.suite} | ${f.name} | ${f.status} | ${f.detail.replace(/\|/g, '\\|')} |`),
  ].join('\n')
  fs.writeFileSync(`${OUT_PREFIX}.md`, md, 'utf-8')

  console.log(`\n-------------------------------------------------------------`)
  console.log(`  完成! PASS=${summary.pass}  WARN=${summary.warn}  FAIL=${summary.fail}`)
  console.log(`  报告已保存: ${OUT_PREFIX}.md & .json`)
  console.log(`-------------------------------------------------------------\n`)
  process.exit(summary.fail > 0 ? 1 : 0)
}

main()

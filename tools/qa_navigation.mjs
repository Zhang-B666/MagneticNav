// node tools/qa_suite.mjs --navigation --views --site b27caf2a9846 --out output/playwright/r26/hill
// This runs inside qa_suite's isolated temporary browser profile. No flight is started.
export async function verifyNavigation({cdp,record,waitFor,capture,site}){
 const check=(name,ok,detail='')=>record('Navigation',name,ok?'PASS':'FAIL',detail)
 if(!/^[a-f0-9]{12}$/.test(site))throw Error('测区编号无效')
 const run=expr=>cdp.eval(expr)
 const click=selector=>run(`document.querySelector(${JSON.stringify(selector)}).click()`)
 const until=async expr=>{if(!await waitFor(cdp,expr,35000))throw Error('等待失败 '+expr)}
 const settle=()=>run('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(1))))')
 const shot=async name=>{await settle();await capture(name)}
 const resize=(width,height)=>cdp.send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false})
 const mouse=(type,x,y,extra={})=>cdp.send('Input.dispatchMouseEvent',{type,x,y,...extra})
 const drag=async (x,y,x2,y2,right=false)=>{
  const button=right?'right':'left',buttons=right?2:1
  await mouse('mousePressed',x,y,{button,buttons,clickCount:1})
  await mouse('mouseMoved',x2,y2,{button,buttons})
  await mouse('mouseReleased',x2,y2,{button,clickCount:1})
  await settle()
 }
 const wheel=async (x,y,deltaY,n=1)=>{
  for(let i=0;i<n;i++)await mouse('mouseWheel',x,y,{deltaX:0,deltaY})
  await settle()
 }
 if(process.argv.includes('--presentation')){
  const key='aeromag.bench.v10'
  // Start from the throwaway profile's blank draft, align its demo ore with
  // the test map. Never modify an existing user experiment or launch a flight.
  await run(`(async()=>{
   const {resources,prepareScene,resource,grid,alignment}=await import('/mission/resources.js')
   const d=JSON.parse(localStorage.getItem('${key}'))
   Object.assign(d,{planner:'fc_ipp_concurrent',backend:'webots',terrain_asset:'asset_${site}',vehicle_asset:'asset_34918c90de85',experiment_name:'111'})
   d.drone={...d.drone,terrain_tracking_clearance_m:35}
   const terrain=resource((await resources()).assets,d.terrain_asset)
   await prepareScene(terrain,d)
   alignment(d,grid(terrain),true)
   localStorage.setItem('${key}',JSON.stringify(d))
   window.reloadPending=true
   location.reload()
  })()`)
  await until("!window.reloadPending && document.querySelector('#sectionRead .sectionPlot')&&document.querySelector('#benchCanvas').dataset.region!=='loading'&&document.querySelector('#benchCanvas').dataset.scenery!=='loading'")
  await run("document.fonts.ready.then(()=>true)")
  await until("document.querySelector('#fieldStatus .fieldState:not(.is-busy)')")
  check('正演可用',await run("!!document.querySelector('#fieldStatus .is-ready')"))
  check('机型缩略图',await run("document.querySelector('#portrait canvas')?.width>300"))
  await resize(989,889); await shot('compact')
  await drag(340,344,367,446,true);await shot('tilt')
  await resize(1440,900);await shot('wide')
  const before=await run("localStorage.getItem('aeromag.bench.v10')")
  const sample=await run(`(()=>{const rect=document.querySelector('.sectionPlot').getBoundingClientRect();return [rect.left+.68*rect.width,rect.top+.4*rect.height]})()`)
  await mouse('mouseMoved',...sample);await settle()
  check('悬停读取剖面高程',await run("!!document.querySelector('.sampleLine[visibility=visible]')"))
  await shot('profile')
  check('键盘检查剖面左右边界',await run(`(()=>{
    const el=document.querySelector('.profileRead')
    el.focus()
    for(const [key,value] of [['Home','aria-valuemin'],['End','aria-valuemax']]){
     el.dispatchEvent(new KeyboardEvent('keydown',{key}))
     if(el.getAttribute('aria-valuenow')!==el.getAttribute(value))return false
    }
    el.blur()
    return el.querySelector('.profileValue').hidden
  })()`))
  await mouse('mouseMoved',300,150)
  await click('.extraFlight summary')
  check('飞行参数展开',await run("document.querySelector('.extraFlight').open"))
  await click('.extraFlight summary')
  await click('#layers');await shot('layers');await click('#layers')
  for(const id of ['experiments','fresh','logs','more','start']){
   await click('#'+id)
   await until("!!document.querySelector('#dialog[open] #content>*')")
   if(id==='logs')await until("!document.querySelector('#records').textContent.includes('正在核对')")
   if(id==='start')check('开始前显示模型确认，未启动飞行',await run("!!document.querySelector('#launch')"))
   await shot(id);await click('#close')
  }
  check('只读操作没有改动草稿',before===await run("localStorage.getItem('aeromag.bench.v10')"))
  const checkPanes=async name=>{
   for(const tab of ['monitor','measured','ore','task']){
    await click('[data-page='+tab+']');await shot(name+tab)
    const size=await run('document.querySelector("#benchPanel").scrollWidth - document.querySelector("#benchPanel").clientWidth')
    check(name+' '+tab+' 面板可用宽度',size<2,size+'px')
   }
   await click('[data-page=monitor]')
  }
  await checkPanes('full')
  await resize(390,820);await shot('phone')
  await click('#toggleSide');await checkPanes('mobile')
  await click('#toggleSide')
  for(const w of [320,360,390,768,830,989,1024,1240,1440]){
   await resize(w,840);await settle()
   const overflow=await run(`['header','#controls','#cameraDock','#drawer'].map(id=>{const e=document.querySelector(id);return e.scrollWidth-e.clientWidth})`)
   check('宽度 '+w+' 工作台无溢出',Math.max(...overflow)<=1,JSON.stringify(overflow))
  }
  return
 }
 const listen=()=>run(`(async()=>{
  if(window.readEye)return
  const T=await import('/vendor/three.module.js')
  const render=T.Scene.prototype.onBeforeRender
  T.Scene.prototype.onBeforeRender=function(renderer,scene,camera,...rest){
   const id=renderer.domElement.id
   if(id==='benchCanvas'||id==='inspectCanvas'){
    window.eyeTest=camera
    if(id==='benchCanvas')window.mapTest=scene
   }
   return render.call(this,renderer,scene,camera,...rest)
  }
  window.readEye=()=>{
   const c=window.eyeTest,e=c.matrixWorld.elements
   return {up:e[6],above:e[10],size:c.right-c.left,pos:c.position.toArray(),near:c.near,rotation:c.quaternion.toArray()}
  }
  // Independently raycast the rendered terrain, not the navigation helper,
  // a constant elevation plane, the surrounding tile or decorative vegetation.
  window.pinned=(x,y,save)=>{
   const c=window.eyeTest,r=document.querySelector('#benchCanvas').getBoundingClientRect()
   if(save){
    const ray=new T.Raycaster()
    ray.setFromCamera(new T.Vector2(2*(x-r.left)/r.width-1,1-2*(y-r.top)/r.height),c)
    const land=window.mapTest.getObjectByName('scenic-layer')?.parent.children[0]
    const surfaces=[]
    if(land)land.traverseVisible(obj=>{if(obj.isMesh)surfaces.push(obj)})
    else window.mapTest.traverseVisible(obj=>{
     if(obj.isMesh&&!obj.isInstancedMesh&&obj.geometry.attributes.position.count>1024)surfaces.push(obj)
    })
    window.reference=ray.intersectObjects(surfaces,false)[0]?.point
    if(!window.reference)throw Error('鼠标没有命中可见地形 '+x+','+y)
   }
   const p=window.reference.clone().project(c)
   if(![p.x,p.y,p.z].every(Number.isFinite)||Math.abs(p.z)>1)throw Error('拖动的地形点离开了裁剪范围')
   return Math.hypot((p.x+1)*r.width/2+r.left-x,(1-p.y)*r.height/2+r.top-y)
  }
 })()`)
 const eye=()=>run('readEye()')
 const dragMode=mode=>run(`document.querySelector('#stage [data-drag-mode="${mode}"]')?.getAttribute('aria-pressed')==='true'`)
 const selectMode=mode=>click('#stage [data-drag-mode="'+mode+'"]')
 // Check both intermediate positions and release. The gesture deliberately
 // reverses along one axis to catch stale anchors and accumulated drift.
 const checkPan=async (name,button='left',modifiers=0)=>{
  const [x,y]=await run(`(()=>{const r=document.querySelector('#benchCanvas').getBoundingClientRect()
   return [Math.round(r.left+r.width*.54),Math.round(r.top+r.height*.49)]})()`)
  const start=await eye()
  const buttons=button==='middle'?4:1
  await run(`pinned(${x},${y},true)`)
  await mouse('mousePressed',x,y,{button,buttons,modifiers,clickCount:1})
  const errors=[]
  let u=x,v=y
  for(const [dx,dy] of [[31,-18],[56,24],[39,33]]){
   u=x+dx;v=y+dy
   await mouse('mouseMoved',u,v,{button,buttons,modifiers});await settle()
   errors.push(await run(`pinned(${u},${v},false)`))
  }
  await mouse('mouseReleased',u,v,{button,modifiers,clickCount:1});await settle()
  errors.push(await run(`pinned(${u},${v},false)`))
  const end=await eye()
  const stable=start.rotation.every((val,i)=>Math.abs(val-end.rotation[i])<1e-6)
  check(name,stable&&Math.max(...errors)<1,'三次移动与松手偏移 '+errors.map(n=>n.toFixed(3)).join(' / ')+' 像素，朝向'+(stable?'不变':'改变'))
  return [u,v]
 }
 if(await run("JSON.parse(localStorage.getItem('aeromag.bench.v10')).terrain_asset")!=='asset_'+site){
  await click('#more');await click('.shelves [data-kind="0"]')
  await until("!!document.querySelector('#comparePhoto')&&!document.querySelector('.loadingPreview')")
  const selector='[data-resource="asset_'+site+'"]'
  if(!await run(`!!document.querySelector('${selector}')`))await click('#showVariants')
  await click(selector)
  await until("!document.querySelector('.loadingPreview')&&document.querySelector('#inspectCanvas')?.dataset.sceneReady==='true'")
  // A newly selected map may need the *temporary test draft* realigned.
  if(await run("document.querySelector('#fitBench')?.hidden===false"))await click('#fitBench')
  await until("!!document.querySelector('#applyBench:enabled')&&!document.querySelector('.loadingPreview')&&document.querySelector('#inspectCanvas')?.dataset.sceneReady==='true'")
  await listen()
  await click('#enlarge');await settle();await click('#modelTop')
  const plan=await eye()
  await click('#modelPlus');const near=await eye()
  await click('#modelMinus');const far=await eye()
  check('资源库放大预览的加减按钮',near.pos[2]<plan.pos[2]&&Math.abs(far.pos[2]-plan.pos[2])<.01,'相机高度 '+[plan,near,far].map(e=>e.pos[2].toFixed(3)).join(' → ')+' 米')
  await drag(604,744,616,144,true)
  await wheel(621,423,-120,3)
  check('资源库俯视向上拖动并缩放仍正立',(await eye()).above>.99)
  await shot('library')
  await click('#pickStart')
  await drag(600,400,700,430)
  check('资源预览拖动不会误设起点',await run("document.querySelector('#pickStart').getAttribute('aria-pressed')==='true'"))
  await click('#pickStart')
  await click('#enlarge')
  await click('#applyBench')
  await until(`document.querySelector('#load')?.hidden&&!document.querySelector('dialog[open]')&&JSON.parse(localStorage.getItem('aeromag.bench.v10')).terrain_asset==='asset_${site}'&&document.querySelector('#benchCanvas')?.dataset.sceneReady==='true'`)
 }
 await until("document.querySelector('#sectionRead .sectionPlot')&&document.querySelector('#benchCanvas').dataset.region!=='loading'&&document.querySelector('#benchCanvas').dataset.scenery!=='loading'")
 await listen()
 const draft=await run("localStorage.getItem('aeromag.bench.v10')")
 await click('#reset');await shot('desk')
 const initial=await eye()
 check('初始左键模式为平移',await dragMode('pan')&&!await dragMode('rotate'))
 const [px,py]=await checkPan('俯视左键拖动，抓取的地面点跟随光标')
 await wheel(px,py,-120,2)
 const zoomError=await run(`pinned(${px},${py},false)`)
 check('平移松手后在原抓取点继续滚轮放大',zoomError<1&&(await eye()).size<initial.size,'屏幕偏移 '+zoomError.toFixed(3)+' 像素')
 await click('#reset')
 await drag(530,390,584,491,true)
 const turned=await eye()
 check('平移模式右键临时旋转，松开保留平移模式',turned.up>.1&&turned.above<.999&&await dragMode('pan'),JSON.stringify(turned))
 await checkPan('倾斜且侧转后，左键平移不改变朝向')
 await selectMode('rotate')
 check('可选择左键旋转模式',await dragMode('rotate')&&!await dragMode('pan'))
 await checkPan('旋转模式下 Shift 加左键临时平移','left',8)
 await checkPan('旋转模式下中键临时平移','middle')
 await click('#reset')
 await drag(670,700,670,419)
 const top=await eye()
 check('复现向上拖动 281 像素，航测保持正立',top.above>.99999&&top.up>=-1e-8,JSON.stringify(top))
 await drag(670,190,800,850)
 const tilt=await eye()
 check('大幅下拖且侧转后仍在地表上方',tilt.above>.44&&tilt.up>0,JSON.stringify(tilt))
 await shot('tilt')
 await click('#reset')
 await run('pinned(623,394,true)')
 await wheel(623,394,-120,6)
 const error=await run('pinned(623,394,false)')
 check('滚轮指向点保持原位',error<1,'屏幕偏移 '+error.toFixed(3)+' 像素')
 await shot('zoom')
 await wheel(623,394,-450,7)
 const magnified=await eye()
 await wheel(623,394,120)
 const reverse=await eye()
 check('放大越过原 28 倍上限，反向一格立即缩小',initial.size/magnified.size>28&&reverse.size>magnified.size,'视宽由 '+initial.size.toFixed(2)+' 米到 '+magnified.size.toFixed(2)+' 米，再到 '+reverse.size.toFixed(2)+' 米')
 await wheel(623,394,450,12)
 const wide=await eye()
 await wheel(623,394,-120)
 check('缩小至原视宽四倍以上并可立即反向',wide.size>4*initial.size&&(await eye()).size<wide.size)
 await click('[data-eye=scene]');await shot('scene')
 check('航测切换至三维后仍保留旋转模式',await dragMode('rotate'))
 await selectMode('pan')
 check('可从旋转切回平移',await dragMode('pan')&&!await dragMode('rotate'))
 const [sx,sy]=await checkPan('三维透视下，左键抓住地面平移')
 await wheel(sx,sy,-120,2)
 const shifted=await run(`pinned(${sx},${sy},false)`)
 check('三维拖动后以原抓点为中心缩放',shifted<1,shifted.toFixed(3)+' 像素')
 await click('#options [data-nearby]');await shot('near')
 await checkPan('低空近看下，左键抓住地面平移')
 await click('#options [data-nearby]')
 await drag(545,158,831,780,true)
 await wheel(555,450,-120,7)
 await drag(540,460,700,500)
 const low=await eye()
 check('三维低角度、拉近、平移后视线不朝上',low.above>0&&low.pos.every(Number.isFinite),JSON.stringify(low))
 await shot('low')
 await click('[data-eye=follow]');await wheel(596,431,160,8)
 await drag(528,615,791,177,true)
 await shot('follow')
 await click('#reset');await click('#plus');const plus=await eye();await click('#minus')
 check('按钮放大并复原',plus.size<initial.size&&Math.abs((await eye()).size-initial.size)<1e-6)
 await cdp.send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:2})
 const pinch=(type,dist)=>cdp.send('Input.dispatchTouchEvent',{type,touchPoints:dist?[{x:521-dist,y:440,id:0},{x:521+dist,y:440,id:1}]:[]})
 await run('pinned(521,440,true)')
 await pinch('touchStart',45);await pinch('touchMove',88);await pinch('touchEnd');await settle()
 const midpointError=await run('pinned(521,440,false)')
 check('双指缩放中点不漂移',midpointError<1,midpointError.toFixed(3)+' 像素')
 const scale=initial.size/(await eye()).size
 check('模拟双指分开，地图按间距放大',Math.abs(scale-88/45)<.03,scale.toFixed(2)+' 倍')
 await cdp.send('Emulation.setTouchEmulationEnabled',{enabled:false})
 await click('#reset')
 await mouse('mouseWheel',602,482,{deltaX:0,deltaY:-4,modifiers:2});await settle()
 const trackpad=initial.size/(await eye()).size
 check('触控板小幅捏合事件',trackpad>1&&trackpad<1.1,trackpad.toFixed(3)+' 倍')
 await click('#clean');await drag(673,731,673,90,true)
 check('沉浸视图同样拦截倒挂',(await eye()).above>.9999)
 await click('#exit')
 for(const [w,h] of [[1440,900],[1280,720],[920,680],[390,844]]){
  await resize(w,h)
  if(w<820)await click('#toggleSide')
  await settle()
  const bad=[]
  for(const panel of ['monitor','measured','ore','task']){
   await click('[data-page='+panel+']');await settle()
   const width=await run(`(()=>{const p=document.querySelector('#benchPanel');return [p.scrollWidth,p.clientWidth,document.body.scrollWidth]})()`)
   if(width[0]>width[1]+1||width[1]<1||width[2]>w)bad.push([panel,width])
   if(w===1440||w===390||panel==='monitor')await shot(w+'-'+panel)
  }
  check(w+' 宽度下四个页签无横向溢出',!bad.length,JSON.stringify(bad))
 }
 check('查看与缩放未改写原实验配置',draft===await run("localStorage.getItem('aeromag.bench.v10')"))
 await resize(1440,900)
 await run("const n=document.querySelector('#aircraftCount'); n.value='3'; n.dispatchEvent(new Event('change'))")
 await until("document.querySelector('#trackPlane')?.options?.length===3&&document.querySelector('#load')?.hidden")
 await click('[data-page=monitor]')
 await until("document.querySelectorAll('[data-track]').length===3")
 const p1=await run("document.querySelector('#sectionRead').dataset.position")
 await click('[data-track="2"]')
 const p3=await run("document.querySelector('#sectionRead').dataset.position")
 check('三机切换联动机号、剖面和监测位置',p1!==p3&&await run("document.querySelector('#monitored').textContent.startsWith('03')&&document.querySelector('#trackPlane').value==='2'"))
 await until("document.querySelector('#benchCanvas').dataset.region!=='loading'&&document.querySelector('#benchCanvas').dataset.scenery!=='loading'")
 await shot('fleet')
 await click('#quickMode')
 await until("document.querySelector('#otherMode')?.dataset.ready==='1'")
 const demo="document.querySelector('#otherMode').contentDocument"
 await until(demo+".querySelector('#load')?.hidden")
 await shot('demo')
 check('示例演示同样可以切换平移与旋转',await run(`(()=>{
  const d=${demo}
  const pan=d.querySelector('button[data-drag-mode=pan]'),rotate=d.querySelector('button[data-drag-mode=rotate]')
  if(!pan||!rotate||pan.getAttribute('aria-pressed')!=='true')return false
  rotate.click()
  return rotate.getAttribute('aria-pressed')==='true'&&pan.getAttribute('aria-pressed')==='false'
 })()`))
 await run(demo+".querySelector('#customMode').click()")
 check('返回主台仍保留独立选择',await dragMode('pan'))
}

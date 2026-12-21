// The two renderers still own different editors, clocks and model units.
// Keep one lazy same-origin document for the other mode. Never nest frames
// or tear down a running experiment on a simple round-trip.
const embedded=window!==window.parent&&window.frameElement?.id==='otherMode'
const here=()=>location.pathname+location.search
let primary,frame,wait,returnTo,backFocus
const active=()=>frame&&!frame.hidden

function cover(win,hidden){
 const body=win.document.body
 if(!body)return
 body.toggleAttribute('data-covered',hidden)
 win.dispatchEvent(new win.Event('modevisibility'))
}

function hide(){
 if(!active())return
 cover(frame.contentWindow,true)
 frame.hidden=wait.hidden=true
 for(const el of document.querySelectorAll('[data-mode-inert]')){
  el.inert=false;delete el.dataset.modeInert
 }
 history.replaceState(null,'',returnTo)
 cover(window,false)
 backFocus?.focus()
}

export function initMode(mode){
 primary=mode
 document.body.dataset.workbench=mode
 if(embedded){
  if(window.parent.document.body.dataset.workbench===mode){
   // A resource import or "new experiment" explicitly replaced the draft.
   // Reinitialise the owning document rather than nesting another editor.
   window.parent.location.replace(here())
   return false
  }
  if(window.frameElement.hidden)cover(window,true)
 }else{
  window.addEventListener('returnmode',hide)
  window.addEventListener('modeready',()=>{if(active()){wait.hidden=true;frame.focus()}})
 }
 return true
}

export function modeReady(ready=true){
 if(ready)document.body.removeAttribute('data-booting')
 if(!embedded)return
 window.frameElement.dataset.ready='1'
 window.parent.dispatchEvent(new window.parent.Event('modeready'))
}

export function loadProblem(message){
 const status=document.getElementById('status')
 status.textContent=message
 const actions=document.createElement('div')
 actions.className='actions'
 actions.innerHTML='<button>重新载入</button><button></button>'
 actions.firstChild.onclick=()=>location.reload()
 const other=primary==='bench'?'quick':'bench'
 actions.lastChild.textContent=other==='quick'?'切换到示例演示':'返回主实验台'
 actions.lastChild.onclick=()=>switchMode(other)
 status.after(actions)
 return actions
}

export function modePath(url){
 if(active()){returnTo=url;return}
 history.replaceState(null,'',url)
 if(embedded&&!window.frameElement.hidden)window.parent.history.replaceState(null,'',url)
}

export function switchMode(mode,record){
 document.querySelector('#dialog')?.close()
 if(embedded){
  window.parent.dispatchEvent(new window.parent.Event('returnmode'))
  if(record)window.parent.dispatchEvent(new window.parent.CustomEvent('openquick',{detail:record}))
  return
 }
 returnTo=here()
 backFocus=document.activeElement
 const title=mode==='quick'?'示例演示':'主实验台'
 const target=record?'/?log='+encodeURIComponent(record.id):'/?'+mode+'=1'
 const first=!frame
 if(first){
  frame=document.createElement('iframe')
  frame.id='otherMode';frame.title=title
  wait=document.createElement('div');wait.id='modeWait'
  wait.innerHTML='<span role="status"></span><button>取消切换</button>'
  wait.querySelector('button').onclick=hide
  wait.querySelector('span').textContent='正在载入'+title+'…'
  frame.src=target
  document.body.append(frame,wait)
 }
 for(const el of document.querySelectorAll('body > header,body > main,body > footer,#toggleSide')){
  if(!el.inert){el.dataset.modeInert='';el.inert=true}
 }
 frame.hidden=false
 wait.hidden=!!frame.dataset.ready
 cover(window,true)
 if(!first){
  cover(frame.contentWindow,false)
  if(record){
   if(frame.dataset.ready)frame.contentWindow.dispatchEvent(new frame.contentWindow.CustomEvent('openquick',{detail:record}))
   else frame.src=target
  }
  frame.focus()
 }
 // The loaded document owns the URL. A rejected request must not rename a live run.
 const own=frame.contentWindow.location
 history.replaceState(null,'',!first&&frame.dataset.ready?own.pathname+own.search:target)
}

// Use a single list for the workspace and the stand-alone demo, including archives.
export function experimentMenu(dialog,mode,bench,quick){
 const demo=mode==='quick'
 dialog('仿真实验',`<button class="route" id="returnBench">${demo?'← 返回主实验台':'主实验台 · 任务设置'}<small>选择测区、无人机和航线算法，配置单机或多机实验</small></button>
 <button class="route" id="returnQuick">示例演示<small>在高山露头查看单机或三机固定测线</small></button>
 <a class="route" href="/validation/r21.html" target="_blank" rel="noopener">双机观测共享对照 ↗<small>回放两次试飞，比较丢包前后的航迹</small></a>`)
 for(const [id,open] of [['returnBench',bench],['returnQuick',quick]]){
  document.getElementById(id).onclick=()=>{document.getElementById('dialog').close();open()}
 }
}

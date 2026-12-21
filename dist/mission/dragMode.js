import {icon} from './deskIcons.js'

// Each preview owns its tools. Do not change the workbench mode when the
// resource dialog opens or when a user temporarily holds a different button.
export function bindDragMode(canvas,{initial='pan',visible=true}={}){
 const group=document.createElement('div')
 group.className='dragMode'
 group.setAttribute('role','group')
 group.setAttribute('aria-label','左键拖动方式')
 group.innerHTML=[['pan','平移','左键抓住地图移动，中键或 Shift 加左键随时平移'],
                  ['rotate','旋转','左键旋转视角，右键随时旋转']].map(([mode,label,tip])=>
  `<button type="button" data-drag-mode="${mode}" title="${tip}" aria-label="${label}">${icon(mode)}<span>${label}</span></button>`).join('')
 const nav=canvas.parentElement.querySelector('#inspectNav')
 if(visible)(nav||canvas.parentElement).prepend(group)
 let selected
 function select(mode){
  selected=mode
  if(canvas.id==='gl')canvas.dataset.dragMode=mode
  else canvas.dataset.mouseMode=mode
  for(const el of group.children)el.setAttribute('aria-pressed',String(el.dataset.dragMode===mode))
 }
 for(const el of group.children)el.onclick=()=>select(el.dataset.dragMode)
 select(initial)
 return {
  action(e){
   if(e.button===2)return 'rotate'
   if(e.button===1||e.shiftKey)return 'pan'
   return selected
  },
  destroy(){group.remove()}
 }
}

import {english,generatedName} from './catalog.js'

const key='aeromag.ui.language'
const root=document.documentElement
const fields=['title','placeholder','aria-label','aria-description','aria-valuetext','alt']
const protectedContent='script,style,code:not(#run),pre,textarea,[contenteditable],[translate="no"],am-language'
const original=new WeakMap()
let current
export function sourceText(node){
 return Array.from(node.childNodes,n=>n.nodeType===Node.TEXT_NODE?(original.get(n)?.['#text']?.source??n.data):sourceText(n)).join('')
}
function localize(node,field){
 const text=field==='#text'
 const value=text?node.data:node.getAttribute(field)
 let saved=original.get(node)
 const old=saved?.[field]
 if(current==='en'){
  if(old&&value===old.rendered)return
  if(old)delete saved[field]
  if(!value)return
  const parent=text?node.parentElement:node
  if(parent?.id==='title'&&!generatedName(value))return
  const rendered=english(value)
  if(value===rendered)return
  if(!saved){saved=Object.create(null);original.set(node,saved)}
  saved[field]={source:value,rendered}
  if(text)node.data=rendered
  else node.setAttribute(field,rendered)
 }else if(old){
  if(value===old.rendered){
   if(text)node.data=old.source
   else node.setAttribute(field,old.source)
  }
  delete saved[field]
 }
}
function visit(node){
 if(node.nodeType===Node.TEXT_NODE){localize(node,'#text');return}
 if(node.nodeType!==Node.ELEMENT_NODE||node.matches(protectedContent))return
 for(const attr of fields)if(node.hasAttribute(attr))localize(node,attr)
 for(let child=node.firstChild;child;child=child.nextSibling)visit(child)
}
// In English, follow freshly rendered panels and live telemetry. No periodic
// scan, no replacement of elements, no writes to form values or run state.
const observer=new MutationObserver(records=>{
 for(const change of records){
  const el=change.target.nodeType===Node.TEXT_NODE?change.target.parentElement:change.target
  if(!el?.isConnected||el.closest(protectedContent))continue
  if(change.type==='attributes')localize(el,change.attributeName)
  else if(change.type==='characterData')localize(change.target,'#text')
  else for(const node of change.addedNodes)if(node.isConnected)visit(node)
 }
})
function setLanguage(lang,persist=false){
 const next=lang==='en'?'en':'zh-CN'
 if(current===next)return
 const initialLoad=!current
 current=next
 if(persist){
  try{localStorage.setItem(key,next)}catch{/* Storage may be disabled. */}
 }
 observer.disconnect()
 root.lang=next
 for(const control of document.querySelectorAll('am-language'))control.update()
 if(!initialLoad||next==='en')visit(root)
 if(next==='en')observer.observe(root,{subtree:true,childList:true,characterData:true,attributeFilter:fields})
 window.dispatchEvent(new CustomEvent('aeromaglanguage',{detail:next}))
 // Synchronize the same-origin, live demo even when storage is disabled.
 if(persist){
  const peer=window.frameElement?.id==='otherMode'?parent:document.getElementById('otherMode')?.contentWindow
  if(peer)peer.dispatchEvent(new peer.CustomEvent('aeromagpeerlanguage',{detail:next}))
 }
}
class LanguageSwitch extends HTMLElement{
 connectedCallback(){
  this.setAttribute('role','group')
  this.setAttribute('translate','no')
  this.innerHTML='<button type="button" lang="zh-CN" aria-label="中文" title="中文">中文</button><button type="button" lang="en" aria-label="English" title="English">EN</button>'
  for(const button of this.children)button.onclick=()=>setLanguage(button.lang,true)
  this.update()
 }
 update(){
  this.setAttribute('aria-label',current==='en'?'Language':'界面语言')
  for(const button of this.children)button.setAttribute('aria-pressed',String(button.lang===current))
 }
}
customElements.define('am-language',LanguageSwitch)
let initial
try{initial=localStorage.getItem(key)}catch{}
if(window.frameElement?.id==='otherMode')initial=parent.document.documentElement.lang
setLanguage(initial)
window.addEventListener('storage',e=>{if(e.key===key)setLanguage(e.newValue)})
window.addEventListener('aeromagpeerlanguage',e=>setLanguage(e.detail))
window.addEventListener('pageshow',e=>{
 if(e.persisted)try{setLanguage(localStorage.getItem(key))}catch{}
})

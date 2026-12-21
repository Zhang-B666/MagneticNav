import * as T from 'three'

// MID1 stores colour and topology only. Coordinates always come from the
// overview. Even on vertical or overhanging faces a midpoint stays on its edge.
const limit=48*1024*1024
async function verify(bytes,hash){
 const digest=await crypto.subtle.digest('SHA-256',bytes)
 if(new Uint8Array(digest).some((v,i)=>v!==hash[i]))throw Error('近景采色校验失败')
}
async function detailedMesh(mesh,bytes,signal){
 const base=mesh.geometry,original=base.attributes.position.array,idx=base.index.array
 const [magic,vertices,faces,total,blocks]=new Uint32Array(bytes,0,5)
 const offset=84+28*blocks
 if(magic!==0x3144494d||vertices*3!==original.length||faces*3!==idx.length||
    !blocks||blocks>faces||total<=vertices||total>vertices+idx.length||
    bytes.byteLength!==offset+faces*16+total*3)throw Error('近景采色格式错误')
 await Promise.all([verify(original.buffer,new Uint8Array(bytes,20,32)),
                    verify(new Uint8Array(bytes,84),new Uint8Array(bytes,52,32))])
 signal.throwIfAborted()
 const order=new Uint32Array(bytes,offset,faces)
 const edges=new Uint32Array(bytes,offset+faces*4,faces*3)
 const rgb=new T.BufferAttribute(new Uint8Array(bytes,offset+faces*16).slice(),3,true)
 const xyz=new Float32Array(3*total),out=new Uint32Array(12*faces)
 xyz.set(original)
 const positions=new T.BufferAttribute(xyz,3),group=new T.Group()
 const header=new DataView(bytes)
 function midpoint(a,b,id){
  if(id>=total)throw Error('近景边索引无效')
  for(let i=0;i<3;i++)xyz[3*id+i]=(original[3*a+i]+original[3*b+i])*.5
 }
 let start=0,t=performance.now()
 for(let i=0;i<blocks;i++){
  const at=84+i*28,end=start+header.getUint32(at,true)
  if(end>faces||end<=start)throw Error('近景分区无效')
  for(let j=start;j<end;j++){
   const f=order[j]*3
   if(f>=idx.length)throw Error('近景面索引无效')
   const a=idx[f],b=idx[f+1],c=idx[f+2]
   const ab=vertices+edges[f],bc=vertices+edges[f+1],ca=vertices+edges[f+2]
   midpoint(a,b,ab);midpoint(b,c,bc);midpoint(c,a,ca)
   const k=j*12
   out[k]=a;out[k+1]=ab;out[k+2]=ca
   out[k+3]=ab;out[k+4]=b;out[k+5]=bc
   out[k+6]=ca;out[k+7]=bc;out[k+8]=c
   out[k+9]=ab;out[k+10]=bc;out[k+11]=ca
  }
  const geo=new T.BufferGeometry(),bounds=new Float32Array(bytes,at+4,6)
  geo.setAttribute('position',positions)
  geo.setAttribute('color',rgb)
  geo.setIndex(new T.BufferAttribute(out.subarray(12*start,12*end),1))
  geo.boundingBox=new T.Box3(new T.Vector3().fromArray(bounds),new T.Vector3().fromArray(bounds,3))
  geo.boundingSphere=geo.boundingBox.getBoundingSphere(new T.Sphere())
  group.add(new T.Mesh(geo,mesh.material))
  start=end
  if(performance.now()-t>7){
   await new Promise(done=>setTimeout(done,0))
   signal.throwIfAborted()
   t=performance.now()
  }
 }
 if(start!==faces)throw Error('近景分区不完整')
 return group
}

export function rockDetail(mesh,url,report,draw){
 let job,layer,delay
 function release(){
  mesh.visible=true
  if(layer){
   layer.removeFromParent()
   for(const part of layer.children)part.geometry.dispose()
   layer=null
  }
 }
 function clear(){
  if(!job)return
  clearTimeout(delay)
  job.abort()
  job=null
  release()
  report('overview')
 }
 async function load(task){
  const timeout=setTimeout(()=>task.abort(),15000)
  try{
   const signal=task.signal
   const r=await fetch(url.replace(/\.bin$/,'-detail.bin'),{signal})
   if(!r.ok||Number(r.headers.get('Content-Length'))>limit)throw Error()
   const bytes=await r.arrayBuffer()
   signal.throwIfAborted()
   if(bytes.byteLength>limit)throw Error()
   const detail=await detailedMesh(mesh,bytes,signal)
   if(task!==job||signal.aborted)return
   layer=detail
   mesh.parent.add(layer)
   mesh.visible=false
   report('ready')
   draw()
  }catch{
   if(task===job){release();report('fallback')}
  }finally{clearTimeout(timeout)}
 }
 function update(cam,aim,zoom,span){
  const height=2*(cam.isOrthographicCamera?1:cam.position.distanceTo(aim))/cam.projectionMatrix.elements[5]
  if(!(zoom>=2.5&&height<span*(job ? .55 : .45))){clear();return}
  if(job)return
  const task=job=new AbortController()
  report('loading')
  delay=setTimeout(()=>load(task),250)
 }
 return {clear,update}
}

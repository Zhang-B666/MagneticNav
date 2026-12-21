import * as T from 'three'

const width=124*3,height=82*3
const aspect=width/height

// The aircraft's nose is +X and the local vertical is +Z. Rotate a temporary
// parent into the camera basis. The projected bounds then include the actual
// rotor tips and any suspended instruments, even for an off-centre GLB.
function frame(holder){
 const basis=new T.Matrix4().lookAt(new T.Vector3(.85,-1.4,.87),new T.Vector3(),new T.Vector3(0,0,1))
 holder.quaternion.setFromRotationMatrix(basis).invert()
 const box=new T.Box3().setFromObject(holder,true)
 const size=box.getSize(new T.Vector3()),center=box.getCenter(new T.Vector3())
 const span=Math.max(size.x,size.y,size.z)
 if(!Number.isFinite(span)||span<=0)throw Error('无法确定机型预览范围')
 const h=Math.max(size.y,size.x/aspect,span*.01)*.55
 const camera=new T.OrthographicCamera(-h*aspect,h*aspect,h,-h,span*.1,span*4)
 camera.position.copy(center)
 camera.position.z+=span*2
 return camera
}

function canvasFromPixels(bytes,srgb){
 const canvas=document.createElement('canvas')
 canvas.width=width
 canvas.height=height
 const ctx=canvas.getContext('2d',{alpha:false})
 const image=ctx.createImageData(width,height)
 const stride=width*4
 // WebGL readback starts at the bottom. Canvas image data starts at the top.
 for(let row=0;row<height;row++){
  const start=(height-row-1)*stride
  image.data.set(bytes.subarray(start,start+stride),row*stride)
 }
 if(!srgb){
  // WebGL 1 cannot rely on an sRGB multisample attachment.
  const lut=Uint8ClampedArray.from({length:256},(_,i)=>{
   const v=i/255
   return 255*(v<=.0031308?12.92*v:1.055*Math.pow(v,1/2.4)-.055)
  })
  for(let i=0;i<image.data.length;i+=4){
   for(let j=i;j<i+3;j++)image.data[j]=lut[image.data[j]]
  }
 }
 ctx.putImageData(image,0,0)
 return canvas
}

// Borrow the detached model only for this draw. The main scene retains
// ownership of every geometry, texture, material and animation binding.
export function airframePortrait(renderer,model){
 if(!model?.isObject3D||model.parent)throw Error('机型预览需要未挂接的三维模型')
 const scene=new T.Scene(),holder=new T.Group()
 const key=new T.DirectionalLight(0xfff3df,2.35),rim=new T.DirectionalLight(0xd5e7ff,1.7)
 key.position.set(-3,5,4)
 rim.position.set(4,2,-3)
 scene.background=new T.Color(0xffffff)
 scene.add(holder,new T.HemisphereLight(0xf4f8ff,0xc9d6e6,1.75),key,rim)
 const previous=renderer.getRenderTarget(),face=renderer.getActiveCubeFace(),level=renderer.getActiveMipmapLevel()
 const clear=renderer.getClearColor(new T.Color()),alpha=renderer.getClearAlpha()
 const {autoClearColor,autoClearDepth,clippingPlanes}=renderer
 const xr=renderer.xr.enabled,shadows=renderer.shadowMap.enabled
 const srgb=renderer.capabilities.isWebGL2
 const target=new T.WebGLRenderTarget(width,height,{
  colorSpace:srgb?T.SRGBColorSpace:T.LinearSRGBColorSpace,
  samples:srgb?Math.min(4,renderer.capabilities.maxSamples):0,
  generateMipmaps:false,depthBuffer:true,stencilBuffer:false
 })
 const pixels=new Uint8Array(width*height*4)
 try{
  holder.add(model)
  const camera=frame(holder)
  renderer.xr.enabled=false
  renderer.shadowMap.enabled=false
  renderer.clippingPlanes=[]
  renderer.autoClearColor=renderer.autoClearDepth=true
  // setRenderTarget switches viewport and scissor together. Leave the
  // renderer's default dimensions, pixel ratio and viewport untouched.
  renderer.setRenderTarget(target)
  renderer.render(scene,camera)
  renderer.readRenderTargetPixels(target,0,0,width,height,pixels)
 }finally{
  holder.remove(model)
  model.updateMatrixWorld(true)
  renderer.xr.enabled=xr
  renderer.shadowMap.enabled=shadows
  renderer.clippingPlanes=clippingPlanes
  renderer.autoClearColor=autoClearColor
  renderer.autoClearDepth=autoClearDepth
  try{
   renderer.setRenderTarget(previous,face,level)
   renderer.setClearColor(clear,alpha)
  }finally{
   target.dispose()
  }
 }
 return canvasFromPixels(pixels,srgb)
}

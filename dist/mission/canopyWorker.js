// The visual canopy is independent of the solver. Input rows and local XY
// follow the same south-up convention as the surveyed height arrays.
let seed=87531
const rand=()=>((seed=Math.imul(1664525,seed)+1013904223>>>0)/4294967296)
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x))
function generate({width,height,left,south,raw,columns,rows,crowns,round,cloud,meta}){
 const nx=Math.max(1,Math.min(12,Math.ceil(width/54))),ny=Math.max(1,Math.min(12,Math.ceil(height/54)))
 const groups=Array.from({length:nx*ny},()=>[[],[]])
 const shadeWidth=Math.min(768,Math.ceil(width*2)),shadeHeight=Math.min(768,Math.ceil(height*2))
 const shade=new Uint8Array(shadeWidth*shadeHeight)
 function cell(x,y){
  const i=(x-left)/width,j=(y-south)/height
  return i>=0&&j>=0&&i<1&&j<1?groups[Math.floor(j*ny)*nx+Math.floor(i*nx)]:null
 }
 function shadeAt(x,y,q){
  const i=Math.floor((x-left)*shadeWidth/width),j=Math.floor((y-south)*shadeHeight/height)
  if(i<0||i>=shadeWidth||j<0||j>=shadeHeight)return
  const k=i+j*shadeWidth
  shade[k]=Math.max(shade[k],Math.min(255,Math.round(q*255)))
 }
 function cluster(dest,x,y,z,size,light){
  dest.push(x,y,z,size,light)
 }
 if(raw){
  const cm=new Int16Array(raw),ch=new Uint8Array(raw),sx=width/columns,sy=height/rows
  if(raw.byteLength!==columns*rows*8)throw Error('植被采样尺寸异常')
  // Select a real return inside each footprint, biased towards the upper
  // envelope. Keep lower layers as separate, darker clumps with open gaps.
  for(let j=0;j<rows;j+=3){
   for(let i=0;i<columns;i+=3){
    let peak=-Infinity,k=-1,conf=0
    for(let dj=0;dj<3&&j+dj<rows;dj++)for(let di=0;di<3&&i+di<columns;di++){
     const p=(j+dj)*columns+i+di
     const q=ch[p*8+4]/255
     if(q<.075)continue
     const h=(cm[p*4+1]-cm[p*4])*.01
     const gx=left+(i+di+.5)*sx,gy=south+(j+dj+.5)*sy
     const group=cell(gx,gy)
     if(!group)continue
     const top=cm[p*4+1]*.01
     conf+=q
     const score=top+.44*q+rand()*.32
     if(score>peak){k=p;peak=score}
     shadeAt(gx,gy,q*Math.min(1,h*.42))
     if((di+dj*3)%2===0&&rand()<.80+q*.16){
      const size=(.74+rand()*.68)*(.78+.26*q)*Math.min(1,.28+h*.55)
      cluster(group[1],gx+(rand()-.5)*.15,gy+(rand()-.5)*.15,top-size*.27,size,.85+.37*rand())
     }
    }
    if(k<0)continue
    const x=left+(k%columns+.5)*sx,y=south+(Math.floor(k/columns)+.5)*sy
    const group=cell(x,y)
    if(!group)continue
    const z=cm[k*4+1]*.01,h=z-cm[k*4]*.01
    const span=clamp(Math.sqrt(conf/6),.35,1.08)*Math.min(1,.41+h*.28)
    const r=(2.12+.95*rand())*span
    cluster(group[0],x,y,z-r*.34,r,.84+rand()*.31)
    const density=ch[k*8+6]/255,middle=ch[k*8+5]/255
    if(h>1.8&&density>.07&&middle>.02){
     const mz=z-h*(1-middle),size=(1.9+rand()*1.5)*span
     cluster(group[0],x+(rand()-.5)*.48,y+(rand()-.5)*.48,mz,size,.36+.34*density)
     if(z-mz>3&&rand()<density){
      cluster(group[0],x,y,mz+(z-mz)*(.28+rand()*.45),size,.53+.24*rand())
     }
    }
   }
  }
 }else if(cloud){
  const points=new Uint16Array(cloud),stride=meta.rgb_max?8:5
  const [ax,ay,az,bx,by,bz]=meta.point_bounds
  const ratio=clamp(360000/meta.point_count,.04,1)
  const size=clamp(Math.sqrt(width*height/Math.min(meta.point_count,360000))*3.4,.34,4.6)
  for(let i=0;i+stride<=points.length;i+=stride){
   const kind=points[i+3]&255
   if(kind<3||kind>5)continue
   const x=ax+(bx-ax)*points[i]/65535,y=ay+(by-ay)*points[i+1]/65535,z=az+(bz-az)*points[i+2]/65535
   const group=cell(x,y)
   if(!group)continue
   shadeAt(x,y,.84)
   const overview=rand()<ratio
   cluster(group[overview?0:1],x,y,z,size*(overview?1:.58),.72+.45*rand())
  }
 }else{
  // For a new image bound to an ordinary DEM, keep source crown dimensions.
  // Unmeasured branch positions within a crown are illustrative only.
  const budget=Math.max(10,Math.min(128,Math.floor(320000/Math.max(crowns.length,1))))
  for(const [x,y,z,h,r] of crowns){
   if(r<.45||h<.6)continue
   for(let i=0;i<budget;i++){
    const a=rand()*Math.PI*2,f=Math.sqrt(rand()),radius=Math.max(.22,r)
    const u=x+Math.sin(a)*f*radius,v=y+Math.cos(a)*f*radius
    const dest=cell(u,v)
    if(!dest)continue
    const high=round ? .53+.47*Math.sqrt(1-f*f):1-.66*f**1.55
    const rh=clamp(high-rand()**2*(round ? .28 : .35),.19,1)
    const w=clamp(radius*6.5/Math.sqrt(budget),.44,3.55)*(.8+rand()*.52)
    cluster(dest[0],u,v,z+rh*h-w*.28,w,(.45+rh*.6)*(.72+.42*rand()))
    shadeAt(u,v,.86)
    if(i%2===0)cluster(dest[1],u,v,z+high*h-w*.2,w*.64,.84+.32*rand())
   }
  }
 }
 const batches=[],transfer=[shade.buffer]
 for(const group of groups){
  if(!group[0].length&&!group[1].length)continue
  const data=group.map(a=>new Float32Array(a))
  for(const a of data)transfer.push(a.buffer)
  batches.push(data)
 }
 postMessage({batches,shade,shadeWidth,shadeHeight},transfer)
}
onmessage=e=>{
 try{generate(e.data)}catch(err){postMessage({error:err.message})}
}

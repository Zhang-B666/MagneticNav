// Sample time in seconds. Summary exchanges use the film's time warp,
// full exchanges use four seconds per hop after the last sample.
export const duration=152
export const sampleTime=t=>Math.floor(Math.min(t,120))
export function schedule(site,radio){
 if(!radio)return []
 const toTime=t=>t<40?37.31+(t-28)*82.69/12:120+(t-40)*2
 return site.events.map(e=>({...e,start:toTime(e.start),end:toTime(e.end)}))
}
export function atTime(t,events){
 const local=(i,s)=>Array.from({length:sampleTime(s)+1},(_,j)=>121*i+j)
 const inbox=[new Set(),new Set(),new Set()]
 const packets=[]
 let active=null
 for(const e of events){
   if(t<e.start)break
   const {left:l,right:r,summary}=e
   const known=i=>new Set([...inbox[i],...local(i,e.start)])
   const a=known(l),b=known(r)
   const delta=(x,y)=>[...x].filter(k=>!y.has(k)&&(!summary||k%121%5===0))
   const lr=delta(a,b),rl=delta(b,a)
   if(t<e.end){active={...e,lr,rl,fraction:(t-e.start)/(e.end-e.start)};break}
   packets.push({...e,lr,rl})
   for(const key of lr)inbox[r].add(key)
   for(const key of rl)inbox[l].add(key)
 }
 const stores=inbox.map((a,i)=>[...local(i,t),...a].sort((a,b)=>a-b))
 return {active,stores,packets,synced:stores.every(v=>v.length===363)}
}
// Sensor positions in local east/north/up axes, including airframe attitude.
export function tips(p,lift){
 const [x,y,z,a,b,c,w]=p
 return [[0,0,0],[.5-b*b-c*c,a*b+c*w,a*c-b*w],
 [a*b-c*w,.5-a*a-c*c,b*c+a*w],[a*c+b*w,b*c-a*w,.5-a*a-b*b]]
 .map(([i,j,k])=>[x+i,y+j,z+lift+k])
}
export function sourceField(site,gains){
 const sources=site.bodies.flatMap((body,j)=>body.map(([x,y,z,w])=>[x,y,z,w*site.moment[j]*gains[j]]))
 function field([x,y,z]){
   let v=0
   for(const q of sources){
     const dx=x-q[0],dy=y-q[1],dz=z-q[2],d=dx*dx+dy*dy+dz*dz
     v+=q[3]*(3*dz*dz-d)/(d*d*Math.sqrt(d))
   }
   return v
 }
 return field
}
export function sample(site,{height,gains}){
 const field=sourceField(site,gains)
 return site.tracks.map((path,i)=>site.noise[i].map((noise,k)=>
   tips(path[k*10],height-15).map((p,j)=>field(p)+noise[j])))
}
const dist2=(a,b)=>(a[0]-b[0])**2+(a[1]-b[1])**2
// Gaussian kernel regression with diagonal regularisation. Only sample
// coordinates, observed signals and the receiving aircraft's keys enter.
export function estimator(site){
 const xy=site.tracks.flatMap(a=>a.filter((_,j)=>j%10===0))
 const kernel=d=>Math.exp(-d/242)
 const K=xy.map(p=>Float64Array.from(xy,q=>kernel(dist2(p,q))))
 const G=site.grid.map(p=>Float64Array.from(xy,q=>kernel(dist2(p,q))))
 return function fit(ids,signals){
   const n=ids.length,L=new Float64Array(n*n),w=new Float64Array(n)
   for(let i=0;i<n;i++){
     const a=i*n
     for(let j=0;j<=i;j++){
       let v=K[ids[i]][ids[j]]
       for(let k=0;k<j;k++)v-=L[a+k]*L[j*n+k]
       L[a+j]=j===i?Math.sqrt(v+.035):v/L[j*n+j]
     }
     let v=signals[ids[i]]
     for(let j=0;j<i;j++)v-=L[a+j]*w[j]
     w[i]=v/L[a+i]
   }
   for(let i=n-1;i>=0;i--){
     for(let j=i+1;j<n;j++)w[i]-=L[j*n+i]*w[j]
     w[i]/=L[i*n+i]
   }
   const values=new Float32Array(G.length),near=new Float32Array(G.length)
   for(let j=0;j<G.length;j++){
     const row=G[j]
     let v=0,best=0
     for(let i=0;i<n;i++){
       const k=row[ids[i]]
       v+=w[i]*k
       if(k>best)best=k
     }
     near[j]=best
     values[j]=v*best**(121/400)
   }
   return {values,near}
 }
}
export function findPeaks(values){
 const ids=[]
 for(let i=0;i<values.length;i++){
   if(values[i]<=.29)continue
   const x=i%81,y=Math.floor(i/81)
   let peak=true
   for(let b=Math.max(0,y-6);b<=Math.min(y+6,80)&&peak;b++)
     for(let a=Math.max(0,x-6);a<=Math.min(x+6,80);a++)
       if(values[b*81+a]>values[i]){peak=false;break}
   if(peak)ids.push(i)
 }
 return ids.sort((a,b)=>values[b]-values[a])
}

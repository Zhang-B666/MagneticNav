// Perceptually balanced geophysical diverging palette (Deep Cobalt → Sky → Neutral Ice → Amber → Crimson).
const stops=['#1d4ed8','#3b82f6','#7dd3fc','#e2e8f0','#fdba74','#f97316','#dc2626']
const rgb=stops.map(hex=>[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16)))
export const palette=Array.from({length:256},(_,i)=>{
 const p=i/255*(stops.length-1),k=Math.min(Math.floor(p),stops.length-2)
 return rgb[k].map((x,c)=>Math.round(x+(rgb[k+1][c]-x)*(p-k)))
})
export const colorIndex=(x,low,high)=>high===low?127:Math.min(255,Math.max(0,Math.round((x-low)*255/(high-low))))

// The grid grows north from the lower left. Keep unsupported cells transparent.
export function paintGrid(canvas,nx,ny,values,low,high){
 if(canvas.width!==nx)canvas.width=nx
 if(canvas.height!==ny)canvas.height=ny
 const ctx=canvas.getContext('2d'),image=ctx.createImageData(nx,ny),data=image.data
 for(let j=0;j<ny;j++)for(let i=0;i<nx;i++){
  const v=values[j*nx+i]
  if(!Number.isFinite(v))continue
  const c=palette[colorIndex(v,low,high)],p=4*((ny-1-j)*nx+i)
  data[p]=c[0];data[p+1]=c[1];data[p+2]=c[2];data[p+3]=255
 }
 ctx.putImageData(image,0,0)
}

export function legend(root,low,high){
 const bar=root.querySelector('.fieldScale'),ticks=root.querySelector('.fieldRange.values')
 bar.style.background='linear-gradient(90deg,'+stops.join(',')+')'
 bar.hidden=low===high
 const d=low.toFixed(3)===high.toFixed(3)&&high!==low?6:3
 ticks.innerHTML=low===high?'<span>'+Number(low.toFixed(d))+' nT</span>':
  '<span>'+Number(low.toFixed(d))+'</span><span class="unit">nT</span><span>'+Number(high.toFixed(d))+'</span>'
}

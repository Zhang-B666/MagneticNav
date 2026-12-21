"""Build the georeferenced Swiss outcrop assets. Run with the bundled interpreter."""
import sys,json,hashlib,base64,io,re,shutil
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).parent/'geo_vendor'))
import rasterio
from rasterio.warp import transform
from PIL import Image
from scipy.ndimage import map_coordinates,maximum_filter
src=Path(sys.argv[1]);dest=Path(__file__).parent/'dist/outcrop'
origin=[2774970,1156430,2900]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def region():
 r=src/'region'
 rgb=np.zeros((2500,3000,3),'uint8');dem=np.zeros((2500,3000),'float32')
 for x in range(2772,2778):
  for y in range(1154,1159):
   for typ,M in [('rgb',rgb),('dem',dem)]:
    with rasterio.open(r/f'{typ}{x}-{y}.tif') as ds:
     assert ds.shape==(500,500) and ds.crs.to_epsg()==2056 and ds.bounds.left==1000*x and ds.bounds.bottom==1000*y
     i,j=500*(1158-y),500*(x-2772)
     M[i:i+500,j:j+500]=ds.read()[:3].transpose(1,2,0) if typ=='rgb' else ds.read(1)
 print('region',dem.min(),dem.max())
 assert np.isfinite(dem).all() and dem.min()>500
 Image.fromarray(rgb).save(dest/'context.jpg',quality=94)
 np.asarray(np.round((dem[::-5,::5]-origin[2])*10),'<i2').tofile(dest/'region.bin')
 shutil.copyfile(r/'sources.json',dest/'region.json')
 shots=[]
 for p in sorted(src.glob('DJI*.JPG')):
  info=dict(re.findall(r'drone-dji:(\w+)="([+-]?[0-9.]+)"',p.read_bytes()[:50000].decode(errors='ignore')))
  x,y=transform(4326,2056,[float(info['GpsLongitude'])],[float(info['GpsLatitude'])])
  sid=p.stem.split('_')[2];shutil.copyfile(p,dest/p.name)
  shots.append(dict(id=sid,file=p.name,sha256=sha(p),eye=[round(x[0]-origin[0],3),round(y[0]-origin[1],3),round(float(info['AbsoluteAltitude'])-origin[2],3)],yaw=float(info['GimbalYawDegree']),pitch=float(info['GimbalPitchDegree'])))
 metadata=dest/'photos.json'
 if metadata.exists():
  cameras={q['sha256']:q['cam'] for q in json.loads(metadata.read_bytes()) if 'cam' in q}
  for q in shots:
   if q['sha256'] in cameras:q['cam']=cameras[q['sha256']]
 metadata.write_text(json.dumps(shots,indent=2))
def ground():
 path=src/'DEM.tif'
 with rasterio.open(path) as ds:
  print(ds.crs,ds.res,ds.bounds)
  assert ds.crs.to_epsg()==2056 or ('AUTHORITY["EPSG","2056"]' in ds.crs.to_wkt() and ds.crs.linear_units=='metre')
  xx=np.arange(-96,97,dtype='float64')
  x,y=np.meshgrid(xx+origin[0],xx+origin[1])
  ii,jj=(ds.bounds.top-y)/ds.res[1]-.5,(x-ds.bounds.left)/ds.res[0]-.5
  win=rasterio.windows.Window.from_slices((int(ii.min())-20,int(ii.max())+21),(int(jj.min())-20,int(jj.max())+21))
  raw=ds.read(1,window=win)
  print('valid',np.mean(raw!=ds.nodata),raw.min(),raw.max())
  assert np.isfinite(raw).all() and raw.min()>2400
  uv=[ii-win.row_off,jj-win.col_off]
  z=map_coordinates(raw,uv,order=1).astype(float)-origin[2]
  # Bound each metre cell by the maximum survey elevation within one cell plus pixel support.
  roof=map_coordinates(maximum_filter(raw,size=21),uv,order=1).astype(float)-origin[2]
  print('grid',z.min(),z.max(),z[96,96],(roof-z).max())
  np.savez_compressed(dest/'terrain.npz',x_m=xx,y_m=xx,elevation_m=z,surface_m=roof,source_name="FATDOM-DB 2024-0008")
  provenance=dict(origin=origin,crs="EPSG:2056",source="FATDOM-DB_2024-0008",doi='10.5281/zenodo.18313886',vertical="Original Metashape elevation, metres",resolution_m=ds.res[0],source_sha256=sha(path),sha256=sha(dest/'terrain.npz'),surface_sha256=hashlib.sha256(roof.tobytes()).hexdigest(),grid=len(xx))
  (dest/'terrain.json').write_text(json.dumps(provenance,indent=2))
if __name__=='__main__':
 if 'region' in sys.argv:region()
 if 'ground' in sys.argv:ground()

"""Smooth *coordinate reference* only; never replaces physical DEM geometry.

A differentiable reference avoids imprinting bilinear-DEM slope breaks into
interpolated magnetic gradients. Both grid creation and sampling use this same
coordinate transform; actual height and prism surfaces still use original DEM.
"""
from functools import lru_cache
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import gaussian_filter


@lru_cache(maxsize=4)
def coordinate_ground(dem_path):
    with np.load(dem_path,allow_pickle=False) as d:
        x=d['x_m'];y=d['y_m'];h=d['elevation_m']
    ix=np.flatnonzero((x>=-125)&(x<=125));iy=np.flatnonzero((y>=-125)&(y<=125))
    if len(ix)<4 or len(iy)<4:raise ValueError('Insufficient coordinate reference DEM')
    smooth=gaussian_filter(h[np.ix_(iy,ix)],sigma=(6./np.median(np.diff(y)),6./np.median(np.diff(x))),mode='reflect')
    return RegularGridInterpolator((y[iy],x[ix]),smooth,method='cubic',
        bounds_error=True,solver_args={'rtol':1e-11,'atol':1e-12})

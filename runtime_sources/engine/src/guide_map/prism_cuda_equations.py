"""Explicit float64 Choclo prism equations, generated once; no runtime AST editing.
Source receipt: provenance/research_work/formal_abc_20261006_01/cuda_source_receipt.json
"""
import math
from numba import cuda

VACUUM_MAGNETIC_PERMEABILITY = 1.25663706212e-06

@cuda.jit(device=True, fastmath=False)
def is_point_on_easting_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls in a prism edge parallel to easting.

    Return True if the observation point falls in one of the prism edges
    parallel to the easting direction or in any one of the vertices of the
    prism. Return False if otherwise.

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls in one of the prism edges
        parallel to the easting direction or in any one of the vertices of the
        prism. Return False if otherwise.
    """
    in_easting = prism_west <= easting <= prism_east
    in_northing = northing in (prism_south, prism_north)
    in_upward = upward in (prism_bottom, prism_top)
    return bool(in_easting and in_northing and in_upward)

@cuda.jit(device=True, fastmath=False)
def is_point_on_northing_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls in a prism edge parallel to northing.

    Return True if the observation point falls in one of the prism edges
    parallel to the northing direction or in any one of the vertices of the
    prism. Return False if otherwise.

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls in one of the prism edges
        parallel to the northing direction or in any one of the vertices of the
        prism. Return False if otherwise.
    """
    in_easting = easting in (prism_west, prism_east)
    in_northing = prism_south <= northing <= prism_north
    in_upward = upward in (prism_bottom, prism_top)
    return bool(in_easting and in_northing and in_upward)

@cuda.jit(device=True, fastmath=False)
def is_point_on_upward_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls in a prism edge parallel to upward.

    Return True if the observation point falls in one of the prism edges
    parallel to the upward direction or in any one of the vertices of the
    prism. Return False if otherwise.

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls in one of the prism edges
        parallel to the upward direction or in any one of the vertices of the
        prism. Return False if otherwise.
    """
    in_easting = easting in (prism_west, prism_east)
    in_northing = northing in (prism_south, prism_north)
    in_upward = prism_bottom <= upward <= prism_top
    return bool(in_easting and in_northing and in_upward)

@cuda.jit(device=True, fastmath=False)
def is_point_on_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls on any edge of the prism.

    Return True if the observation point falls in any one of the prism edges,
    including the prism vertices.
    Return False if otherwise.

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls in any one of the prism
        edges. Return False if otherwise.
    """
    result = is_point_on_easting_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top) or is_point_on_northing_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top) or is_point_on_upward_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top)
    return result

@cuda.jit(device=True, fastmath=False)
def is_interior_point(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls inside the prism.

    Return True if the observation point falls inside the prism,
    not including vertices, edges or faces.
    Return False if otherwise.

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls inside the prism, not
        including vertices, edges or faces. Return False if otherwise.
    """
    in_easting = prism_west < easting < prism_east
    in_northing = prism_south < northing < prism_north
    in_upward = prism_bottom < upward < prism_top
    return in_easting and in_northing and in_upward

@cuda.jit(device=True, fastmath=False)
def _safe_atan2(y, x):
    """
    Principal value of the arctangent expressed as a two variable function.

    This modification has to be made to the arctangent function so the
    gravitational field of the prism satisfies the Poisson's equation.
    Therefore, it guarantees that the fields satisfies the symmetry properties
    of the prism. This modified function has been defined according to
    [Fukushima2020]_.

    Notes
    -----

    .. math::

        \\operatorname{safe-arctan} \\left(y, x\\right) =
        \\begin{cases}
            \\text{arctan}\\left( \\frac{y}{x} \\right) & x \\ne 0 \\\\
            \\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y > 0 \\\\
            -\\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y < 0 \\\\
            0 & x = 0 \\quad \\text{and} \\quad y = 0 \\\\
        \\end{cases}

    References
    ----------
    - [Fukushima2020]_
    """
    if x == 0:
        if y > 0:
            result = math.pi / 2
        elif y < 0:
            result = -math.pi / 2
        else:
            result = 0
        return result
    return math.atan(y / x)

@cuda.jit(device=True, fastmath=False)
def kernel_ee(easting, northing, upward, radius):
    """
    Kernel for easting-easting component of the tensor due to a prism.

    Evaluates the integration kernel for the easting-easting component of the
    tensor generated by a prism [Nagy2000]_ on a single vertex of the prism.
    The coordinates that must be passed are shifted coordinates: the
    coordinates of the vertex from a Cartesian coordinate system whose origin
    is located in the observation point.

    This function makes use of a safe arctangent function [Fukushima2020]_ that
    guarantee a good accuracy on every observation point.

    Parameters
    ----------
    easting, northing, upward : float
        Shifted easting, northing and upward coordinates of the vertex of the
        prism. Must be in meters.
    radius : float
        Square root of the sum of the squares of the ``easting``, ``northing``
        and ``upward`` shifted coordinates.

    Returns
    -------
    kernel : float
        Value of the kernel function for the easting-easting component of the
        tensor due to a rectangular prism evaluated on a single vertex.
        Return ``np.nan`` if ``radius`` is zero.

    Notes
    -----
    Computes the following numerical kernel on the passed *shifted
    coordinates*:

    .. math::

        k_{xx}(x, y, z) = - \\operatorname{safe-arctan} \\left( yz, xr \\right)

    where

    .. math::

        \\operatorname{safe-arctan} \\left( y, x \\right) =
        \\begin{cases}
            \\text{arctan}\\left( \\frac{y}{x} \\right) & x \\ne 0 \\\\
            \\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y > 0 \\\\
            -\\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y < 0 \\\\
            0 & x = 0 \\quad \\text{and} \\quad y = 0 \\\\
        \\end{cases}

    References
    ----------
    - [Nagy2000]_
    - [Nagy2002]_
    - [Fukushima2020]_
    """
    if radius == 0.0:
        return math.nan
    return -_safe_atan2(northing * upward, easting * radius)

@cuda.jit(device=True, fastmath=False)
def kernel_nn(easting, northing, upward, radius):
    """
    Kernel for northing-northing component of the tensor due to a prism.

    Evaluates the integration kernel for the northing-northing component of the
    tensor generated by a prism [Nagy2000]_ on a single vertex of the prism.
    The coordinates that must be passed are shifted coordinates: the
    coordinates of the vertex from a Cartesian coordinate system whose origin
    is located in the observation point.

    This function makes use of a safe arctangent function [Fukushima2020]_ that
    guarantee a good accuracy on every observation point.

    Parameters
    ----------
    easting, northing, upward : float
        Shifted easting, northing and upward coordinates of the vertex of the
        prism. Must be in meters.
    radius : float
        Square root of the sum of the squares of the ``easting``, ``northing``
        and ``upward`` shifted coordinates.

    Returns
    -------
    kernel : float
        Value of the kernel function for the northing-northing component of the
        tensor due to a rectangular prism evaluated on a single vertex.
        Return ``np.nan`` if ``radius`` is zero.

    Notes
    -----
    Computes the following numerical kernel on the passed *shifted
    coordinates*:

    .. math::

        k_{yy}(x, y, z) = - \\operatorname{safe-arctan} \\left( zx, yr \\right)

    where

    .. math::

        \\operatorname{safe-arctan} \\left( y, x \\right) =
        \\begin{cases}
            \\text{arctan}\\left( \\frac{y}{x} \\right) & x \\ne 0 \\\\
            \\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y > 0 \\\\
            -\\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y < 0 \\\\
            0 & x = 0 \\quad \\text{and} \\quad y = 0 \\\\
        \\end{cases}

    References
    ----------
    - [Nagy2000]_
    - [Nagy2002]_
    - [Fukushima2020]_
    """
    if radius == 0.0:
        return math.nan
    return -_safe_atan2(easting * upward, northing * radius)

@cuda.jit(device=True, fastmath=False)
def kernel_uu(easting, northing, upward, radius):
    """
    Kernel for upward-upward component of the tensor due to a prism.

    Evaluates the integration kernel for the upward-upward component of the
    tensor generated by a prism [Nagy2000]_ on a single vertex of the prism.
    The coordinates that must be passed are shifted coordinates: the
    coordinates of the vertex from a Cartesian coordinate system whose origin
    is located in the observation point.

    This function makes use of a safe arctangent function [Fukushima2020]_ that
    guarantee a good accuracy on every observation point.

    Parameters
    ----------
    easting, northing, upward : float
        Shifted easting, northing and upward coordinates of the vertex of the
        prism. Must be in meters.
    radius : float
        Square root of the sum of the squares of the ``easting``, ``northing``
        and ``upward`` shifted coordinates.

    Returns
    -------
    kernel : float
        Value of the kernel function for the upward-upward component of the
        tensor due to a rectangular prism evaluated on a single vertex.
        Return ``np.nan`` if ``radius`` is zero.

    Notes
    -----
    Computes the following numerical kernel on the passed *shifted
    coordinates*:

    .. math::

        k_{zz}(x, y, z) = - \\operatorname{safe-arctan} \\left( xy, zr \\right)

    where

    .. math::

        \\operatorname{safe-arctan} \\left( y, x \\right) =
        \\begin{cases}
            \\text{arctan}\\left( \\frac{y}{x} \\right) & x \\ne 0 \\\\
            \\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y > 0 \\\\
            -\\frac{\\pi}{2} & x = 0 \\quad \\text{and} \\quad y < 0 \\\\
            0 & x = 0 \\quad \\text{and} \\quad y = 0 \\\\
        \\end{cases}

    References
    ----------
    - [Nagy2000]_
    - [Nagy2002]_
    - [Fukushima2020]_
    """
    if radius == 0.0:
        return math.nan
    return -_safe_atan2(easting * northing, upward * radius)

@cuda.jit(device=True, fastmath=False)
def _safe_log(x, y, z, r):
    """
    Safe log function to use in the prism kernels.

    Evaluates the :math:`\\ln(x + r)` where :math:`x` is one of the shifted
    coordinate of the prism vertex and :math:`r` is the Euclidean distance
    (always non-negative) from the vertex to the observation point.

    Parameters
    ----------
    x : float
        Shifted coordinate of the prism vertex that will be used for evaluating
        the log.
    y, z : float
        The other two shifted coordinates of the prism vertex. They are used to
        determine if ``abs(x) == r`` with more accuracy, and to evaluate the
        log function to avoid floating point errors when :math:`x < 0` and
        :math:`r \\ne |x|`.
    r : float
        Euclidean distance from the vertex to the observation point. We require
        this argument because this quantity is usually precomputed before
        evaluating the kernel, thus saving computation time.

    Returns
    -------
    float
        Evaluation of the :math:`\\ln{x + r}` to be used on kernels.

    Notes
    -----
    The :math:`\\text{safe\\_ln}(x, r)` function is defined as:

    .. math::

        \\text{safe\\_ln}(x, r) =
        \\begin{cases}
            0 & r = 0 \\\\
            \\ln(x + r) & x \\ge 0 \\\\
            \\ln((y^2 + z^2) / (r - x)) & x < 0, r \\ne |x| \\\\
            -\\ln(-2 x) & x < 0, r = |x|
        \\end{cases}

    The function evaluates :math:`\\ln(x + r)` when :math:`x \\ge 0`. Otherwise,
    the returned value takes into account the limit cases:

    * If :math:`r = 0` (observation point is on one of the vertices of the
      prism), it returns zero. This accounts for the limits of the
      zeroth-order and first-order kernels when evaluated on the vertices of
      the prism. The second-order kernels are not defined on the vertices.
    * If :math:`x < 0, r \\ne |x|`, then it evaluates
      :math:`\\ln((y^2 + z^2) / (r - x))` to reduce floating point errors
      ([Fukushima2020]_).
    * If :math:`x < 0, r = |x|`, then it returns one of the terms of the limit
      of the second-order kernels (when the observation point is inline with
      two nodes): :math:`-\\ln(-2x)`.

    When checking if :math:`r = |x|`, we will evaluate if ``y == 0.0 and z ==
    0.0``, to avoid issues with floating point errors in cases in which
    :math:`|x| \\gg |y|` and/or  :math:`|x| \\gg |z|`. In such cases, the ``r``
    value could be exactly the same as ``x`` (up to machine precision) and
    not reflect that ``y`` and/or ``z`` are not-null.

    This modified version of the log function was inspired by [Nagy2000]_ and
    [Fukushima2020]_.

    References
    ----------
    - [Nagy2000]_
    - [Fukushima2020]_
    """
    if r == 0:
        return 0
    if x < 0:
        if y == 0.0 and z == 0.0:
            result = -math.log(-2 * x)
        else:
            result = math.log((y ** 2 + z ** 2) / (r - x))
        return result
    return math.log(x + r)

@cuda.jit(device=True, fastmath=False)
def kernel_en(easting, northing, upward, radius):
    """
    Kernel for easting-northing component of the tensor due to a prism.

    Evaluates the integration kernel for the easting-northing component of the
    tensor generated by a prism [Nagy2000]_ on a single vertex of the prism.
    The coordinates that must be passed are shifted coordinates: the
    coordinates of the vertex from a Cartesian coordinate system whose origin
    is located in the observation point.

    This function makes use of a safe natural logarithmic function
    [Fukushima2020]_ that guarantee a good accuracy on every observation point.

    Parameters
    ----------
    easting, northing, upward : float
        Shifted easting, northing and upward coordinates of the vertex of the
        prism. Must be in meters.
    radius : float
        Square root of the sum of the squares of the ``easting``, ``northing``
        and ``upward`` shifted coordinates.

    Returns
    -------
    kernel : float
        Value of the kernel function for the easting-northing component of the
        tensor due to a rectangular prism evaluated on a single vertex.
        Return ``np.nan`` if ``radius`` is zero.

    Notes
    -----
    Computes the following numerical kernel on the passed *shifted
    coordinates*:

    .. math::

        k_{xy}(x, y, z) = \\operatorname{safe\\_ln} \\left(z, r \\right)

    where

    .. math::

        \\operatorname{safe\\_ln}(x, r) =
        \\begin{cases}
            0 & r = 0 \\\\
            \\ln(x + r) & x \\ge 0 \\\\
            \\ln((y^2 + z^2) / (r - x)) & x < 0, r \\ne |x| \\\\
            -\\ln(-2 x) & x < 0, r = |x|
        \\end{cases}

    References
    ----------
    - [Nagy2000]_
    - [Nagy2002]_
    - [Fukushima2020]_
    """
    if radius == 0.0:
        return math.nan
    return _safe_log(upward, easting, northing, radius)

@cuda.jit(device=True, fastmath=False)
def kernel_eu(easting, northing, upward, radius):
    """
    Kernel for easting-upward component of the tensor due to a prism.

    Evaluates the integration kernel for the easting-upward component of the
    tensor generated by a prism [Nagy2000]_ on a single vertex of the prism.
    The coordinates that must be passed are shifted coordinates: the
    coordinates of the vertex from a Cartesian coordinate system whose origin
    is located in the observation point.

    This function makes use of a safe natural logarithmic function
    [Fukushima2020]_ that guarantee a good accuracy on every observation point.

    Parameters
    ----------
    easting, northing, upward : float
        Shifted easting, northing and upward coordinates of the vertex of the
        prism. Must be in meters.
    radius : float
        Square root of the sum of the squares of the ``easting``, ``northing``
        and ``upward`` shifted coordinates.

    Returns
    -------
    kernel : float
        Value of the kernel function for the easting-upward component of the
        tensor due to a rectangular prism evaluated on a single vertex.
        Return ``np.nan`` if ``radius`` is zero.

    Notes
    -----
    Computes the following numerical kernel on the passed *shifted
    coordinates*:

    .. math::

        k_{xz}(x, y, z) = \\operatorname{safe\\_ln} \\left(y, r \\right)

    where

    .. math::

        \\operatorname{safe\\_ln}(x, r) =
        \\begin{cases}
            0 & r = 0 \\\\
            \\ln(x + r) & x \\ge 0 \\\\
            \\ln((y^2 + z^2) / (r - x)) & x < 0, r \\ne |x| \\\\
            -\\ln(-2 x) & x < 0, r = |x|
        \\end{cases}

    References
    ----------
    - [Nagy2000]_
    - [Nagy2002]_
    - [Fukushima2020]_
    """
    if radius == 0.0:
        return math.nan
    return _safe_log(northing, easting, upward, radius)

@cuda.jit(device=True, fastmath=False)
def kernel_nu(easting, northing, upward, radius):
    """
    Kernel for northing-upward component of the tensor due to a prism.

    Evaluates the integration kernel for the northing-upward component of the
    tensor generated by a prism [Nagy2000]_ on a single vertex of the prism.
    The coordinates that must be passed are shifted coordinates: the
    coordinates of the vertex from a Cartesian coordinate system whose origin
    is located in the observation point.

    This function makes use of a safe natural logarithmic function
    [Fukushima2020]_ that guarantee a good accuracy on every observation point.

    Parameters
    ----------
    easting, northing, upward : float
        Shifted easting, northing and upward coordinates of the vertex of the
        prism. Must be in meters.
    radius : float
        Square root of the sum of the squares of the ``easting``, ``northing``
        and ``upward`` shifted coordinates.

    Returns
    -------
    kernel : float
        Value of the kernel function for the northing-upward component of the
        tensor due to a rectangular prism evaluated on a single vertex.
        Return ``np.nan`` if ``radius`` is zero.

    Notes
    -----
    Computes the following numerical kernel on the passed *shifted
    coordinates*:

    .. math::

        k_{yz}(x, y, z) = \\operatorname{safe\\_ln} \\left(x, r \\right)

    where

    .. math::

        \\operatorname{safe\\_ln}(x, r) =
        \\begin{cases}
            0 & r = 0 \\\\
            \\ln(x + r) & x \\ge 0 \\\\
            \\ln((y^2 + z^2) / (r - x)) & x < 0, r \\ne |x| \\\\
            -\\ln(-2 x) & x < 0, r = |x|
        \\end{cases}

    References
    ----------
    - [Nagy2000]_
    - [Nagy2002]_
    - [Fukushima2020]_
    """
    if radius == 0.0:
        return math.nan
    return _safe_log(easting, northing, upward, radius)

@cuda.jit(device=True, fastmath=False)
def is_point_on_east_face(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls in the eastern face of the prism.

    Return True if the observation point falls in the eastern face of the
    prism, without including the vertices or the edges (the inside of the
    face).

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls inside the eastern face of
        the prism. Return False if otherwise.
    """
    on_east_face = easting == prism_east and prism_south < northing < prism_north and (prism_bottom < upward < prism_top)
    return bool(on_east_face)

@cuda.jit(device=True, fastmath=False)
def is_point_on_north_face(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls in the northern face of the prism.

    Return True if the observation point falls in the northern face of the
    prism, without including the vertices or the edges (the inside of the
    face).

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls inside the northern face of
        the prism. Return False if otherwise.
    """
    on_north_face = prism_west < easting < prism_east and northing == prism_north and (prism_bottom < upward < prism_top)
    return bool(on_north_face)

@cuda.jit(device=True, fastmath=False)
def is_point_on_top_face(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
    """
    Check if observation point falls in the top face of the prism.

    Return True if the observation point falls in the top face of the prism,
    without including the vertices or the edges (the inside of the face).

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.

    Returns
    -------
    result : bool
        Return True if the observation point falls inside the top face of the
        prism. Return False if otherwise.
    """
    on_top_face = prism_west < easting < prism_east and prism_south < northing < prism_north and (upward == prism_top)
    return bool(on_top_face)

@cuda.jit(device=True, fastmath=False)
def magnetic_field(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top, magnetization_east, magnetization_north, magnetization_up):
    """
    Magnetic field due to a rectangular prism.

    Returns the three components of the magnetic field due to a single
    rectangular prism on a single computation point.

    .. note::

        Use this function when all the three component of the magnetic fields
        are needed. Running this function is faster than computing each
        component separately. Use one of :func:`magnetic_e`,
        :func:`magnetic_n`, :func:`magnetic_u` if you need only one of them.

    Parameters
    ----------
    easting, northing, upward : float
        Easting, northing and upward coordinates of the observation point. Must
        be in meters.
    prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top : float
        The boundaries of the prism. Must be in meters.
    magnetization_east : float
        The East component of the magnetization vector of the prism. Must be in
        :math:`A m^{-1}`.
    magnetization_north : float
        The North component of the magnetization vector of the prism. Must be
        in :math:`A m^{-1}`.
    magnetization_up : float
        The upward component of the magnetization vector of the prism. Must be
        in :math:`A m^{-1}`.

    Returns
    -------
    b_e, b_n, b_u : float
        Easting, northing and upward component of the magnetic field generated
        by the prism on the observation point in :math:`\\text{T}`.
        It will be ``numpy.nan`` if the observation point falls in a singular
        point: prism vertices, prism edges or interior points.

    Notes
    -----
    Consider an observation point :math:`\\mathbf{p}` and a prism :math:`R` with
    a magnetization vector :math:`\\mathbf{M}`. The magnetic field
    :math:`\\mathbf{B}` it generates on the observation point :math:`\\mathbf{p}`
    is defined as:

    .. math::

        \\mathbf{B}(\\mathbf{p}) =
            - \\frac{\\mu_0}{4\\pi} \\nabla_\\mathbf{p}
            \\left[
            \\int\\limits_R \\mathbf{M} \\cdot \\nabla_\\mathbf{q}
            \\left( \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert} \\right)
            dv
            \\right]

    Since the magnetization vector is constant inside the boundaries of the
    prism, we can write the easting component of :math:`\\mathbf{B}` as:

    .. math::

        B_x(\\mathbf{p}) =
            - \\frac{\\mu_0}{4\\pi}
            \\left[
                M_x \\int\\limits_R
                \\frac{\\partial}{\\partial x_p}
                \\left[
                \\frac{\\partial}{\\partial x_q}
                \\left( \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert} \\right)
                \\right]
                dv
                +
                M_y \\int\\limits_R
                \\frac{\\partial}{\\partial x_p}
                \\left[
                \\frac{\\partial}{\\partial y_q}
                \\left( \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert} \\right)
                \\right]
                dv
                +
                M_z \\int\\limits_R
                \\frac{\\partial}{\\partial x_p}
                \\left[
                \\frac{\\partial}{\\partial z_q}
                \\left( \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert} \\right)
                \\right]
                dv
            \\right]

    where :math:`M_x`, :math:`M_y` and :math:`M_z` are the components of the
    magnetization vector. The other components can be expressed in an analogous
    way.

    It can be proved that

    .. math::

        \\frac{\\partial}{\\partial x_q}
        \\left( \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert} \\right)
        =
        - \\frac{\\partial}{\\partial x_p}
        \\left( \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert} \\right)

    and that it also holds for the two other directions. Therefore, we can
    rewrite :math:`B_x` as:

    .. math::

        B_x(\\mathbf{p}) =
            + \\frac{\\mu_0}{4\\pi}
            \\left[
                M_x
                \\frac{\\partial^2}{\\partial x_p^2}
                \\int\\limits_R
                \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert}
                dv
                +
                M_y
                \\frac{\\partial^2}{\\partial x_p \\partial y_p}
                \\int\\limits_R
                \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert}
                dv
                +
                M_z
                \\frac{\\partial^2}{\\partial x_p \\partial z_p}
                \\int\\limits_R
                \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert}
                dv
            \\right]

    Solutions to each one of the integrals in the previous equation and their
    second derivatives are given by [Nagy2000]_.

    Following [Oliveira2015]_ we can define a symmetrical 3x3 matrix
    :math:`\\mathbf{U}` whose elements are the second derivatives of the
    previous integrals, such as:

    .. math::

        u_{ij} =
            \\frac{\\partial^2}{\\partial i \\partial j}
            \\int\\limits_R
            \\frac{1}{\\lVert \\mathbf{p} - \\mathbf{q} \\rVert}
            dv

    with :math:`i, j \\in \\{x, y, z\\}`.

    We can then express the magnetic field :math:`\\mathbf{B}(\\mathbf{p})`
    generated by the prism in a compact form:

    .. math::

        \\mathbf{B}(\\mathbf{p}) = \\frac{\\mu_0}{4\\pi} \\mathbf{U} \\cdot \\mathbf{M}

    References
    ----------
    - [Blakely1995]_
    - [Oliveira2015]_
    - [Nagy2000]_
    - [Nagy2002]_
    - [Fukushima2020]_

    See Also
    --------
    :func:`choclo.prism.magnetic_e`
    :func:`choclo.prism.magnetic_n`
    :func:`choclo.prism.magnetic_u`
    :func:`choclo.prism.magnetic_ee`
    :func:`choclo.prism.magnetic_nn`
    :func:`choclo.prism.magnetic_uu`
    :func:`choclo.prism.magnetic_en`
    :func:`choclo.prism.magnetic_eu`
    :func:`choclo.prism.magnetic_nu`
    """
    if is_point_on_edge(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top) or is_interior_point(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
        return (math.nan, math.nan, math.nan)
    b_e, b_n, b_u = (0.0, 0.0, 0.0)
    for i in range(2):
        shift_east = prism_east - easting if i == 0 else prism_west - easting
        shift_east_sq = shift_east ** 2
        for j in range(2):
            shift_north = prism_north - northing if j == 0 else prism_south - northing
            shift_north_sq = shift_north ** 2
            for k in range(2):
                shift_upward = prism_top - upward if k == 0 else prism_bottom - upward
                shift_upward_sq = shift_upward ** 2
                radius = math.sqrt(shift_east_sq + shift_north_sq + shift_upward_sq)
                k_ee = kernel_ee(shift_east, shift_north, shift_upward, radius)
                k_nn = kernel_nn(shift_east, shift_north, shift_upward, radius)
                k_uu = kernel_uu(shift_east, shift_north, shift_upward, radius)
                k_en = kernel_en(shift_east, shift_north, shift_upward, radius)
                k_eu = kernel_eu(shift_east, shift_north, shift_upward, radius)
                k_nu = kernel_nu(shift_east, shift_north, shift_upward, radius)
                sign = (-1) ** (i + j + k)
                b_e += sign * (magnetization_east * k_ee + magnetization_north * k_en + magnetization_up * k_eu)
                b_n += sign * (magnetization_east * k_en + magnetization_north * k_nn + magnetization_up * k_nu)
                b_u += sign * (magnetization_east * k_eu + magnetization_north * k_nu + magnetization_up * k_uu)
    if is_point_on_east_face(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
        b_e += 4 * math.pi * magnetization_east
    if is_point_on_north_face(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
        b_n += 4 * math.pi * magnetization_north
    if is_point_on_top_face(easting, northing, upward, prism_west, prism_east, prism_south, prism_north, prism_bottom, prism_top):
        b_u += 4 * math.pi * magnetization_up
    c_m = VACUUM_MAGNETIC_PERMEABILITY / 4 / math.pi
    b_e *= c_m
    b_n *= c_m
    b_u *= c_m
    return (b_e, b_n, b_u)
